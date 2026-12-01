#!/bin/sh
# P8C #327 / #330 - strict readiness gate for the internal CT log (RFC 6962 get-roots).
#
# WHY THIS EXISTS
# The scaffold chart's own init container is a WAIT, not a gate:
#   until curl --max-time 10 <url>/ct/v1/get-roots ; do echo waiting; sleep 5; done
# `curl` without --fail exits 0 for HTTP 404/503 as long as any response arrives,
# so that loop is satisfied by an error page, by an empty body, or by a proxy that
# answers 503. The rollout then proceeds with a non-working CT log.
#
# CONTRACT - exit 0 ONLY when ALL of the following hold:
#   1. GET <CT_ROOTS_URL> returns HTTP status exactly 200;
#   2. the body is one complete JSON document (no leading/trailing data) whose root
#      is an object with exactly one top-level "certificates" key, whose value is
#      an array of at least one string, every element matching the base64 grammar;
#   3. every element DECODES (base64 -d) to a DER SEQUENCE whose length header
#      accounts for the payload exactly: header length + declared content length
#      == decoded size. Indefinite length (0x80), non-minimal length, a short or
#      long declared length (truncation / trailing bytes) are all rejected;
#   4. the first element inside that SEQUENCE is itself a SEQUENCE (TBSCertificate),
#      i.e. the payload is shaped like a Certificate, not like an arbitrary blob;
#   5. the declared content length is at least CT_GATE_MIN_CERT_BYTES.
# Anything else - 404, 5xx, redirect, empty body, HTML error page, empty
# "certificates", malformed JSON, non-base64 or non-DER payload, DNS failure,
# connection refused, timeout - exits non-zero. The Fulcio pod therefore never
# starts and the Deployment rollout never completes.
#
# WHY STRUCTURAL AND NOT SUBSTRING MATCHING (#329 remark 1)
# A grep-style check ("body contains 'certificates'", "first string starts with
# MII", "length >= 400") accepts bodies that a JSON parser would reject and
# accepts payloads that are not certificates: an inner key named
# "x_certificates", a DER length header that does not match the bytes, trailing
# garbage appended to a real certificate. Those checks are replaced here by a
# real parse: the whole document goes through a strict JSON reader, every array
# element is decoded from base64, and the DER length header is compared with the
# actual decoded size. Exit 0 now means what the contract above says.
#
# WHY get-roots AND NOT add-chain
# get-roots is a pure read. add-chain would append an entry to the log, i.e. the
# gate itself would mutate the transparency log it is supposed to check.
#
# WHY A NON-EMPTY "certificates" IS A SAFE REQUIREMENT
# ctfe (certificate-transparency-go, trillian/ctfe/instance.go) refuses to start a
# non-mirror log when RootsPemFile is empty ("need to specify RootsPemFile"), and
# get-roots serialises exactly those trusted roots as base64 DER
# (trillian/ctfe/handlers.go, getRoots). A CT log that answers 200 to get-roots is
# by construction a log with at least one trusted root, so this check cannot
# reject a healthy log. No healthy ctfe emits a string escape, a duplicate key, a
# non-canonical base64 or a BER indefinite length, so the strict reader below
# rejects only malformed answers.
#
# ENVIRONMENT
#   CT_ROOTS_URL            required. e.g.
#                           http://ctlog.sigstore.svc/sigstorescaffolding/ct/v1/get-roots
#   CT_GATE_TIMEOUT         optional, default 10 - per-request timeout, seconds
#   CT_GATE_MIN_CERT_BYTES  optional, default 300 - floor on the DER content length
#   CT_GATE_MAX_BYTES       optional, default 4194304 - refuse an oversized body
#
# DEPENDENCIES (the reason this list is exact)
# The gate runs inside
#   docker.io/curlimages/curl@sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40
# (index digest; amd64 manifest sha256:43ebaa53d3806db6b1ce4353b6b26ae638ec1c167ee351524b05690f988bb20d).
# Structural parsing needs more than sh+curl, so every command used here is taken
# from `busybox --list` executed inside THAT image, and the list is committed as
# manifests/sigstore/ct-enable/pinned-image-applets.txt. The package verifier
# fails if this script invokes a word that is not in that file, and re-derives the
# file from the image rootfs when it is given one. No tool from the host, no
# python3, no jq, no openssl: the gate cannot behave differently in the image than
# it does in the tests.
#
# Cryptographic validation of the log's keys and of an embedded SCT belongs to the
# sign-off window and to the verifier; a pod-startup gate is about "is the log
# answering the read API with a well-formed certificate set", which is exactly
# checks 1-5.
set -u

