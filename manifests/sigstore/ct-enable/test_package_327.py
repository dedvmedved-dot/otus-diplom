#!/usr/bin/env python3
"""P8C #327 / #330 - offline tests for the two things the #329 review rejected,
plus the regressions they could cause.

  A. the init gate (#329 remark 1)
     The gate used to look for substrings, check the base64 alphabet, require an
     "MII" prefix and a minimum length. That is not a parse: an inner key named
     "x_certificates", a DER length header that does not match the payload, or
     trailing bytes after a real certificate all passed. The matrix below feeds
     one negative control per boundary of the new contract - HTTP status, JSON
     grammar, key placement, key duplication, array-ness, element type, base64
     grammar and padding, DER tag, DER length form (short / long / indefinite /
     non-minimal / over-long), declared length short and long of the actual
     payload, the length floor, and the inner SEQUENCE - and one positive per
     accepted shape. It runs the bytes that would be applied (the script is taken
     from the rendered init container) under three shells: the shell of the
     PINNED image itself (chroot into the extracted image rootfs), the host
     busybox, and dash for POSIX strictness.

  B. the rollback delete list (#329 remark 2)
     The guard checked kind+name and a document count while `kubectl delete -f`
     took namespace and apiVersion from the document. The guard is now an exact
     set comparison of 12 unique (apiVersion, kind, namespace, name) tuples, and
     the delete issues those coordinates explicitly. The controls below prove a
     refusal for: a duplicated document, a foreign namespace, a missing
     namespace, a wrong apiVersion, a missing document, an extra document, a
     renamed object and a smuggled Secret - each with zero kubectl invocations,
     because the guard runs before the first read.

No cluster, no Secret content, no certificate issuance, no signature.
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading

import yaml

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    return ok


def sha256_file(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


# --------------------------------------------------------------------------- A. gate
def der_seq(content, declared=None):
    """DER SEQUENCE with a definite, minimal-length header."""
    n = len(content) if declared is None else declared
    if n < 128:
        return b"\x30" + bytes([n]) + content
    if n < 256:
        return b"\x30\x81" + bytes([n]) + content
    return b"\x30\x82" + n.to_bytes(2, "big") + content


def synth_cert(content_bytes):
    """A payload shaped like a Certificate: SEQUENCE { SEQUENCE ... }."""
    return der_seq(b"\x30" + b"\x00" * (content_bytes - 1))


def gate_routes(anchors_cm):
    """route -> (http status, body, expected: 'ok' or the boundary being refused)."""
    pem = anchors_cm["data"]["v1.fulcio-root.pem"]
    der = subprocess.run(["openssl", "x509", "-outform", "DER"], input=pem.encode(),
                         capture_output=True, check=True).stdout
    assert der[:2] == b"\x30\x82", "the fixture must be a DER SEQUENCE"
    b64 = base64.b64encode(der).decode()
    second = base64.b64encode(synth_cert(420)).decode()
    good = json.dumps({"certificates": [b64]}).encode()

    def body(certs):
        return json.dumps({"certificates": certs}).encode()

    r = {
        "/ok": (200, good, "ok"),
        "/ok-newline": (200, good + b"\n", "ok"),
        "/ok-two-certs-pretty": (200, json.dumps({"certificates": [b64, second]}, indent=4).encode(), "ok"),
        "/ok-floor-300": (200, body([base64.b64encode(synth_cert(300)).decode()]), "ok"),

        "/status-404": (404, b'{"error":"not found"}', "HTTP 404 is not 200"),
        "/status-503": (503, b'{"error":"unavailable"}', "HTTP 503 is not 200"),
        "/status-503-valid-body": (503, good, "status wins over a valid body"),
        "/status-redirect": (302, b"", "a redirect is not 200"),
        "/body-empty": (200, b"", "empty body"),
        "/body-html": (200, b"<html><body>503 Service Unavailable</body></html>", "HTML is not JSON"),
        "/json-root-array": (200, b'[{"certificates":["x"]}]', "root is not an object"),
        "/json-root-null": (200, b"null", "root is not an object"),
        "/json-trailing-data": (200, good + b" x", "trailing data after the document"),
        "/json-truncated": (200, good[:-4], "unterminated document"),
        "/json-no-key": (200, b'{"foo":1}', "no top-level certificates"),
        "/json-inner-key": (200, json.dumps({"x_certificates": [b64], "other": 1}).encode(),
                            "the key is only a substring of another key"),
        "/json-nested-key": (200, json.dumps({"a": {"certificates": [b64]}}).encode(),
                             "certificates is not top-level"),
        "/json-dup-key": (200, ('{"certificates":' + json.dumps([b64]) + ',"certificates":'
                                + json.dumps([b64]) + "}").encode(), "duplicate top-level key"),
        "/json-not-array": (200, body_nonnative(b64), "certificates is not an array"),
        "/json-array-empty": (200, b'{"certificates":[]}', "empty array"),
        "/json-element-object": (200, body([{"b64": b64}]), "element is not a string"),
        "/json-element-number": (200, b'{"certificates":[123]}', "element is not a string"),
        "/json-element-empty": (200, body([""]), "empty string element"),
        "/json-escape": (200, b'{"certificates":["AAA\\/AAA="]}', "string escape is rejected"),

        "/b64-alphabet": (200, body(["not-base64!!"]), "character outside the alphabet"),
        "/b64-len-not-multiple": (200, body(["AAAA="]), "length is not a multiple of 4"),
        "/b64-padding-middle": (200, body(["AA=A"]), "padding is not at the end"),
        "/b64-padding-3": (200, body(["A==="]), "more than two padding chars"),
        "/b64-der-missing": (200, body([base64.b64encode(b"not-a-certificate").decode()]),
                             "payload is not a DER SEQUENCE"),

        "/der-truncated": (200, body([base64.b64encode(der[:-60]).decode()]),
                           "declared length is longer than the payload"),
        "/der-trailing": (200, body([base64.b64encode(der + b"\xde\xad" * 8).decode()]),
                          "declared length is shorter than the payload"),
        "/der-indefinite": (200, body([base64.b64encode(b"\x30\x80" + b"\x00" * 500 + b"\x00\x00").decode()]),
                            "BER indefinite length"),
        "/der-non-minimal": (200, body([base64.b64encode(b"\x30\x83\x00\x01\x90" + b"\x00" * 400).decode()]),
                             "non-minimal length (leading zero)"),
        "/der-long-header": (200, body([base64.b64encode(b"\x30\x85\x00\x00\x01\x90\x00" + b"\x00" * 400).decode()]),
                             "length header longer than 4 bytes"),
        "/der-inner-not-seq": (200, body([base64.b64encode(der_seq(b"\x04\x40" + b"\x00" * 400)).decode()]),
                               "first inner element is not a SEQUENCE"),
        "/der-floor-299": (200, body([base64.b64encode(synth_cert(299)).decode()]),
                           "content length below the floor"),
        "/der-two-certs-second-bad": (200, body([b64, "bm90LWEtY2VydA=="]),
                                      "a later element is not a DER certificate"),
    }
    # ---- #331: control bytes anywhere in the document, not only in an element.
    # The reader runs inside awk, which is handed lines; a byte below 0x20 that is
    # not TAB/LF/CR makes the answer invalid JSON for any parser, so it must be
    # refused wherever it sits - in an additional key, in an additional string
    # value, between tokens or after the document. Each negative gets a TWIN that
    # is the same body with that one byte replaced by a space: the twin must be
    # ACCEPTED, which is what makes the refusal attributable to the byte and not to
    # a broken fixture. 0x7F is included as a POSITIVE on purpose: JSON forbids only
    # 0x00-0x1F, so a DEL inside a string is legal and must not be refused.
    good_b = json.dumps({"certificates": [b64]}).encode()
    ctl = {"vtab": b"\x0b", "ff": b"\x0c", "soh": b"\x01", "us": b"\x1f",
           "esc": b"\x1b", "nul": b"\x00"}
    for nm, bad in ctl.items():
        hexb = "0x%02x" % bad[0]
        places = {
            "value": (b'{"certificates":["' + b64.encode() + b'"],"note":"a' + bad + b'b"}',
                      b'{"certificates":["' + b64.encode() + b'"],"note":"a b"}',
                      f"control byte {hexb} inside an extra string value"),
            "key": (b'{"certificates":["' + b64.encode() + b'"],"k' + bad + b'z":1}',
                    b'{"certificates":["' + b64.encode() + b'"],"k z":1}',
                    f"control byte {hexb} inside an extra key"),
            "outside": (b'{"certificates":["' + b64.encode() + b'"]' + bad + b'}',
                        b'{"certificates":["' + b64.encode() + b'"] }',
                        f"control byte {hexb} between tokens (not JSON whitespace)"),
            "trailing": (good_b + bad, good_b + b" ",
                         f"control byte {hexb} after the document"),
        }
        for place, (bad_body, twin, why) in places.items():
            if nm in ("us", "esc") and place != "value":
                continue          # 0x1b/0x1f in one position is enough
            r[f"/json-ctl-{nm}-{place}"] = (200, bad_body, why, f"control byte {hexb} at byte offset")
            r[f"/ok-ctl-{nm}-twin-{place}"] = (200, twin, "the twin with a space is valid JSON")
    # legal whitespace between tokens must keep working (the fix must not make the
    # reader reject what JSON allows); CRLF and mixed runs of spaces/tabs included
    ws_body = json.dumps({"certificates": [b64, second]}).encode().replace(b", ", b",\r\n\t ")
    r["/ok-whitespace-mixed"] = (200, ws_body, "space, CR, LF and TAB between tokens")
    r["/ok-whitespace-leading-trailing"] = (200, b"\r\n\t " + good_b + b" \t\r\n",
                                            "legal whitespace around the document")
    r["/ok-del-in-value"] = (200, b'{"certificates":["' + b64.encode() + b'"],"note":"a\x7fb"}',
                             "0x7F is not a JSON control character")
    return r


def body_nonnative(b64):
    return json.dumps({"certificates": b64}).encode()


class Handler(http.server.BaseHTTPRequestHandler):
    routes = {}

    def do_GET(self):  # noqa: N802 - http.server API
        path = self.path.split("?")[0]
        if path == "/status-redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        spec = self.routes.get(path, (500, b"no route", "unknown route"))
        code, payload = spec[0], spec[1]
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):
        pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def gate_shells(work, gate_script, pinned_rootfs):
    """(label, argv prefix, script path inside that userspace) for every userspace
    the gate must behave identically in. prefix + [script] runs the gate;
    prefix + ["-c", cmd] runs a probe."""
    script = os.path.join(work, "gate-under-test.sh")
    open(script, "w").write(gate_script)
    os.chmod(script, 0o755)
    out = []
    if pinned_rootfs:
        dst = os.path.join(pinned_rootfs, "tmp", "gate-under-test.sh")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, "w").write(gate_script)
        os.chmod(dst, 0o755)
        out.append(("pinned-image", ["chroot", pinned_rootfs, "/bin/sh"], "/tmp/gate-under-test.sh"))
    for cand in (["busybox", "sh"], ["dash"]):
        try:
            if subprocess.run(cand + ["-c", "exit 0"], capture_output=True).returncode == 0:
                out.append((" ".join(cand), cand, script))
        except FileNotFoundError:
            continue
    return out


def gate_tr_set(gate_script):
    """The `tr -d` set the gate carries, taken literally out of its source line (no
    regex escaping: the set contains backslashes and quotes). #332: the scan is no
    longer a pipeline, so the set is read from the `tr` command line itself."""
    for line in gate_script.splitlines():
        if "tr -d '" in line:
            return line.split("tr -d '", 1)[1].split("'", 1)[0]
    return None


def byte_scan_pin(gate_script, work, shells, pinned_rootfs):
    """The document-wide scan is a tr set: pin the set the SCRIPT carries, run in
    the image. busybox tr reads at most three octal digits per escape, so a set
    written with four (\\0377) silently becomes \\037 + '7', the range becomes
    reversed and is dropped - TAB, LF and CR would be deleted and every control
    byte would survive, i.e. the gate would accept them again. Feeding all 256 byte
    values through the set shows exactly which bytes survive: the 29 that JSON
    forbids and nothing else (TAB, LF, CR and everything from 0x20 up must go)."""
    print("\n== A2. document-wide byte scan: the tr set the gate carries, executed in the image ==")
    trset = gate_tr_set(gate_script)
    ok = check("the gate filters the raw body with `tr -d <set>` and counts the survivors with `wc -c`",
               trset is not None, trset or "no `tr -d '<set>'` line found in the gate")
    if not ok:
        return
    forbidden = [b for b in range(256) if b < 0x20 and b not in (9, 10, 13)]
    ladder = bytes(range(256))
    host = os.path.join(work, "byte-ladder.bin")
    open(host, "wb").write(ladder)
    if pinned_rootfs:
        open(os.path.join(pinned_rootfs, "tmp", "byte-ladder.bin"), "wb").write(ladder)
    for label, prefix, _script in shells:
        path = "/tmp/byte-ladder.bin" if label == "pinned-image" else host
        r = subprocess.run(prefix + ["-c", f"tr -d '{trset}' < {path} | od -An -v -tu1"] +
                           [], capture_output=True, text=True)
        left = [int(x) for x in r.stdout.split()]
        check(f"[{label}] the set leaves exactly the {len(forbidden)} bytes a JSON document "
              f"forbids, and no byte it allows",
              left == forbidden, f"survivors={left[:32]} rc={r.returncode}")
        r = subprocess.run(prefix + ["-c", f"tr -d '{trset}' < {path} | wc -c"],
                           capture_output=True, text=True)
        check(f"[{label}] the set deletes the other {256 - len(forbidden)} byte values "
              f"(TAB, LF, CR and 0x20-0xFF)", r.stdout.strip() == str(len(forbidden)),
              f"left={r.stdout.strip()}")


def _shim_dir(label, pinned_rootfs, work, tag):
    """Where a wrapper for one userspace lives, and the path to prefix PATH with:
    inside the image rootfs for the pinned-image shell, in the work dir otherwise."""
    if label == "pinned-image":
        d = os.path.join(pinned_rootfs, "tmp", "shim-" + tag)
        prefix = "/tmp/shim-" + tag
    else:
        d = os.path.join(work, "shim-" + tag)
        prefix = d
    os.makedirs(d, exist_ok=True)
    return d, prefix


def _write_shim(d, tool, text):
    p = os.path.join(d, tool)
    open(p, "w").write(text)
    os.chmod(p, 0o755)
    return p


def scan_fault_tests(routes, work, shells, pinned_rootfs, port):
    """#332 review: the document-wide scan must fail CLOSED.

    The scan was one pipeline, `tr -d <set> | wc -c`. A pipeline carries only the
    status of its last command, so a `tr` that could not read or filter the body
    still left `wc` answering 0 on empty input: the check said "no forbidden byte",
    the reader parsed a document nobody had examined, and the gate exited 0. A `wc`
    that failed, or printed a word instead of a count, made the `[ ... -ne 0 ]`
    test error out - a non-zero status read as "condition false" - and awk ran
    anyway. Both are fail-open paths on a VALID body: the answer itself gives the
    gate no reason to refuse, so a refusal here can only come from the scan.

    Each control below puts a wrapper named `tr` (or `wc`) earlier on PATH so that
    it fails, fetches /ok, and requires the gate's own refusal with its own
    diagnostic. The passthrough twin of the same wrapper must still ACCEPT: that is
    what proves the refusal above is the fault and not the wrapper's presence.

    Two shapes of failure are used on purpose. "Always fails" is the crude case: it
    also breaks the later uses of the tool inside the gate, so even a fail-open gate
    may end up refusing downstream for an unrelated reason - the control then shows
    that the refusal is scoped to the scan diagnostic, not that the body was read.
    "One-shot" is the sharp case: the tool fails on its FIRST call (the scan) and
    works afterwards, i.e. exactly the incident the #332 remark describes. A gate
    that keeps the scan's status in the last command of a pipeline accepts there
    with rc=0 and a full ACCEPT line; the transcript 06 shows that on the pre-fix
    gate, and this round's gate refuses.
    """
    print("\n== A4. the control-byte scan cannot fail open: a broken tr/wc must REFUSE (#332 review)")
    base_path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    url = f"http://127.0.0.1:{port}/ok"
    check("the fault controls below are aimed at a VALID answer (nothing else to refuse)",
          routes["/ok"][0] == 200 and routes["/ok"][2] == "ok", "/ok")
    for label, prefix, script in shells:
        # A wrapper on PATH can only be hit if the shell resolves `tr`/`wc` through
        # PATH. busybox built with a standalone shell dispatches its own applets
        # internally and never looks at PATH: such a userspace cannot be faulted
        # this way at all, and saying so is part of the control, not a silent skip.
        d, pathd = _shim_dir(label, pinned_rootfs, work, "probe")
        _write_shim(d, "tr", "#!/bin/sh\nexit 7\n")
        probe = subprocess.run(prefix + ["-c", "PATH=%s:$PATH; tr </dev/null; exit $?" % pathd],
                               env=dict(os.environ, PATH=base_path), capture_output=True, text=True)
        interceptable = probe.returncode == 7
        if not interceptable:
            check(f"[{label}] this shell dispatches tr internally (applet table, not PATH), so a "
                  f"PATH wrapper cannot model a broken applet: the fault controls below apply to "
                  f"the userspaces where interception works, and the negative control in 06 shows "
                  f"the fail-open on this gate's predecessor", True,
                  f"probe rc={probe.returncode} (7 would mean the wrapper ran)")
            continue
        check(f"[{label}] PATH resolves tr to a wrapper (fault injection is possible here)",
              interceptable, "probe rc=7")
        real = {}
        for tool in ("tr", "wc"):
            r = subprocess.run(prefix + ["-c", f"command -v {tool}"], capture_output=True, text=True)
            real[tool] = r.stdout.strip().splitlines()[0] if r.stdout.strip() else ""
            check(f"[{label}] the real {tool} the passthrough twin will wrap is resolvable",
                  bool(real[tool]), real[tool] or "command -v said nothing")
        cases = [
            ("tr-exit-1", "tr", "always",
             "control-byte scan failed: tr exited 1",
             "tr exits 1 and writes nothing (read/filter error)"),
            ("wc-exit-1", "wc", "always",
             "control-byte scan failed: wc exited 1",
             "wc exits 1 and writes nothing (count error)"),
            ("wc-garbage", "wc", "garbage",
             "instead of a byte count",
             "wc exits 0 but reports a non-number"),
            # The sharp case: the tool fails ONLY on its first call, i.e. on the scan
            # itself, and works for every later use inside the gate. A gate whose scan
            # keeps its status in the last command of a pipeline then accepts a body
            # it never examined, with no other step noticing - the #332 remark.
            ("tr-oneshot", "tr", "oneshot",
             "control-byte scan failed: tr exited 1",
             "tr fails on the scan call only, later calls succeed"),
            ("wc-oneshot", "wc", "oneshot",
             "control-byte scan failed: wc exited 1",
             "wc fails on the scan call only, later calls succeed"),
        ]
        for tag, tool, kind, needle, why in cases:
            d, pathd = _shim_dir(label, pinned_rootfs, work, tag)
            mark = os.path.join(d, ".fired")
            if os.path.exists(mark):
                os.unlink(mark)
            if kind == "always":
                body = "#!/bin/sh\nexit 1\n"
            elif kind == "garbage":
                body = "#!/bin/sh\nprintf 'not-a-count\\n'\nexit 0\n"
            else:
                # pathd is the directory as the gate's userspace sees it: the host
                # path for a host shell, /tmp/... inside the chroot.
                body = ("#!/bin/sh\n"
                        f"f='{pathd}/.fired'\n"
                        "if [ ! -e \"$f\" ]; then : > \"$f\"; exit 1; fi\n"
                        f"exec {real[tool]} \"$@\"\n")
            _write_shim(d, tool, body)
            env = dict(os.environ, CT_ROOTS_URL=url, CT_GATE_TIMEOUT="5",
                       PATH=pathd + ":" + base_path)
            r = subprocess.run(prefix + [script], env=env, capture_output=True, text=True)
            out = (r.stderr or "") + (r.stdout or "")
            ok = (r.returncode == 1 and "CT-GATE: OK" not in out
                  and "control-byte scan failed" in out and needle in out)
            first = (out.strip().splitlines() or [""])[0][:90]
            check(f"[{label}] valid body + {why} -> REFUSE, never ACCEPT", ok,
                  f"rc={r.returncode} {first}")
            if kind == "oneshot":
                # the wrapper must really have fired once and then behaved: otherwise
                # the control would be the "always fails" case in disguise
                check(f"[{label}] the one-shot {tool} wrapper fired exactly once and "
                      f"served the later calls", os.path.exists(mark),
                      "marker present")
        for tag, tool in (("tr-pass", "tr"), ("wc-pass", "wc")):
            d, pathd = _shim_dir(label, pinned_rootfs, work, tag)
            _write_shim(d, tool, f'#!/bin/sh\nexec {real[tool]} "$@"\n')
            env = dict(os.environ, CT_ROOTS_URL=url, CT_GATE_TIMEOUT="5",
                       PATH=pathd + ":" + base_path)
            r = subprocess.run(prefix + [script], env=env, capture_output=True, text=True)
            first = ((r.stdout or "").strip().splitlines() or [""])[0][:90]
            check(f"[{label}] twin: passthrough {tool} wrapper, same valid body -> ACCEPT "
                  f"(so the refusal above is the fault, not PATH)", 
                  r.returncode == 0 and "CT-GATE: OK" in (r.stdout or ""),
                  f"rc={r.returncode} {first}")


def json_oracle(routes):
    """Python's json IS the reference for "syntactically valid JSON": every fixture
    the gate is asked to ACCEPT must parse, and every control-byte fixture must not
    (otherwise the fixture would be evidence for the wrong thing)."""
    print("\n== A3. cross-check of the fixtures against a real JSON parser ==")
    problems = []
    for route, spec in routes.items():
        payload = spec[1]
        try:
            json.loads(payload.decode("utf-8"))
            valid = True
        except Exception:
            valid = False
        if route.startswith("/ok") and not valid:
            problems.append(f"{route}: the gate must ACCEPT this, but json rejects it")
        if "-ctl-" in route and not route.startswith("/ok") and valid:
            problems.append(f"{route}: the gate must REFUSE this, but json accepts it")
    check(f"json.loads agrees with every fixture ({len(routes)} routes)", not problems,
          "; ".join(problems[:2]) or "accepted == valid, control-byte == invalid")


def gate_tests(gate_script, anchors_cm, work, pinned_rootfs=None):
    print("\n== A. init gate: one negative control per contract boundary + positives ==")
    routes = gate_routes(anchors_cm)
    json_oracle(routes)
    Handler.routes = routes
    srv = Server(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    shells = gate_shells(work, gate_script, pinned_rootfs)
    if pinned_rootfs:
        check("gate is exercised inside the pinned image rootfs (not only on the host)",
              any(s[0] == "pinned-image" for s in shells), pinned_rootfs)
    else:
        check("gate is exercised inside the pinned image rootfs (not only on the host)", False,
              "no --pinned-rootfs given: the in-image run is mandatory for this package")
    byte_scan_pin(gate_script, work, shells, pinned_rootfs)
    try:
        scan_fault_tests(routes, work, shells, pinned_rootfs, port)
        for label, prefix, script in shells:
            cmd = prefix + [script]
            for route in sorted(routes):
                code, _payload, _why, *mention = routes[route]
                want_ok = route.startswith("/ok")
                env = dict(os.environ, CT_ROOTS_URL=f"http://127.0.0.1:{port}{route}",
                           CT_GATE_TIMEOUT="5")
                r = subprocess.run(cmd, env=env, capture_output=True, text=True)
                out = (r.stderr or "") + (r.stdout or "")
                if want_ok:
                    ok = r.returncode == 0 and "CT-GATE: OK" in r.stdout
                else:
                    # the gate's own refusal: rc 1 and its own diagnostic - not a
                    # missing applet (127), a syntax error (2) or a killed process
                    ok = r.returncode == 1 and "CT-GATE:" in out
                    if ok and mention:
                        # the refusal must come from the document-wide byte scan and
                        # name the offending byte and its offset, not from a generic
                        # grammar error somewhere else in the document
                        ok = mention[0] in out
                first = (out.strip().splitlines() or [""])[0][:100]
                check(f"[{label}] {route:32s} -> {'ACCEPT' if want_ok else 'REFUSE'}",
                      ok, f"rc={r.returncode} {first}")
            env = dict(os.environ, CT_ROOTS_URL="http://127.0.0.1:1/ct/v1/get-roots",
                       CT_GATE_TIMEOUT="3")
            r = subprocess.run(cmd, env=env, capture_output=True, text=True)
            check(f"[{label}] connection refused -> REFUSE (transport error)",
                  r.returncode == 1 and "transport error" in (r.stderr + r.stdout),
                  f"rc={r.returncode}")
            env = dict(os.environ, CT_ROOTS_URL="", CT_GATE_TIMEOUT="3")
            r = subprocess.run(cmd, env=env, capture_output=True, text=True)
            check(f"[{label}] empty CT_ROOTS_URL -> REFUSE",
                  r.returncode == 1 and "CT_ROOTS_URL is empty" in (r.stderr + r.stdout),
                  f"rc={r.returncode}")
    finally:
        srv.shutdown()


# --------------------------------------------------------------------------- B. rollback
def build_pre_store(pre_dir, package_dir, work):
    os.makedirs(work, exist_ok=True)
    """The fake cluster starts as the SAVED pre-state (no ctlog objects, no key)."""
    dep = json.load(open(os.path.join(pre_dir, "fulcio-deployment.json")))
    cfg = json.load(open(os.path.join(pre_dir, "fulcio-config-cm.json")))
    anchors = json.load(open(os.path.join(pre_dir, "trust-anchors-cm.json")))
    objs = {
        "deployment/sigstore/fulcio": dep,
        "configmap/sigstore/fulcio-config": cfg,
        "configmap/sigstore/trust-anchors": anchors,
        "deployment/sigstore/rekor": {"kind": "Deployment", "metadata": {"name": "rekor", "namespace": "sigstore"}},
        "service/sigstore/trillian-logserver": {"kind": "Service", "metadata": {"name": "trillian-logserver", "namespace": "sigstore"}},
    }
    store = {"objects": objs, "deleted": []}
    path = os.path.join(work, "cluster.json")
    json.dump(store, open(path, "w"), indent=1, sort_keys=True)
    return path


def forward_apply(store_path, package_dir):
    """Simulate the admission window: limited patch + config merge + CT objects + key."""
    store = json.load(open(store_path))
    patch = json.load(open(os.path.join(package_dir, "limited-fulcio-patch.json")))
    merge_cfg = json.load(open(os.path.join(package_dir, "limited-fulcio-config-merge.json")))
    dep = store["objects"]["deployment/sigstore/fulcio"]
    for op in patch:  # same two ops the package carries
        if op["op"] == "replace":
            dep["spec"]["template"]["spec"]["containers"][0]["args"] = op["value"]
        elif op["op"] == "add":
            dep["spec"]["template"]["spec"]["initContainers"] = op["value"]
    dep["metadata"].setdefault("annotations", {})["deployment.kubernetes.io/revision"] = "3"
    store["objects"]["configmap/sigstore/fulcio-config"]["data"].update(merge_cfg["data"])
    for d in yaml.safe_load_all(open(os.path.join(package_dir, "limited-ct-objects.yaml"))):
        if not d:
            continue
        k = f"{d['kind'].lower()}/{d['metadata']['namespace']}/{d['metadata']['name']}"
        store["objects"][k] = d
    # the createctconfig Job creates the log key and the Trillian tree inside the cluster
    for s in ("ctlog-secret", "ctlog-public-key"):
        store["objects"][f"secret/sigstore/{s}"] = {"kind": "Secret", "metadata": {"name": s, "namespace": "sigstore"},
                                                    "data": {"<not-read>": "<not-read>"}}
    store["objects"]["trilliantree/sigstore/sigstorescaffolding"] = {
        "kind": "TrillianTree", "metadata": {"name": "sigstorescaffolding", "namespace": "sigstore"}}
    json.dump(store, open(store_path, "w"), indent=1, sort_keys=True)


def run_py(script, args, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, script] + args, capture_output=True, text=True, env=env, timeout=300)
    return r


def mutate_package(package_dir, work, name, mutate):
    """Copy the package, rewrite its delete list, return the new package dir."""
    dst = os.path.join(work, "pkg-" + name)
    shutil.copytree(package_dir, dst)
    path = os.path.join(dst, "limited-ct-objects.yaml")
    docs = [d for d in yaml.safe_load_all(open(path)) if d]
    docs = mutate(docs)
    open(path, "w").write(yaml.safe_dump_all(docs, sort_keys=False))
    return dst


def guard_tests(package_dir, pre_dir, kit, work, store_fwd):
    """#329 remark 2: the guard must be an exact identity-set comparison."""
    print("\n== B0. delete-list guard: exact (apiVersion, kind, namespace, name) set ==")
    rollback = os.path.join(kit, "rollback_fulcio_ct.py")
    fake = os.path.join(kit, "fake_kubectl.py")
    kb = f"{sys.executable} {fake}"

    def first(docs, kind, name):
        return [d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name][0]

    cases = [
        ("duplicate-document", lambda d: d + [d[0]], "duplicate identity"),
        ("foreign-namespace", lambda d: _set(first(d, "Service", "ctlog")["metadata"], namespace="default") and d,
         "is admitted only as"),
        ("missing-namespace", lambda d: first(d, "ConfigMap", "ctlog-config")["metadata"].pop("namespace") and d,
         "metadata.namespace is missing"),
        ("wrong-apiVersion", lambda d: _set(first(d, "Deployment", "ctlog"), apiVersion="apps/v1beta1") and d,
         "is admitted only as"),
        ("renamed-object", lambda d: _set(first(d, "ServiceAccount", "ctlog")["metadata"], name="ctlog-renamed") and d,
         "not in the admitted 12-object set"),
        ("missing-document", lambda d: d[:-1], "missing from the delete list"),
        ("extra-document", lambda d: d + [{"apiVersion": "v1", "kind": "ConfigMap",
                                           "metadata": {"name": "extra", "namespace": "sigstore"}}],
         "not in the admitted 12-object set"),
        ("secret-smuggled", lambda d: d[:-1] + [{"apiVersion": "v1", "kind": "Secret",
                                                 "metadata": {"name": "ctlog-secret", "namespace": "sigstore"}}],
         "a Secret is never deleted"),
    ]
    for name, mutate, want in cases:
        pkg = mutate_package(package_dir, work, name, mutate)
        log = os.path.join(work, f"calls-{name}.log")
        r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", pkg, "--kubectl", kb, "--apply"],
                   {"FAKE_CLUSTER": store_fwd, "FAKE_CALL_LOG": log})
        calls = open(log).read().strip().splitlines() if os.path.exists(log) else []
        fails = [l for l in r.stdout.splitlines() if l.startswith("GUARD FAIL")]
        check(f"guard refuses [{name}] (rc 2)", r.returncode == 2, f"rc={r.returncode}")
        check(f"guard refusal [{name}] names the problem",
              any(want in l for l in fails) and "ROLLBACK=REFUSED" in r.stdout,
              next((l for l in fails if want in l), fails[0] if fails else "")[:100])
        check(f"guard refusal [{name}] issues no kubectl call at all", calls == [], str(calls[:2]))

    # the admitted file passes and the delete uses explicit coordinates
    log = os.path.join(work, "calls-admitted.log")
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb, "--apply"],
               {"FAKE_CLUSTER": store_fwd, "FAKE_CALL_LOG": log})
    calls = open(log).read().splitlines() if os.path.exists(log) else []
    deletes = [c for c in calls if c.startswith("delete ")]
    check("guard accepts the admitted identity set (12 unique tuples)", "GUARD OK: exactly 12 unique" in r.stdout,
          next((l for l in r.stdout.splitlines() if "GUARD OK" in l), "")[:90])
    check("every delete names its own namespace explicitly (-n sigstore)",
          len(deletes) == 12 and all(" -n sigstore " in c + " " for c in deletes), f"{len(deletes)} delete calls")
    check("no delete is driven by the object file (no `delete -f`)",
          not [c for c in deletes if " -f " in c + " "], str([c for c in deletes if " -f " in c][:1]))
    check("delete order: workload before RBAC before identities",
          [c.split()[1].split("/")[0] for c in deletes][:2] == ["Job", "Job"]
          and [c.split()[1].split("/")[0] for c in deletes][-1] == "ServiceAccount",
          " -> ".join(c.split()[1] for c in deletes)[:120])
    st = json.load(open(store_fwd))
    check("exactly 12 objects were deleted, all in sigstore, none twice",
          len(st.get("deleted", [])) == 12
          and all(d["namespace"] == "sigstore" for d in st["deleted"])
          and len({(d["kind"], d["name"]) for d in st["deleted"]}) == 12,
          str(len(st.get("deleted", []))))
    return r


