#!/bin/sh
# P8C #327 - strict readiness gate for the internal CT log (RFC 6962 get-roots).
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
#   2. the body is a non-empty JSON object carrying a "certificates" array;
#   3. the first element of that array is a base64 string that decodes to a
#      DER-encoded X.509 certificate (DER SEQUENCE, long-form length).
# Anything else - 404, 5xx, redirect, empty body, HTML error page, empty
# "certificates", non-base64 or non-DER payload, DNS failure, connection refused,
# timeout - exits non-zero. The Fulcio pod therefore never starts and the
# Deployment rollout never completes.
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
# reject a healthy log.
#
# ENVIRONMENT
#   CT_ROOTS_URL     required. e.g.
#                    http://ctlog.sigstore.svc/sigstorescaffolding/ct/v1/get-roots
#   CT_GATE_TIMEOUT  optional, default 10 - total per-request timeout, seconds
#
# DEPENDENCIES
# busybox `sh` and `curl` only: no sed/grep/od/base64/jq/openssl, so the gate
# cannot break because of a missing applet inside the pinned image
# (docker.io/curlimages/curl@sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40).
# The check is deliberately structural; cryptographic validation of the log's keys
# and of an embedded SCT belongs to the sign-off window and to the verifier, not
# to a pod-startup gate.
set -u

fail() {
    echo "CT-GATE: FAIL: $*" >&2
    exit 1
}

url="${CT_ROOTS_URL:-}"
[ -n "$url" ] || fail "CT_ROOTS_URL is empty"
timeout="${CT_GATE_TIMEOUT:-10}"

tmp="${TMPDIR:-/tmp}/ct-gate.$$"
trap 'rm -f "$tmp" "$tmp.err"' EXIT INT TERM

# 1. HTTP status must be exactly 200. `-sS` keeps stdout clean but still reports
#    transport errors. No --fail: an error status must be observed and reported
#    instead of becoming a silent non-zero exit with no diagnostic.
code="$(curl -sS -o "$tmp" -w '%{http_code}' --max-time "$timeout" "$url" 2>"$tmp.err")"
rc=$?
if [ "$rc" -ne 0 ]; then
    fail "transport error (curl exit $rc) for $url: $(cat "$tmp.err" 2>/dev/null)"
fi
[ "$code" = "200" ] || fail "unexpected HTTP status ${code:-none} (want 200) from $url"

# 2. Body must be a JSON object carrying a "certificates" array.
body="$(cat "$tmp")"
[ -n "$body" ] || fail "empty body from $url"
case "$body" in
*'{'*'}'*) : ;;
*) fail "body is not a JSON object" ;;
esac
case "$body" in
*'"certificates"'*) : ;;
*) fail 'body has no "certificates" field' ;;
esac

rest="${body#*\"certificates\"}"
case "$rest" in
*'['*']'*) : ;;
*) fail '"certificates" is not an array' ;;
esac
cert="${rest#*\[}"
cert="${cert%%\]*}"
case "$cert" in
*'"'*) : ;;
*) fail '"certificates" array is empty (a running ctfe always has trusted roots)' ;;
esac
cert="${cert#*\"}"
cert="${cert%%\"*}"
[ -n "$cert" ] || fail "first certificate is an empty string"

# 3. Base64 alphabet, DER SEQUENCE header, plausible X.509 length.
case "$cert" in
*[!A-Za-z0-9+/=]*) fail "first certificate is not base64" ;;
esac
case "$cert" in
MII*) : ;;
*) fail "first certificate does not decode to a DER SEQUENCE (missing MII header)" ;;
esac
[ "${#cert}" -ge 400 ] || fail "first certificate is too short (${#cert} base64 chars) to be an X.509 certificate"

echo "CT-GATE: OK http=${code} certificates=present first_cert_b64_len=${#cert} url=${url}"
exit 0