fail() {
    echo "CT-GATE: FAIL: $*" >&2
    exit 1
}

url="${CT_ROOTS_URL:-}"
[ -n "$url" ] || fail "CT_ROOTS_URL is empty"
timeout="${CT_GATE_TIMEOUT:-10}"
min_cert="${CT_GATE_MIN_CERT_BYTES:-300}"
max_bytes="${CT_GATE_MAX_BYTES:-4194304}"

tmp="${TMPDIR:-/tmp}/ct-gate.$$"
cleanup() {
    rm -f "$tmp" "$tmp.err" "$tmp.awk" "$tmp.diag" "$tmp.certs" "$tmp.b64" "$tmp.der"
}
trap cleanup EXIT INT TERM

# 1. HTTP status must be exactly 200. `-sS` keeps stdout clean but still reports
#    transport errors. No --fail: an error status must be observed and reported
#    instead of becoming a silent non-zero exit with no diagnostic.
code="$(curl -sS -o "$tmp" -w '%{http_code}' --max-time "$timeout" \
             --max-filesize "$max_bytes" "$url" 2>"$tmp.err")"
rc=$?
if [ "$rc" -ne 0 ]; then
    fail "transport error (curl exit $rc) for $url: $(head -n 1 "$tmp.err" 2>/dev/null)"
fi
[ "$code" = "200" ] || fail "unexpected HTTP status ${code:-none} (want 200) from $url"
[ -s "$tmp" ] || fail "empty body from $url"

# 2. Strict JSON read: the document must parse completely, the root must be an
#    object, "certificates" must be a top-level array of base64 strings. The
#    reader prints one accepted element per line and nothing else; a rejection
#    writes a diagnostic to $tmp.diag and exits non-zero.
cat > "$tmp.awk" <<'CT_GATE_AWK'
# Strict reader for one RFC 6962 get-roots answer. Grammar: RFC 8259, minus the
# constructs that cannot occur in a ctfe answer (see the note in the header of
# the shell script): string escapes are rejected rather than guessed at and
# duplicate top-level keys are rejected rather than resolved.
{ doc = doc $0 "\n" }

BEGIN { pos = 1; err = ""; ncert = 0; nkey = 0; MAX_CERTS = 512 }

END {
    n = length(doc)
    skipws()
    if (pos > n) { die("the body is empty") }
    if (substr(doc, pos, 1) != "{") { die("the get-roots answer is not a JSON object") }
    if (!parse_object(0)) { die(err) }
    skipws()
    if (pos <= n) { die("trailing data after the JSON object at offset " pos) }
    if (nkey != 1) { die("no top-level \"certificates\" key in the JSON object") }
    if (ncert < 1) { die("the \"certificates\" array is empty (a running ctfe always has trusted roots)") }
    for (k = 1; k <= ncert; k++) {
        v = cert[k]
        if (v == "") { die("certificate #" k " is an empty string") }
        if (length(v) % 4 != 0) {
            die("certificate #" k " is not base64: length " length(v) " is not a multiple of 4")
        }
        if (v !~ /^[A-Za-z0-9+\/]+={0,2}$/) {
            die("certificate #" k " is not base64: character outside A-Za-z0-9+/= or padding not at the end")
        }
        print v
    }
    exit 0
}

function die(msg) {
    print "CT-GATE-JSON: " msg > diag
    close(diag)
    exit 1
}

function skipws(   c) {
    while (pos <= n) {
        c = substr(doc, pos, 1)
        if (c == " " || c == "\t" || c == "\n" || c == "\r") pos++
        else return
    }
}