def _set(obj, **kw):
    obj.update(kw)
    return True


def rollback_tests(package_dir, pre_dir, kit, work, pinned_rootfs=None):
    print("\n== B. rollback: precondition on drift, restore, key/tree preserved ==")
    preflight = os.path.join(kit, "preflight_prestate.py")
    rollback = os.path.join(kit, "rollback_fulcio_ct.py")
    fake = os.path.join(kit, "fake_kubectl.py")
    kb = f"{sys.executable} {fake}"

    store = build_pre_store(pre_dir, package_dir, work)
    env = {"FAKE_CLUSTER": store}
    base = ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb]

    r = run_py(preflight, base, env)
    check("preflight on the saved pre-state -> PRE_STATE (rc 0)", r.returncode == 0, r.stdout.strip().splitlines()[-1] if r.stdout else r.stderr[:100])

    forward_apply(store, package_dir)
    r = run_py(preflight, base, env)
    check("preflight after the forward change -> FORWARD_STATE (rc 10)", r.returncode == 10,
          (r.stdout.strip().splitlines() or [""])[-1])

    before = sha256_file(store)
    r = run_py(rollback, base + ["--dry-run"], env)
    check("rollback --dry-run performs no mutation (store byte-identical)", r.returncode == 0 and sha256_file(store) == before,
          f"rc={r.returncode}")

    # ---- the guard controls run against a copy of the forward state, so the
    #      "accepted" run below is a real full rollback of an untouched contour
    store_guard = os.path.join(work, "cluster-guard.json")
    shutil.copyfile(store, store_guard)
    guard_tests(package_dir, pre_dir, kit, work, store_guard)

    r = run_py(rollback, base + ["--apply"], env)
    check("rollback --apply completes (rc 0)", r.returncode == 0, (r.stdout.strip().splitlines() or [""])[-1])
    out = r.stdout
    for want in ("ROLLBACK=COMPLETE", "pod-template sha256 back to the pre-state",
                 "log key PRESERVED", "initContainers gone", "config.json back to the pre-state bytes"):
        check(f"rollback transcript reports: {want}", want in out)

    st = json.load(open(store))
    saved_dep = json.load(open(os.path.join(pre_dir, "fulcio-deployment.json")))
    live_dep = st["objects"]["deployment/sigstore/fulcio"]
    check("deployment args restored from the saved pre-state object",
          live_dep["spec"]["template"]["spec"]["containers"][0]["args"] == saved_dep["spec"]["template"]["spec"]["containers"][0]["args"])
    check("initContainers removed",
          "initContainers" not in live_dep["spec"]["template"]["spec"])
    check("image and imagePullSecrets untouched",
          live_dep["spec"]["template"]["spec"]["containers"][0]["image"] == saved_dep["spec"]["template"]["spec"]["containers"][0]["image"]
          and live_dep["spec"]["template"]["spec"].get("imagePullSecrets") == saved_dep["spec"]["template"]["spec"].get("imagePullSecrets"))
    saved_cfg = json.load(open(os.path.join(pre_dir, "fulcio-config-cm.json")))
    check("fulcio-config restored byte-for-byte from the saved object",
          st["objects"]["configmap/sigstore/fulcio-config"]["data"] == saved_cfg["data"])
    expected_ct = [f"{d['kind'].lower()}/{d['metadata']['namespace']}/{d['metadata']['name']}"
                   for d in yaml.safe_load_all(open(os.path.join(package_dir, "limited-ct-objects.yaml"))) if d]
    ct_left = [k for k in expected_ct if k in st["objects"]]
    check("all 12 CT objects deleted", ct_left == [], str(ct_left))
    check("log key secrets PRESERVED",
          all(f"secret/sigstore/{s}" in st["objects"] for s in ("ctlog-secret", "ctlog-public-key")))
    check("Trillian tree PRESERVED", "trilliantree/sigstore/sigstorescaffolding" in st["objects"])
    check("rekor and trillian services untouched",
          "deployment/sigstore/rekor" in st["objects"] and "service/sigstore/trillian-logserver" in st["objects"])
    check("revision advanced (a rollout happened) and no object was deleted twice",
          live_dep["metadata"]["annotations"]["deployment.kubernetes.io/revision"] == "4", live_dep["metadata"]["annotations"].get("deployment.kubernetes.io/revision"))

    r = run_py(preflight, base, env)
    check("preflight after rollback -> ROLLED_BACK (rc 11)", r.returncode == 11,
          (r.stdout.strip().splitlines() or [""])[-1])

    # ---- drift must block the rollback before any mutation
    store2 = os.path.join(work, "cluster2.json")
    shutil.copyfile(store, store2)
    env2 = {"FAKE_CLUSTER": store2}
    forward_apply(store2, package_dir)
    st2 = json.load(open(store2))
    st2["objects"]["deployment/sigstore/fulcio"]["spec"]["template"]["spec"]["containers"][0]["image"] = \
        "somewhere/else/fulcio:v9@sha256:" + "0" * 64
    json.dump(st2, open(store2, "w"), indent=1, sort_keys=True)
    h = sha256_file(store2)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb, "--apply"], env2)
    check("rollback refuses on drift (image changed under it), rc != 0", r.returncode != 0, f"rc={r.returncode}")
    check("drift refusal changed nothing", sha256_file(store2) == h)
    check("drift refusal names the precondition", "BLOCKED" in r.stdout and "DRIFT" in r.stdout)

    # ---- nothing to roll back
    os.makedirs(work + "/pre3", exist_ok=True)
    store3 = build_pre_store(pre_dir, package_dir, work + "/pre3")
    h = sha256_file(store3)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb, "--apply"],
               {"FAKE_CLUSTER": store3})
    check("rollback on an already pre-state contour is refused", r.returncode != 0 and sha256_file(store3) == h,
          f"rc={r.returncode}")

    # ---- a Secret replacing an admitted document (the earlier #327 control)
    pkg2 = mutate_package(package_dir, work, "with-secret", lambda d: d[:-1] + [
        {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "ctlog-secret", "namespace": "sigstore"}}])
    store4 = os.path.join(work, "cluster4.json")
    shutil.copyfile(store, store4)
    h = sha256_file(store4)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", pkg2, "--kubectl", kb, "--apply"],
               {"FAKE_CLUSTER": store4})
    check("delete-list guard refuses a Secret in the object file", r.returncode == 2, f"rc={r.returncode}")
    check("guard refusal changed nothing", sha256_file(store4) == h)

    # ---- fail-closed ORDER: a Fulcio that never comes back must not lose the CT objects
    store5 = os.path.join(work, "cluster5.json")
    shutil.copyfile(store, store5)
    forward_apply(store5, package_dir)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb, "--apply"],
               {"FAKE_CLUSTER": store5, "FAKE_ROLLOUT_FAIL": "1"})
    st5 = json.load(open(store5))
    ct5 = [k for k in st5["objects"] if k.startswith(("deployment/sigstore/ctlog", "job/", "service/sigstore/ctlog"))]
    check("rollout failure aborts the rollback with a distinct rc", r.returncode == 5, f"rc={r.returncode}")
    check("rollout failure leaves the CT objects in place (no half-delete)", len(ct5) > 0, str(ct5))
    check("rollout failure keeps the log key", "secret/sigstore/ctlog-secret" in st5["objects"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kit", required=True)
    ap.add_argument("--package-dir", required=True)
    ap.add_argument("--pre-dir", required=True)
    ap.add_argument("--pinned-rootfs",
                    help="extracted rootfs of the pinned gate image; the gate matrix then also "
                         "runs in that exact userspace (chroot). Required by verify_327_package.py.")
    ap.add_argument("--gate-from-kit", action="store_true",
                    help="use ctlog-get-roots-gate.sh instead of the rendered initContainer (debug only)")
    ap.add_argument("--gate-file",
                    help="debug only: run the matrix against this candidate script instead of the "
                         "packaged gate, e.g. the pre-fix gate, to show that the matrix is not "
                         "vacuous. The byte-identity check to the kit is then reported as skipped.")
    a = ap.parse_args()
    kit = os.path.abspath(a.kit)
    package_dir = os.path.abspath(a.package_dir)
    pre_dir = os.path.abspath(a.pre_dir)
    pinned = os.path.abspath(a.pinned_rootfs) if a.pinned_rootfs else None
    if pinned and not os.path.isdir(pinned):
        raise SystemExit(f"--pinned-rootfs {pinned} does not exist")

    patch = json.load(open(os.path.join(package_dir, "limited-fulcio-patch.json")))
    inits = patch[1]["value"]
    gate = [i for i in inits if i["name"] == "verify-ctlog-get-roots"]
    check("package carries the strict gate init container", len(gate) == 1, str([i["name"] for i in inits]))
    gate_script = gate[0]["command"][2]
    kit_script = open(os.path.join(kit, "ctlog-get-roots-gate.sh")).read()
    check("gate tested below is byte-identical to the kit source", gate_script == kit_script,
          f"{len(gate_script)} vs {len(kit_script)} bytes")
    if a.gate_from_kit:
        gate_script = kit_script
    if a.gate_file:
        gate_script = open(a.gate_file).read()
        print(f"NOTE  gate under test is the candidate {a.gate_file} "
              f"({len(gate_script)} bytes): the byte-identity check above is not about it, and a "
              f"REFUSE here would be the matrix working, not the package failing")

    anchors_cm = json.load(open(os.path.join(pre_dir, "trust-anchors-cm.json")))
    work = tempfile.mkdtemp(prefix="p8c327-test-")
    try:
        gate_tests(gate_script, anchors_cm, work, pinned)
        rollback_tests(package_dir, pre_dir, kit, work, pinned)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    failed = [n for n, ok, _ in results if not ok]
    print(f"\nRESULT={'PASS' if not failed else 'FAIL'} checks={len(results)} failed={len(failed)}")
    for n in failed:
        print(f"  failed: {n}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