function parse_object(depth,   key, c) {
    pos++                                  # consume '{'
    skipws()
    if (substr(doc, pos, 1) == "}") { pos++; return 1 }
    while (1) {
        skipws()
        if (substr(doc, pos, 1) != "\"") {
            err = "object key at offset " pos " is not a string"
            return 0
        }
        key = parse_string()
        if (err != "") return 0
        skipws()
        if (substr(doc, pos, 1) != ":") {
            err = "missing ':' after the key \"" key "\" at offset " pos
            return 0
        }
        pos++
        if (depth == 0 && key == "certificates") {
            nkey++
            if (nkey > 1) {
                err = "duplicate top-level \"certificates\" key (ambiguous answer)"
                return 0
            }
            skipws()
            if (substr(doc, pos, 1) != "[") {
                err = "\"certificates\" is not an array"
                return 0
            }
            if (!parse_array(1, 1)) return 0
        } else {
            if (!parse_value(depth + 1)) return 0
        }
        skipws()
        c = substr(doc, pos, 1)
        if (c == ",") { pos++; continue }
        if (c == "}") { pos++; return 1 }
        err = "expected ',' or '}' at offset " pos
        return 0
    }
}

function parse_array(depth, capture,   c, v) {
    pos++                                  # consume '['
    skipws()
    if (substr(doc, pos, 1) == "]") { pos++; return 1 }
    while (1) {
        skipws()
        if (capture) {
            if (substr(doc, pos, 1) != "\"") {
                err = "certificate entry " (ncert + 1) " is not a string"
                return 0
            }
            if (ncert >= MAX_CERTS) {
                err = "the \"certificates\" array has more than " MAX_CERTS " entries"
                return 0
            }
            v = parse_string()
            if (err != "") return 0
            ncert++
            cert[ncert] = v
        } else {
            if (!parse_value(depth + 1)) return 0
        }
        skipws()
        c = substr(doc, pos, 1)
        if (c == ",") { pos++; continue }
        if (c == "]") { pos++; return 1 }
        err = "expected ',' or ']' at offset " pos
        return 0
    }
}

function parse_value(depth,   c) {
    skipws()
    if (pos > n) { err = "unexpected end of document"; return 0 }
    c = substr(doc, pos, 1)
    if (c == "{") return parse_object(depth)
    if (c == "[") return parse_array(depth, 0)
    if (c == "\"") { parse_string(); return err == "" }
    if (c == "t") return literal("true")
    if (c == "f") return literal("false")
    if (c == "n") return literal("null")
    return parse_number()
}

function parse_string(   c, out) {
    pos++                                  # consume opening quote
    out = ""
    while (pos <= n) {
        c = substr(doc, pos, 1)
        if (c == "\"") { pos++; return out }
        if (c == "\\") {
            err = "a JSON string escape at offset " pos " is not accepted in a get-roots answer"
            return ""
        }
        if (c == "\n" || c == "\t" || c == "\r") {
            err = "a raw control character inside a JSON string at offset " pos
            return ""
        }
        out = out c
        pos++
    }
    err = "unterminated JSON string"
    return ""
}

function parse_number(   start, c) {
    start = pos
    if (substr(doc, pos, 1) == "-") pos++
    c = substr(doc, pos, 1)
    if (c == "0") {
        pos++
    } else if (c ~ /[1-9]/) {
        while (pos <= n && substr(doc, pos, 1) ~ /[0-9]/) pos++
    } else {
        err = "invalid JSON value at offset " start
        return 0
    }
    if (pos <= n && substr(doc, pos, 1) == ".") {
        pos++
        if (substr(doc, pos, 1) !~ /[0-9]/) { err = "invalid JSON number at offset " start; return 0 }
        while (pos <= n && substr(doc, pos, 1) ~ /[0-9]/) pos++
    }
    c = substr(doc, pos, 1)
    if (c == "e" || c == "E") {
        pos++
        c = substr(doc, pos, 1)
        if (c == "+" || c == "-") pos++
        if (substr(doc, pos, 1) !~ /[0-9]/) { err = "invalid JSON number at offset " start; return 0 }
        while (pos <= n && substr(doc, pos, 1) ~ /[0-9]/) pos++
    }
    return 1
}

function literal(word) {
    if (substr(doc, pos, length(word)) != word) {
        err = "invalid JSON literal at offset " pos
        return 0
    }
    pos += length(word)
    return 1
}
CT_GATE_AWK

: > "$tmp.diag"
awk -v diag="$tmp.diag" -f "$tmp.awk" "$tmp" > "$tmp.certs" || \
    fail "body is not a structurally valid get-roots answer: $(head -n 1 "$tmp.diag" 2>/dev/null)"
[ -s "$tmp.certs" ] || fail 'the "certificates" array is empty (a running ctfe always has trusted roots)'
ncerts="$(wc -l < "$tmp.certs")"

# 3./4. Every element must decode to a DER SEQUENCE whose declared length is the
#       actual size, and whose first inner element is again a SEQUENCE.
hbyte() {
    printf '%s\n' "$hdr" | sed -n "${1}p"
}

i=0
first_der=""
while IFS= read -r cert_b64; do
    i=$((i + 1))
    printf '%s' "$cert_b64" > "$tmp.b64"
    if ! base64 -d < "$tmp.b64" > "$tmp.der" 2>"$tmp.err"; then
        fail "certificate #${i} is not decodable base64: $(head -n 1 "$tmp.err" 2>/dev/null)"
    fi
    size="$(wc -c < "$tmp.der")"
    [ "$size" -gt 0 ] || fail "certificate #${i} decodes to zero bytes"
    hdr="$(od -An -tu1 -N 8 "$tmp.der" | tr -s ' ' '\n' | sed '/^$/d')"
    b0="$(hbyte 1)"
    [ -n "$b0" ] || fail "certificate #${i}: the decoded payload is empty"
    [ "$b0" -eq 48 ] || fail "certificate #${i} does not start with the DER SEQUENCE tag 0x30 (first byte ${b0})"
    b1="$(hbyte 2)"
    [ -n "$b1" ] || fail "certificate #${i}: the DER header is truncated after the tag byte"
    if [ "$b1" -lt 128 ]; then
        clen="$b1"
        hlen=2
    elif [ "$b1" -eq 128 ]; then
        fail "certificate #${i} uses the BER indefinite-length form (0x80); DER requires a definite length"
    elif [ "$b1" -le 132 ]; then
        nb=$((b1 - 128))
        clen=0
        k=1
        while [ "$k" -le "$nb" ]; do
            v="$(hbyte $((k + 2)))"
            [ -n "$v" ] || fail "certificate #${i}: the length header is truncated after ${k} byte(s)"
            if [ "$k" -eq 1 ] && [ "$v" -eq 0 ]; then
                fail "certificate #${i}: non-minimal DER length encoding (leading zero byte)"
            fi
            clen=$((clen * 256 + v))
            k=$((k + 1))
        done
        hlen=$((2 + nb))
    else
        fail "certificate #${i}: length prefix byte 0x8$((b1 - 128)) would mean a length header longer than 4 bytes, impossible for an X.509 certificate"
    fi
    want=$((hlen + clen))
    [ "$want" -eq "$size" ] || fail "certificate #${i}: the DER SEQUENCE declares ${clen} content byte(s) behind a ${hlen}-byte header = ${want}, but the base64 payload decodes to ${size} byte(s)"
    [ "$clen" -ge "$min_cert" ] || fail "certificate #${i}: the DER content is only ${clen} byte(s), below the ${min_cert}-byte floor for an X.509 certificate"
    inner="$(hbyte $((hlen + 1)))"
    [ -n "$inner" ] || fail "certificate #${i}: no byte after the SEQUENCE header"
    [ "$inner" -eq 48 ] || fail "certificate #${i}: the first element inside the SEQUENCE has tag ${inner}, not SEQUENCE (48) - not an X.509 Certificate"
    [ -n "$first_der" ] || first_der="$size"
done < "$tmp.certs"

echo "CT-GATE: OK http=${code} certificates=${ncerts} first_cert_der_bytes=${first_der} url=${url}"
exit 0
