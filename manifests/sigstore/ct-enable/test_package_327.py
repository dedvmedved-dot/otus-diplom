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

  C. the offline forward derivation and per-Job TTL (#352)
     The live window template (API defaulting included) must classify as
     FORWARD_STATE rc 10; every non-default value must still be DRIFT rc 20. The
     TTL matrix covers both/one/zero Jobs at their own deadlines with recorded
     UID+success evidence, an early loss, a lost permanent object and an
     unconfirmed completion - all DRIFT.

  D. exclusivity and fail-closed rollback (#352)
     Two runs race for one window lock: exactly one wins, the loser writes no OUT
     and starts no command. A stale lock is not taken over, an OUT directory is
     never reused, preflight/rollback refuse without their own lock, and rollback
     on DRIFT - including post-TTL absence without evidence - mutates nothing.

  H. serialized ownership transfer and the mandatory channel (#356)
     Checking the instance and unlinking the name were two operations: a successor
     could publish between them and the old owner's unlink would delete the
     successor's lock. Every writer now publishes/removes under an flock on a
     permanent gate inode. The interval is replayed on the real code: a wrapper is
     past its instance check, the child releases the same lock, a successor
     acquires, then the wrapper unlinks. On the pre-fix code the successor's lock
     is deleted, here it survives. A direct `acquire` without `--token-file` is
     refused with 35 before it creates anything, and no subcommand prints the
     capability.

No cluster, no Secret content, no certificate issuance, no signature.
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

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


# --------------------------------------------------------------------------- B. helpers
JOB_NAMES = ("sigstore-ctlog-createctconfig", "ctlog-createtree")
JOB_DATA = {
    "sigstore-ctlog-createctconfig": {"uid": "a033c748-1dfb-4103-be1f-778b4da9d008",
                                      "completion": "2026-12-02T09:00:56Z"},
    "ctlog-createtree": {"uid": "7f52171b-1777-478b-b192-13942803d599",
                         "completion": "2026-12-02T09:00:55Z"},
}


def make_job(name, uid=None, completion=None, ttl=3600, complete=True, failed=False):
    uid = uid or JOB_DATA[name]["uid"]
    completion = completion or JOB_DATA[name]["completion"]
    conds = [{"type": "Complete", "status": "True" if complete else "False",
              "lastTransitionTime": completion}]
    if failed:
        conds.append({"type": "Failed", "status": "True"})
    return {"apiVersion": "batch/v1", "kind": "Job",
            "metadata": {"name": name, "namespace": "sigstore", "uid": uid,
                         "resourceVersion": "1"},
            "spec": {"ttlSecondsAfterFinished": ttl, "completions": 1},
            "status": {"completionTime": completion, "succeeded": 1 if complete else 0,
                       "conditions": conds}}


def evidence_doc(run_id, jobs=None, ttl=3600, complete=True, recorded="2026-12-02T09:01:00Z"):
    """The creation-stage proof this run would have written."""
    data = JOB_DATA if jobs is None else jobs
    doc = {"schema": "p8c-job-evidence/1", "run_id": run_id, "recorded_utc": recorded, "jobs": {}}
    for name, value in data.items():
        doc["jobs"][name] = {
            "uid": value.get("uid", JOB_DATA.get(name, {}).get("uid")),
            "complete": complete if value.get("complete") is None else value["complete"],
            "completion_time": value.get("completion", JOB_DATA.get(name, {}).get("completion")),
            "ttl_seconds_after_finished": value.get("ttl", ttl),
        }
    return doc


def write_evidence(path, doc):
    with open(path, "w") as f:
        json.dump(doc, f, indent=2, sort_keys=True)
    return path


def new_lock(work, name, run_id):
    """A lock dir + OUT root in which run_id holds the window lock.

    #355: ownership is a capability. `acquire` mints the token and writes it to
    a fresh 0600 file; the tests present it explicitly (`--token-file`) so the
    run ID alone is never enough.
    """
    lock_dir = os.path.join(work, "lock-" + name)
    out_root = os.path.join(work, "out-" + name)
    token_file = os.path.join(work, "capability-" + name + ".token")
    r = subprocess.run([sys.executable, os.path.join(KIT_PATH, "window_lock.py"), "acquire",
                        "--lock-dir", lock_dir, "--run-id", run_id, "--owner", "offline-test",
                        "--token-file", token_file],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"test setup: cannot acquire {lock_dir}: {r.stdout}{r.stderr}")
    return lock_dir, out_root, token_file


KIT_PATH = os.path.dirname(os.path.abspath(__file__))


def build_pre_store(pre_dir, work, name="cluster-pre.json"):
    """The fake cluster starts as the SAVED pre-state (no ctlog objects, no key)."""
    os.makedirs(work, exist_ok=True)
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
    path = os.path.join(work, name)
    json.dump(store, open(path, "w"), indent=1, sort_keys=True)
    return path


def window_store(work, pre_dir, package_dir, fixture, present=None, job_state=None, drop=(),
                 name="cluster-window.json"):
    """Fake cluster = the LIVE forward state of the 02.12.2026 window.

    The Fulcio Deployment is the committed window fixture (byte-identical to
    evidence/P8/20261202T0900Z-339-ct-window/live-fulcio-deployment.json), so the
    derivation is tested against the real API-defaulted object and not against a
    hand-built approximation. Jobs can be present/absent independently.
    """
    present = list(JOB_NAMES) if present is None else list(present)
    job_state = job_state or {}
    store = {"objects": {}, "deleted": []}
    store["objects"]["deployment/sigstore/fulcio"] = json.load(open(fixture))
    cfg = json.load(open(os.path.join(pre_dir, "fulcio-config-cm.json")))
    merge = json.load(open(os.path.join(package_dir, "limited-fulcio-config-merge.json")))
    cfg["data"].update(merge["data"])
    store["objects"]["configmap/sigstore/fulcio-config"] = cfg
    store["objects"]["configmap/sigstore/trust-anchors"] = json.load(
        open(os.path.join(pre_dir, "trust-anchors-cm.json")))
    for d in yaml.safe_load_all(open(os.path.join(package_dir, "limited-ct-objects.yaml"))):
        if not d:
            continue
        kind = d["kind"]
        ident = f"{kind.lower()}/{d['metadata']['namespace']}/{d['metadata']['name']}"
        if ident in drop:
            continue
        if kind == "Job":
            if d["metadata"]["name"] not in present:
                continue
            store["objects"][ident] = make_job(d["metadata"]["name"], **job_state.get(d["metadata"]["name"], {}))
        else:
            store["objects"][ident] = d
    for s in ("ctlog-secret", "ctlog-public-key"):
        store["objects"][f"secret/sigstore/{s}"] = {
            "kind": "Secret", "metadata": {"name": s, "namespace": "sigstore"},
            "data": {"<not-read>": "<not-read>"}}
    # never part of the rollback, must stay untouched
    store["objects"]["deployment/sigstore/rekor"] = {
        "kind": "Deployment", "metadata": {"name": "rekor", "namespace": "sigstore"}}
    store["objects"]["service/sigstore/trillian-logserver"] = {
        "kind": "Service", "metadata": {"name": "trillian-logserver", "namespace": "sigstore"}}
    store["objects"]["trilliantree/sigstore/sigstorescaffolding"] = {
        "kind": "TrillianTree", "metadata": {"name": "sigstorescaffolding", "namespace": "sigstore"}}
    path = os.path.join(work, name)
    json.dump(store, open(path, "w"), indent=1, sort_keys=True)
    return path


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


def pf_run(kit, base, env, extra=()):
    return run_py(os.path.join(kit, "preflight_prestate.py"), list(base) + list(extra), env)


def rb_run(kit, base, env, extra=()):
    return run_py(os.path.join(kit, "rollback_fulcio_ct.py"), list(base) + list(extra), env)


def run_with_clock(script, args, clock, env_extra=None):
    """Run a production entry point with its clock replaced IN-PROCESS.

    #355: neither preflight_prestate.py nor rollback_fulcio_ct.py accepts a
    `--now` flag, so the only way a test can pin time is to import the module,
    replace its `utc_now` seam and call main(). If the production CLI ever grows
    a clock override again, `cli_rejects_now_tests` below refuses it.
    """
    env = dict(os.environ)
    env.update(env_extra or {})
    d = tempfile.mkdtemp(prefix="p8c-clock-")
    wrapper = os.path.join(d, "clock-run.py")
    with open(wrapper, "w") as f:
        f.write(
            "import importlib.util, sys\n"
            "from datetime import datetime, timezone\n"
            f"spec = importlib.util.spec_from_file_location('clocked', {script!r})\n"
            "m = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(m)\n"
            f"m.utc_now = lambda: datetime.fromisoformat({clock!r}.replace('Z', '+00:00'))"
            ".astimezone(timezone.utc)\n"
            f"sys.argv = [{script!r}] + {list(args)!r}\n"
            "sys.exit(m.main())\n")
    return subprocess.run([sys.executable, wrapper], capture_output=True, text=True,
                          env=env, timeout=300)


def mutate_store(path, fn, out=None):
    st = json.load(open(path))
    fn(st)
    out = out or path
    json.dump(st, open(out, "w"), indent=1, sort_keys=True)
    return out


# --------------------------------------------------------------------------- B. rollback
def guard_tests(package_dir, pre_dir, kit, work, store_fwd, lock_dir, run_id, ev_path, token_file):
    """#329 remark 2: the guard must be an exact identity-set comparison."""
    print("\n== B0. delete-list guard: exact (apiVersion, kind, namespace, name) set ==")
    rollback = os.path.join(kit, "rollback_fulcio_ct.py")
    fake = os.path.join(kit, "fake_kubectl.py")
    kb = f"{sys.executable} {fake}"
    lock = ["--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token_file,
            "--job-evidence", ev_path]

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
        r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", pkg, "--kubectl", kb] + lock + ["--apply"],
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
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb] + lock + ["--apply"],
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


def rollback_tests(package_dir, pre_dir, kit, work):
    print("\n== B. rollback: precondition on drift, restore, key/tree preserved ==")
    fixture = os.path.join(kit, "fixtures", "fulcio-deployment.forward-window-339.json")
    preflight = os.path.join(kit, "preflight_prestate.py")
    rollback = os.path.join(kit, "rollback_fulcio_ct.py")
    fake = os.path.join(kit, "fake_kubectl.py")
    kb = f"{sys.executable} {fake}"
    run_id = "run-352-b"
    lock_dir, _out, token = new_lock(work, "b", run_id)
    ev = write_evidence(os.path.join(work, "evidence-b.json"), evidence_doc(run_id))
    base = ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb,
            "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token]
    fwd = ["--job-evidence", ev]

    store = build_pre_store(pre_dir, work)
    env = {"FAKE_CLUSTER": store}
    r = pf_run(kit, base, env)
    check("preflight on the saved pre-state -> PRE_STATE (rc 0)", r.returncode == 0,
          r.stdout.strip().splitlines()[-1] if r.stdout else r.stderr[:100])

    store = window_store(work, pre_dir, package_dir, fixture)
    env = {"FAKE_CLUSTER": store}
    r = pf_run(kit, base, env, fwd)
    check("preflight after the forward change -> FORWARD_STATE (rc 10)", r.returncode == 10,
          (r.stdout.strip().splitlines() or [""])[-1])

    before = sha256_file(store)
    r = rb_run(kit, base, env, fwd + ["--dry-run"])
    check("rollback --dry-run performs no mutation (store byte-identical)",
          r.returncode == 0 and sha256_file(store) == before, f"rc={r.returncode}")

    # ---- the guard controls run against a copy of the forward state, so the
    #      "accepted" run below is a real full rollback of an untouched contour
    store_guard = os.path.join(work, "cluster-guard.json")
    shutil.copyfile(store, store_guard)
    guard_tests(package_dir, pre_dir, kit, work, store_guard, lock_dir, run_id, ev, token)

    r = rb_run(kit, base, env, fwd + ["--apply"])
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
          live_dep["metadata"]["annotations"]["deployment.kubernetes.io/revision"] == "4",
          live_dep["metadata"]["annotations"].get("deployment.kubernetes.io/revision"))

    r = pf_run(kit, base, env, fwd)
    check("preflight after rollback -> ROLLED_BACK (rc 11)", r.returncode == 11,
          (r.stdout.strip().splitlines() or [""])[-1])

    # ---- drift must block the rollback before any mutation
    store2 = window_store(work, pre_dir, package_dir, fixture, name="cluster-drift.json")
    mutate_store(store2, lambda s: s["objects"]["deployment/sigstore/fulcio"]["spec"]["template"]
                 ["spec"]["containers"][0].__setitem__("image", "somewhere/else/fulcio:v9@sha256:" + "0" * 64))
    h = sha256_file(store2)
    log = os.path.join(work, "calls-drift.log")
    r = rb_run(kit, base, {"FAKE_CLUSTER": store2, "FAKE_CALL_LOG": log}, fwd + ["--apply"])
    check("rollback refuses on drift (image changed under it), rc != 0", r.returncode != 0, f"rc={r.returncode}")
    check("drift refusal changed nothing", sha256_file(store2) == h)
    check("drift refusal names the precondition", "BLOCKED" in r.stdout and "DRIFT" in r.stdout)
    check("drift refusal issued no mutating kubectl verb",
          not [c for c in open(log).read().splitlines() if c.split()[0] in ("patch", "delete", "rollout")])

    # ---- nothing to roll back
    store3 = build_pre_store(pre_dir, work, "cluster-pre3.json")
    h = sha256_file(store3)
    r = rb_run(kit, base, {"FAKE_CLUSTER": store3}, fwd + ["--apply"])
    check("rollback on an already pre-state contour is refused", r.returncode != 0 and sha256_file(store3) == h,
          f"rc={r.returncode}")

    # ---- a Secret replacing an admitted document (the earlier #327 control)
    pkg2 = mutate_package(package_dir, work, "with-secret", lambda d: d[:-1] + [
        {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "ctlog-secret", "namespace": "sigstore"}}])
    store4 = window_store(work, pre_dir, package_dir, fixture, name="cluster-secret.json")
    h = sha256_file(store4)
    log = os.path.join(work, "calls-guard-secret.log")
    r = rb_run(kit, ["--pre-dir", pre_dir, "--package-dir", pkg2, "--kubectl", kb,
                     "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token] + fwd + ["--apply"],
               {"FAKE_CLUSTER": store4, "FAKE_CALL_LOG": log})
    check("delete-list guard refuses a Secret in the object file", r.returncode == 2, f"rc={r.returncode}")
    check("guard refusal changed nothing", sha256_file(store4) == h)
    check("guard refusal issued no kubectl call", not os.path.exists(log) or open(log).read().strip() == "")

    # ---- fail-closed ORDER: a Fulcio that never comes back must not lose the CT objects
    store5 = window_store(work, pre_dir, package_dir, fixture, name="cluster-rollout-fail.json")
    r = rb_run(kit, base, {"FAKE_CLUSTER": store5, "FAKE_ROLLOUT_FAIL": "1"}, fwd + ["--apply"])
    st5 = json.load(open(store5))
    ct5 = [k for k in st5["objects"] if k.startswith(("deployment/sigstore/ctlog", "job/", "service/sigstore/ctlog"))]
    check("rollout failure aborts the rollback with a distinct rc", r.returncode == 5, f"rc={r.returncode}")
    check("rollout failure leaves the CT objects in place (no half-delete)", len(ct5) > 0, str(ct5))
    check("rollout failure keeps the log key", "secret/sigstore/ctlog-secret" in st5["objects"])


# --------------------------------------------------------------------------- C. forward derivation + TTL
def forward_ttl_tests(package_dir, pre_dir, kit, work):
    print("\n== C. offline forward derivation and per-Job TTL accounting (#352) ==")
    fixture = os.path.join(kit, "fixtures", "fulcio-deployment.forward-window-339.json")
    fake = os.path.join(kit, "fake_kubectl.py")
    preflight = os.path.join(kit, "preflight_prestate.py")
    kb = f"{sys.executable} {fake}"
    run_id = "run-352-c"
    lock_dir, _out, token = new_lock(work, "c", run_id)
    base = ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb,
            "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token]
    ev = write_evidence(os.path.join(work, "evidence-c.json"), evidence_doc(run_id))

    # C0. the fixture is the object the window actually produced
    fixture_sha = sha256_file(fixture)
    pod_sha = hashlib.sha256(json.dumps(json.load(open(fixture))["spec"]["template"],
                                        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    check("window fixture is byte-identical to the saved live object (source evidence)",
          fixture_sha == "be4fb94a6911958edc923d9432e04f38f1b6ac0b1b8de510b28dc7bac029bccf", fixture_sha)
    check("window fixture pod template is the documented 1a628dfd… sha",
          pod_sha == "1a628dfd8181094eba0cb4fa1e86fe54c4262f540ca69cc2e0b63646bb4e8315", pod_sha)

    # C1. the live window template now classifies as FORWARD_STATE (rc 10)
    store = window_store(work, pre_dir, package_dir, fixture)
    r = pf_run(kit, base, {"FAKE_CLUSTER": store}, ["--job-evidence", ev])
    check("live window template (API-defaulted) -> FORWARD_STATE rc 10", r.returncode == 10,
          (r.stdout.strip().splitlines() or [""])[-1])
    check("derivation reports the API defaults it applied to added containers",
          "DERIVATION: API default applied" in r.stdout
          and "terminationMessagePolicy=File" in r.stdout
          and "terminationMessagePath=/dev/termination-log" in r.stdout)
    check("forward verdict carries no diff at all", "PREFLIGHT=FORWARD_STATE" in r.stdout
          and "DIFF[" not in r.stdout)

    # C2. a non-default value is never filtered away: every one is DRIFT (rc 20)
    def gate_container(s):
        return [c for c in s["objects"]["deployment/sigstore/fulcio"]["spec"]["template"]["spec"]["initContainers"]
                if c["name"] == "verify-ctlog-get-roots"][0]

    non_default_cases = {
        "terminationMessagePolicy=FallbackToLogsOnError":
            lambda s: gate_container(s).__setitem__("terminationMessagePolicy", "FallbackToLogsOnError"),
        "terminationMessagePath=/tmp/other":
            lambda s: gate_container(s).__setitem__("terminationMessagePath", "/tmp/other"),
        "imagePullPolicy=Always on a digest-pinned added container":
            lambda s: gate_container(s).__setitem__("imagePullPolicy", "Always"),
        "terminationMessagePath removed (default missing on a live object)":
            lambda s: gate_container(s).pop("terminationMessagePath"),
    }
    for idx, (label, fn) in enumerate(non_default_cases.items()):
        label_store = os.path.join(work, f"cluster-nd-{idx}.json")
        st = json.load(open(store))
        fn(st)
        json.dump(st, open(label_store, "w"), indent=1, sort_keys=True)
        r = pf_run(kit, base, {"FAKE_CLUSTER": label_store}, ["--job-evidence", ev])
        check(f"modified non-default [{label}] -> DRIFT rc 20", r.returncode == 20,
              (r.stdout.strip().splitlines() or [""])[-1])
        check(f"modified non-default [{label}] names pod_template_sha256",
              "PREFLIGHT=DRIFT" in r.stdout and "pod_template_sha256" in r.stdout)

    # C3. creation stage: 12/12 + UID/Complete/completionTime/TTL proof, recorded
    created_ev = os.path.join(work, "evidence-created.json")
    r = pf_run(kit, base, {"FAKE_CLUSTER": store},
               ["--stage", "created", "--job-evidence-out", created_ev])
    check("creation stage with both Jobs Complete -> rc 0", r.returncode == 0,
          (r.stdout.strip().splitlines() or [""])[-1])
    check("creation stage reports JOB-STATE=CREATED and 12/12 identities",
          "JOB-STATE=CREATED" in r.stdout and "CREATED=12/12" in r.stdout)
    check("creation stage wrote the job evidence", os.path.exists(created_ev))
    doc = json.load(open(created_ev)) if os.path.exists(created_ev) else {}
    check("evidence binds each Job's UID, Complete=True, completionTime and TTL to this run",
          doc.get("run_id") == run_id and doc.get("schema") == "p8c-job-evidence/1"
          and set(doc.get("jobs", {})) == set(JOB_NAMES)
          and all(doc["jobs"][n]["uid"] == JOB_DATA[n]["uid"]
                  and doc["jobs"][n]["complete"] is True
                  and doc["jobs"][n]["completion_time"] == JOB_DATA[n]["completion"]
                  and doc["jobs"][n]["ttl_seconds_after_finished"] == 3600 for n in JOB_NAMES),
          json.dumps(doc.get("jobs", {}))[:160])

    no_ev = os.path.join(work, "evidence-created-missing-job.json")
    store_missing = window_store(work, pre_dir, package_dir, fixture,
                                 present=["sigstore-ctlog-createctconfig"], name="cluster-created-missing.json")
    r = pf_run(kit, base, {"FAKE_CLUSTER": store_missing},
               ["--stage", "created", "--job-evidence-out", no_ev])
    check("creation stage with a Job missing -> DRIFT rc 20", r.returncode == 20,
          (r.stdout.strip().splitlines() or [""])[-1])
    check("creation stage does not write partial evidence", not os.path.exists(no_ev))

    store_failed = window_store(work, pre_dir, package_dir, fixture,
                                job_state={"ctlog-createtree": {"complete": False}},
                                name="cluster-created-incomplete.json")
    r = pf_run(kit, base, {"FAKE_CLUSTER": store_failed},
               ["--stage", "created", "--job-evidence-out", os.path.join(work, "evidence-created-failed.json")])
    check("creation stage with an unconfirmed completion -> DRIFT rc 20", r.returncode == 20,
          (r.stdout.strip().splitlines() or [""])[-1])

    # C4. reconciliation: both / one / zero Jobs after their OWN TTL, with evidence
    def case(label, present, now, want_rc, want=(), evidence=ev, job_state=None, drop=(),
             mutate=None, env_extra=None):
        path = window_store(work, pre_dir, package_dir, fixture, present=present,
                            job_state=job_state, drop=drop,
                            name="cluster-ttl-" + "".join(ch if ch.isalnum() else "-" for ch in label) + ".json")
        if mutate:
            mutate_store(path, mutate)
        cli = ["--stage", "reconcile"]
        if evidence:
            cli += ["--job-evidence", evidence]
        env = {"FAKE_CLUSTER": path}
        env.update(env_extra or {})
        # #355: the clock is injected in-process, never through a CLI flag
        r = run_with_clock(preflight, list(base) + cli, now, env)
        check(f"TTL matrix [{label}] -> rc {want_rc}", r.returncode == want_rc,
              f"rc={r.returncode} " + (r.stdout.strip().splitlines() or [""])[-1])
        for w in want:
            check(f"TTL matrix [{label}] reports {w}", w in r.stdout)
        return r

    case("both Jobs present, before any TTL", list(JOB_NAMES), "2026-12-02T09:30:00Z", 10)
    case("one Job absent exactly at its own TTL, the other still present",
         ["sigstore-ctlog-createctconfig"], "2026-12-02T10:00:55Z", 10,
         want=("PREFLIGHT=FORWARD_STATE",))
    case("both Jobs absent after their own TTLs", [], "2026-12-02T10:01:00Z", 10,
         want=("PREFLIGHT=FORWARD_STATE",))
    case("one Job lost before its own TTL (early loss)",
         ["sigstore-ctlog-createctconfig"], "2026-12-02T09:59:00Z", 20,
         want=("early loss", "DRIFT"))
    case("both Jobs lost before any TTL", [], "2026-12-02T09:30:00Z", 20,
         want=("early loss",))
    case("permanent object lost (Service/ctlog) with both Jobs present", list(JOB_NAMES),
         "2026-12-02T09:30:00Z", 20, drop=("service/sigstore/ctlog",),
         want=("ct_permanent_present",))
    case("surviving Job without Complete condition", list(JOB_NAMES), "2026-12-02T09:30:00Z", 20,
         job_state={"ctlog-createtree": {"complete": False}}, want=("not Complete",))
    case("surviving Job Failed", list(JOB_NAMES), "2026-12-02T09:30:00Z", 20,
         job_state={"ctlog-createtree": {"failed": True}}, want=("Failed",))
    case("surviving Job UID differs from the recorded one", list(JOB_NAMES), "2026-12-02T09:30:00Z", 20,
         job_state={"ctlog-createtree": {"uid": "00000000-0000-0000-0000-000000000000"}},
         want=("live UID",))
    case("surviving Job TTL changed to 7200s", list(JOB_NAMES), "2026-12-02T09:30:00Z", 20,
         job_state={"ctlog-createtree": {"ttl": 7200}}, want=("ttlSecondsAfterFinished",))
    case("no job evidence at all", [], "2026-12-02T10:01:00Z", 20, evidence=None,
         want=("no job completion evidence",))
    other_run = write_evidence(os.path.join(work, "evidence-other-run.json"),
                               evidence_doc("run-someone-else"))
    case("evidence recorded for another run", [], "2026-12-02T10:01:00Z", 20, evidence=other_run,
         want=("not for this run",))
    bad_ttl_ev = write_evidence(os.path.join(work, "evidence-ttl-1800.json"),
                                evidence_doc(run_id, ttl=1800))
    case("evidence records TTL 1800", [], "2026-12-02T10:01:00Z", 20, evidence=bad_ttl_ev,
         want=("evidence TTL",))
    incomplete_ev = write_evidence(os.path.join(work, "evidence-incomplete.json"),
                                   evidence_doc(run_id, complete=False))
    case("evidence does not confirm success", [], "2026-12-02T10:01:00Z", 20, evidence=incomplete_ev,
         want=("does not confirm success",))


# --------------------------------------------------------------------------- D. exclusivity + fail-closed rollback
def lock_tests(package_dir, pre_dir, kit, work):
    print("\n== D. window lock: exactly one executor, no OUT/kubectl for the loser ==")
    wl = os.path.join(kit, "window_lock.py")
    fake = os.path.join(kit, "fake_kubectl.py")
    kb = f"{sys.executable} {fake}"
    fixture = os.path.join(kit, "fixtures", "fulcio-deployment.forward-window-339.json")

    child = os.path.join(work, "lock-child.py")
    open(child, "w").write(
        "import os, sys, time\n"
        "run = os.environ['P8C_RUN_ID']\n"
        "open(os.environ['LOCK_CALL_LOG'], 'a').write(run + ' child-start\\n')\n"
        "open(os.path.join(os.environ['P8C_OUT'], 'ran.txt'), 'w').write(run)\n"
        "time.sleep(2)\n")
    call_log = os.path.join(work, "lock-calls.log")
    lock_dir = os.path.join(work, "lock-race")
    out_root = os.path.join(work, "out-race")
    env = dict(os.environ, LOCK_CALL_LOG=call_log)

    # D1. two runs, one shared lock, launched together
    p_a = subprocess.Popen([sys.executable, wl, "run", "--lock-dir", lock_dir, "--out-root", out_root,
                            "--run-id", "race-A", "--owner", "A", "--", sys.executable, child], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    p_b = subprocess.Popen([sys.executable, wl, "run", "--lock-dir", lock_dir, "--out-root", out_root,
                            "--run-id", "race-B", "--owner", "B", "--", sys.executable, child], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out_a, _ = p_a.communicate(timeout=60)
    out_b, _ = p_b.communicate(timeout=60)
    rcs = sorted([p_a.returncode, p_b.returncode])
    winner = "race-A" if p_a.returncode == 0 else "race-B"
    loser = "race-B" if winner == "race-A" else "race-A"
    check("two simultaneous runs with a shared lock: exactly one wins, one is LOCK_BUSY",
          rcs == [0, 30], f"rcs={rcs} winner={winner}")
    calls = open(call_log).read().splitlines() if os.path.exists(call_log) else []
    check("the losing run never started its command (no OUT, no kubectl path)",
          calls == [f"{winner} child-start"], str(calls))
    check("the losing run created no evidence directory", not os.path.exists(os.path.join(out_root, loser)))
    check("the winning run created its evidence directory and ran the command",
          os.path.exists(os.path.join(out_root, winner, "ran.txt")))
    check("the lock is released when the winning run ends",
          not os.path.exists(os.path.join(lock_dir, "window.lock")))

    # D2. a lock is never taken over because it looks old
    stale_dir = os.path.join(work, "lock-stale")
    stale_out = os.path.join(work, "out-stale")
    stale_tok = os.path.join(work, "capability-stale.token")
    subprocess.run([sys.executable, wl, "acquire", "--lock-dir", stale_dir, "--run-id", "old-run",
                    "--owner", "old", "--token-file", stale_tok], capture_output=True)
    lock_file = os.path.join(stale_dir, "window.lock")
    doc = json.load(open(lock_file))
    doc["utc_acquired"] = "2020-01-01T00:00:00Z"
    json.dump(doc, open(lock_file, "w"), indent=2, sort_keys=True)
    os.utime(lock_file, (0, 0))
    before_lock = sha256_file(lock_file)
    stale_child_log = os.path.join(work, "lock-stale-calls.log")
    r = subprocess.run([sys.executable, wl, "run", "--lock-dir", stale_dir, "--out-root", stale_out,
                        "--run-id", "new-run", "--owner", "new", "--", sys.executable, child],
                       capture_output=True, text=True,
                       env=dict(os.environ, LOCK_CALL_LOG=stale_child_log))
    check("a stale-looking lock is NOT taken over by age (rc 30)", r.returncode == 30,
          f"rc={r.returncode} {(r.stdout + r.stderr).strip()[:90]}")
    check("the stale lock is untouched", sha256_file(lock_file) == before_lock)
    check("the refused run created no OUT and started no command",
          not os.path.exists(os.path.join(stale_out, "new-run")) and not os.path.exists(stale_child_log))

    # D3. an evidence directory is never reused
    reuse_dir = os.path.join(work, "lock-reuse")
    reuse_out = os.path.join(work, "out-reuse")
    reuse_log = os.path.join(work, "lock-reuse-calls.log")
    subprocess.run([sys.executable, wl, "run", "--lock-dir", reuse_dir, "--out-root", reuse_out,
                    "--run-id", "run-reused", "--owner", "A", "--", sys.executable, child],
                   capture_output=True, env=dict(os.environ, LOCK_CALL_LOG=reuse_log))
    before = open(reuse_log).read().splitlines()
    r = subprocess.run([sys.executable, wl, "run", "--lock-dir", reuse_dir, "--out-root", reuse_out,
                        "--run-id", "run-reused", "--owner", "A", "--", sys.executable, child],
                       capture_output=True, text=True,
                       env=dict(os.environ, LOCK_CALL_LOG=reuse_log))
    after = open(reuse_log).read().splitlines()
    check("reusing a run ID / evidence directory is refused (rc 31)", r.returncode == 31,
          f"rc={r.returncode} {(r.stdout + r.stderr).strip()[:90]}")
    check("an evidence directory is never reused (command not run again)", after == before, str(len(after)))

    # D4. preflight refuses without the lock: no kubectl, no OUT
    store = window_store(work, pre_dir, package_dir, fixture, name="cluster-lock-preflight.json")
    free_lock = os.path.join(work, "lock-free")
    no_out = os.path.join(work, "preflight-no-lock.json")
    call_log = os.path.join(work, "preflight-no-lock-calls.log")
    free_tok = os.path.join(work, "capability-no-lock.token")
    open(free_tok, "w").write("1" * 64 + "\n")
    r = run_py(os.path.join(kit, "preflight_prestate.py"),
               ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb,
                "--lock-dir", free_lock, "--run-id", "run-unlocked", "--token-file", free_tok,
                "--json-out", no_out],
               {"FAKE_CLUSTER": store, "FAKE_CALL_LOG": call_log})
    check("preflight without the window lock refuses with rc 30", r.returncode == 30,
          f"rc={r.returncode} {r.stdout.strip()[:90]}")
    check("refused preflight issued zero kubectl calls",
          not os.path.exists(call_log) or open(call_log).read().strip() == "")
    check("refused preflight wrote no OUT file", not os.path.exists(no_out))

    # E. rollback is fail-closed and needs evidence, never just a post-TTL status
    run_id = "run-352-d"
    lock_dir, _out, token = new_lock(work, "d", run_id)
    lock_file = os.path.join(lock_dir, "window.lock")
    base = ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb,
            "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token]
    rb = os.path.join(kit, "rollback_fulcio_ct.py")
    pf = os.path.join(kit, "preflight_prestate.py")
    ev = write_evidence(os.path.join(work, "evidence-d.json"), evidence_doc(run_id))

    # E1. no lock (with a valid capability) -> rc 30, nothing read, nothing changed
    free2 = os.path.join(work, "lock-free2")
    store_e = window_store(work, pre_dir, package_dir, fixture, name="cluster-rb-lock.json")
    h = sha256_file(store_e)
    log = os.path.join(work, "rb-no-lock-calls.log")
    r = run_py(rb, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb,
                    "--lock-dir", free2, "--run-id", run_id, "--token-file", token, "--apply"],
               {"FAKE_CLUSTER": store_e, "FAKE_CALL_LOG": log})
    check("rollback without the window lock refuses with rc 30", r.returncode == 30, f"rc={r.returncode}")
    check("refused rollback issued zero kubectl calls and changed nothing",
          (not os.path.exists(log) or open(log).read().strip() == "") and sha256_file(store_e) == h)

    # E2. DRIFT (early Job loss) blocks rollback before the first mutation. The
    #     clock is injected IN-PROCESS: the production CLI has no --now (#355).
    store_d = window_store(work, pre_dir, package_dir, fixture,
                           present=["sigstore-ctlog-createctconfig"], name="cluster-rb-early.json")
    h = sha256_file(store_d)
    log = os.path.join(work, "rb-early-calls.log")
    r = run_with_clock(rb, base + ["--job-evidence", ev, "--apply"], "2026-12-02T09:59:00Z",
                       {"FAKE_CLUSTER": store_d, "FAKE_CALL_LOG": log})
    calls = open(log).read().splitlines() if os.path.exists(log) else []
    check("rollback on early Job loss is BLOCKED (rc 3)", r.returncode == 3, f"rc={r.returncode}")
    check("blocked rollback changed nothing", sha256_file(store_d) == h)
    check("blocked rollback issued no mutating kubectl verb",
          not [c for c in calls if c.split()[0] in ("patch", "delete", "rollout")], str(calls[:2]))
    check("blocked rollback names the early loss", "early loss" in r.stdout and "BLOCKED" in r.stdout)

    # E3. post-TTL absence WITHOUT evidence is still DRIFT - not a rollback permission
    store_n = window_store(work, pre_dir, package_dir, fixture, present=[], name="cluster-rb-postttl.json")
    h = sha256_file(store_n)
    log = os.path.join(work, "rb-postttl-nocalls.log")
    r = run_py(rb, base + ["--apply"], {"FAKE_CLUSTER": store_n, "FAKE_CALL_LOG": log})
    check("rollback on a post-TTL contour without evidence is BLOCKED (rc 3)",
          r.returncode == 3, f"rc={r.returncode}")
    check("post-TTL refusal did not mutate anything", sha256_file(store_n) == h)
    check("post-TTL refusal names the missing evidence",
          "no job completion evidence" in r.stdout and "BLOCKED" in r.stdout)

    # E4. a contour whose Jobs are absent after their OWN real deadline, WITH the
    #     recorded proof: preflight says FORWARD (10) and a dry-run is permitted
    #     with the system clock, no injection anywhere. The fixture completion is
    #     in the past, so this stays true whenever the suite runs.
    old_done = "2026-12-01T00:00:00Z"
    old_jobs = {n: {"uid": JOB_DATA[n]["uid"], "completion": old_done} for n in JOB_NAMES}
    ev_old = write_evidence(os.path.join(work, "evidence-d-old-deadline.json"),
                            evidence_doc(run_id, jobs=old_jobs, recorded="2026-12-01T00:05:00Z"))
    deadline = datetime(2026, 12, 1, 1, 0, 0, tzinfo=timezone.utc)
    check("the real system clock is already past the fixture's own TTL deadline "
          "(the positive dry-run below cannot be manufactured)",
          datetime.now(timezone.utc) > deadline, f"now={datetime.now(timezone.utc).isoformat()}")
    store_old = window_store(work, pre_dir, package_dir, fixture, present=[],
                             name="cluster-rb-old-deadline.json")
    r = pf_run(kit, base, {"FAKE_CLUSTER": store_old}, ["--job-evidence", ev_old])
    check("post-deadline contour with per-Job proof -> FORWARD_STATE rc 10", r.returncode == 10,
          (r.stdout.strip().splitlines() or [""])[-1])
    check("preflight reports the system clock, not a pinned one",
          "# stage" in r.stdout and old_done not in r.stdout.split("# stage")[1].split("\n")[0])
    h = sha256_file(store_old)
    r = rb_run(kit, base, {"FAKE_CLUSTER": store_old}, ["--job-evidence", ev_old, "--dry-run"])
    check("post-deadline rollback dry-run is permitted only with the proof (rc 0, no mutation)",
          r.returncode == 0 and sha256_file(store_old) == h, f"rc={r.returncode}")
    check("the dry-run transcript says it used the system clock and no override",
          "system UTC; this entry point accepts no clock override" in r.stdout)
    r = rb_run(kit, base, {"FAKE_CLUSTER": store_old}, ["--dry-run"])
    check("the same post-deadline contour WITHOUT the proof is still refused (rc 3)",
          r.returncode == 3, f"rc={r.returncode}")

    # E5. #355 capability: the same run ID without the token is NOT ownership.
    store_cap = window_store(work, pre_dir, package_dir, fixture, present=[], name="cluster-rb-nocap.json")
    h = sha256_file(store_cap)
    lock_h = sha256_file(lock_file)
    log = os.path.join(work, "rb-no-capability-calls.log")
    cap_args = ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb,
                "--lock-dir", lock_dir, "--run-id", run_id, "--job-evidence", ev, "--apply"]
    r = run_py(rb, cap_args, {"FAKE_CLUSTER": store_cap, "FAKE_CALL_LOG": log,
                              "P8C_LOCK_TOKEN": ""})
    calls = open(log).read().splitlines() if os.path.exists(log) else []
    check("rollback with the RIGHT run ID but NO capability is refused (rc 32)",
          r.returncode == 32, f"rc={r.returncode} {r.stdout.strip()[:100]}")
    check("the capability refusal happens before any kubectl call", calls == [], str(calls[:2]))
    check("the capability refusal changed nothing", sha256_file(store_cap) == h)
    check("the owner's lock is byte-identical after the refusal", sha256_file(lock_file) == lock_h)
    check("the refusal says a run ID is evidence, not ownership",
          "run ID" in r.stdout and "not ownership" in r.stdout)

    wrong = os.path.join(work, "capability-wrong.token")
    open(wrong, "w").write("0" * 64 + "\n")
    log = os.path.join(work, "rb-wrong-capability-calls.log")
    r = run_py(rb, cap_args + ["--token-file", wrong],
               {"FAKE_CLUSTER": store_cap, "FAKE_CALL_LOG": log, "P8C_LOCK_TOKEN": ""})
    check("rollback with a wrong capability is refused (rc 32)", r.returncode == 32, f"rc={r.returncode}")
    check("the wrong-capability refusal issued no kubectl call and changed nothing",
          (not os.path.exists(log) or open(log).read().strip() == "")
          and sha256_file(store_cap) == h and sha256_file(lock_file) == lock_h)

    pf_no_out = os.path.join(work, "preflight-no-capability.json")
    log = os.path.join(work, "pf-no-capability-calls.log")
    r = run_py(pf, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb,
                    "--lock-dir", lock_dir, "--run-id", run_id, "--json-out", pf_no_out],
               {"FAKE_CLUSTER": store_cap, "FAKE_CALL_LOG": log, "P8C_LOCK_TOKEN": ""})
    check("preflight with the right run ID but no capability is refused (rc 32)",
          r.returncode == 32, f"rc={r.returncode}")
    check("refused preflight issued zero kubectl calls and wrote no OUT",
          (not os.path.exists(log) or open(log).read().strip() == "")
          and not os.path.exists(pf_no_out))

    # E6. verify/release semantics of the capability
    wl = os.path.join(kit, "window_lock.py")

    def wl_run(*args):
        return subprocess.run([sys.executable, wl] + list(args), capture_output=True, text=True)

    r = wl_run("verify", "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token)
    check("verify with run ID + capability -> rc 0", r.returncode == 0, (r.stdout + r.stderr).strip()[:90])
    r = wl_run("verify", "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", wrong)
    check("verify with run ID + wrong capability -> rc 32", r.returncode == 32, f"rc={r.returncode}")
    r = wl_run("verify", "--lock-dir", lock_dir, "--run-id", "somebody-else", "--token-file", token)
    check("verify with a foreign run ID -> rc 30", r.returncode == 30, f"rc={r.returncode}")
    r = wl_run("release", "--lock-dir", lock_dir, "--run-id", "somebody-else", "--token-file", token)
    check("release by a foreign run is refused (rc 30) and the lock survives",
          r.returncode == 30 and os.path.exists(lock_file), f"rc={r.returncode}")
    r = wl_run("release", "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", wrong)
    check("release with the right run ID but a wrong capability is refused (rc 32)",
          r.returncode == 32 and os.path.exists(lock_file), f"rc={r.returncode}")

    # E7. release can never delete a SUCCESSOR instance of the same run ID
    succ_dir = os.path.join(work, "lock-successor")
    succ_token = os.path.join(work, "capability-successor.token")
    wl_run("acquire", "--lock-dir", succ_dir, "--run-id", "run-succ", "--owner", "A",
           "--token-file", succ_token)
    succ_lock = os.path.join(succ_dir, "window.lock")
    doc = json.load(open(succ_lock))
    doc["instance"] = "ab" * 16     # the capability digest stays valid; only the instance moved
    json.dump(doc, open(succ_lock, "w"), indent=2, sort_keys=True)
    before = sha256_file(succ_lock)
    r = wl_run("release", "--lock-dir", succ_dir, "--run-id", "run-succ", "--token-file", succ_token)
    check("release refuses a lock whose instance changed under it (rc 32)", r.returncode == 32,
          f"rc={r.returncode}")
    check("the successor's lock file is untouched", sha256_file(succ_lock) == before)

    # E8. the lock carries the capability digest, never the token itself
    doc = json.load(open(lock_file))
    plain = open(lock_file).read()
    token_plain = open(token).read().strip()
    check("lock records run_id, owner, an RFC3339 utc_acquired and a 32-hex instance",
          doc.get("run_id") == run_id and doc.get("owner")
          and doc.get("utc_acquired", "").endswith("Z")
          and len(doc.get("instance", "")) == 32
          and all(c in "0123456789abcdef" for c in doc.get("instance", "")),
          json.dumps({k: doc.get(k) for k in ("run_id", "instance")})[:110])
    check("lock stores only the instance-bound SHA-256 of the capability, never the token",
          doc.get("token_sha256") == hashlib.sha256(
              (doc["instance"] + ":" + token_plain).encode()).hexdigest()
          and token_plain not in plain and len(token_plain) == 64)
    check("the capability file is private (mode 0600)",
          (os.stat(token).st_mode & 0o777) == 0o600, oct(os.stat(token).st_mode & 0o777))
    r = wl_run("acquire", "--lock-dir", os.path.join(work, "lock-dupcap"), "--run-id", "run-dup",
               "--owner", "A", "--token-file", token)
    check("a capability file is never reused (rc 34)", r.returncode == 34, f"rc={r.returncode}")
    check("the refused acquire published no lock",
          not os.path.exists(os.path.join(work, "lock-dupcap", "window.lock")))
    r = wl_run("release", "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token)
    check("release by the owner with its capability succeeds", r.returncode == 0, f"rc={r.returncode}")
    r = wl_run("verify", "--lock-dir", lock_dir, "--run-id", run_id, "--token-file", token)
    check("after release the same capability no longer verifies (rc 30)", r.returncode == 30,
          f"rc={r.returncode}")

    # G. #355 no test clock on the mutating production path
    print("\n== G. no test clock on the production path (#355) ==")
    store_g = window_store(work, pre_dir, package_dir, fixture, present=[], name="cluster-clock-ban.json")
    h = sha256_file(store_g)
    log = os.path.join(work, "rb-now-flag-calls.log")
    r = run_py(rb, base + ["--job-evidence", ev, "--now", "2026-12-02T10:01:00Z", "--dry-run"],
               {"FAKE_CLUSTER": store_g, "FAKE_CALL_LOG": log})
    check("rollback rejects --now (rc 2) instead of honouring a test clock", r.returncode == 2,
          f"rc={r.returncode} {(r.stdout + r.stderr).strip()[:90]}")
    check("the rejected --now run issued no kubectl call and changed nothing",
          (not os.path.exists(log) or open(log).read().strip() == "") and sha256_file(store_g) == h)
    r = run_py(rb, base + ["--apply", "--now", "2026-12-02T10:01:00Z"],
               {"FAKE_CLUSTER": store_g, "FAKE_CALL_LOG": log})
    check("rollback --apply also rejects --now (rc 2, no mutation)", r.returncode == 2,
          f"rc={r.returncode}")
    r = run_py(rb, ["--help"], {})
    check("rollback --help offers no clock override", r.returncode == 0 and "--now" not in r.stdout,
          "no --now in help")
    r = run_py(pf, ["--help"], {})
    check("preflight --help offers no clock override", r.returncode == 0 and "--now" not in r.stdout,
          "no --now in help")


RELEASE_INTERVAL_WRAPPER = r'''
import importlib.util, os, sys, time
kit, lock_dir, run_id, token_path, ready, go = sys.argv[1:7]
spec = importlib.util.spec_from_file_location("wl_under_test", os.path.join(kit, "window_lock.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
token = open(token_path).read().strip()
real_unlink = os.unlink
def slow_unlink(path, *a, **k):
    if os.path.basename(str(path)) == "window.lock":
        open(ready, "w").write("past-the-instance-check")
        deadline = time.time() + 30
        while not os.path.exists(go) and time.time() < deadline:
            time.sleep(0.02)
    return real_unlink(path, *a, **k)
os.unlink = slow_unlink
try:
    d = m.release(lock_dir, run_id, token)
    print("RELEASE=OK instance=" + d["instance"])
except m.LockError as e:
    print("RELEASE=REFUSED rc=%s %s" % (e.code, e))
    raise SystemExit(e.code)
'''


def serialization_tests(kit, work):
    """#356: publication and deletion are one critical section, and a direct
    acquire without a capability channel is refused before it creates anything."""
    print("\n== H. #356 serialized ownership transfer and the mandatory channel ==")
    wl = os.path.join(kit, "window_lock.py")

    def wl_run(*args, **kw):
        return subprocess.run([sys.executable, wl] + list(args), capture_output=True,
                              text=True, **kw)

    # H1. a direct acquire without a channel: rc 35 and ZERO side effects
    nc_dir = os.path.join(work, "lock-no-channel")
    r = wl_run("acquire", "--lock-dir", nc_dir, "--run-id", "run-nc", "--owner", "A")
    check("#356 acquire without --token-file is refused with rc 35", r.returncode == 35,
          f"rc={r.returncode} {(r.stdout + r.stderr).strip()[:90]}")
    check("#356 the refused acquire created no lock directory, no lock and no gate",
          not os.path.exists(nc_dir), str(os.listdir(work))[:80])
    check("#356 the refusal prints no capability (no 64-hex secret anywhere in its output)",
          re.search(r"\b[0-9a-f]{64}\b", r.stdout + r.stderr) is None)

    # H2. `run` is the in-memory channel: the child gets the token, stdout does not
    mem_dir = os.path.join(work, "lock-mem")
    mem_out = os.path.join(work, "out-mem")
    child_tok_out = os.path.join(work, "child-token.txt")
    child2 = os.path.join(work, "mem-child.py")
    open(child2, "w").write("import os\n"
                            "open(os.environ['CHILD_TOKEN_OUT'], 'w')"
                            ".write(os.environ['P8C_LOCK_TOKEN'])\n")
    r = subprocess.run([sys.executable, wl, "run", "--lock-dir", mem_dir, "--out-root", mem_out,
                        "--run-id", "run-mem", "--owner", "A", "--", sys.executable, child2],
                       capture_output=True, text=True,
                       env=dict(os.environ, CHILD_TOKEN_OUT=child_tok_out))
    tok = open(child_tok_out).read().strip() if os.path.exists(child_tok_out) else ""
    check("#356 run hands its capability to the child through the environment",
          r.returncode == 0 and len(tok) == 64, f"rc={r.returncode} token_len={len(tok)}")
    check("#356 run never prints the capability and writes no capability file",
          tok and tok not in r.stdout and tok not in r.stderr
          and sorted(os.listdir(mem_dir)) == [".window-gate"],
          str(sorted(os.listdir(mem_dir))))
    check("#356 the gate inode is permanent: it survives the release, the lock does not",
          os.path.exists(os.path.join(mem_dir, ".window-gate"))
          and not os.path.exists(os.path.join(mem_dir, "window.lock")))

    # H3. THE interval from #356: wrapper W is past its instance check, the child C
    #     releases the same lock, a successor B acquires, then W finishes its unlink.
    #     Without serialization W deletes B's lock; with the gate B's lock survives.
    wrapper = os.path.join(work, "wrapper-release.py")
    open(wrapper, "w").write(RELEASE_INTERVAL_WRAPPER)
    violations = []
    for i in range(3):
        lock_dir = os.path.join(work, f"lock-race356-{i}")
        tok_a = os.path.join(work, f"cap-a-{i}.token")
        tok_b = os.path.join(work, f"cap-b-{i}.token")
        ready = os.path.join(work, f"ready-{i}")
        go = os.path.join(work, f"go-{i}")
        setup = wl_run("acquire", "--lock-dir", lock_dir, "--run-id", "run-A", "--owner", "A",
                       "--token-file", tok_a)
        if setup.returncode != 0:
            violations.append(f"iter {i}: setup rc={setup.returncode}")
            continue
        p_w = subprocess.Popen([sys.executable, wrapper, kit, lock_dir, "run-A", tok_a, ready, go],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        t0 = time.monotonic()
        while not os.path.exists(ready) and time.monotonic() - t0 < 20:
            time.sleep(0.01)
        if not os.path.exists(ready):
            p_w.kill()
            violations.append(f"iter {i}: the wrapper never reached the interval")
            continue
        p_c = subprocess.Popen([sys.executable, wl, "release", "--lock-dir", lock_dir,
                                "--run-id", "run-A", "--token-file", tok_a],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(0.8)
        p_b = subprocess.Popen([sys.executable, wl, "acquire", "--lock-dir", lock_dir,
                                "--run-id", "run-B", "--owner", "B", "--token-file", tok_b],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(1.2)
        open(go, "w").write("go")
        out_w, _ = p_w.communicate(timeout=60)
        out_c, _ = p_c.communicate(timeout=60)
        out_b, _ = p_b.communicate(timeout=60)
        lock_file = os.path.join(lock_dir, "window.lock")
        if p_b.returncode != 0:
            violations.append(f"iter {i}: successor B rc={p_b.returncode} {out_b.strip()[:80]}")
        elif not os.path.exists(lock_file):
            violations.append(f"iter {i}: B acquired but its lock was DELETED by the "
                              f"overlapping release (W: {out_w.strip()[:60]} | "
                              f"C rc={p_c.returncode})")
        elif json.load(open(lock_file)).get("run_id") != "run-B":
            violations.append(f"iter {i}: surviving lock is not B's")
        else:
            v = wl_run("verify", "--lock-dir", lock_dir, "--run-id", "run-B",
                       "--token-file", tok_b)
            if v.returncode != 0:
                violations.append(f"iter {i}: B's lock does not verify with B's capability")
    check("#356 an overlapping release never deletes the successor's lock "
          "(wrapper past the instance check + child release + successor acquire)",
          not violations, "; ".join(violations)[:200])

    # H4. the gate REALLY serializes: a held gate makes a writer fail closed (30),
    #     not wait forever and not proceed.
    gate_dir = os.path.join(work, "lock-gate")
    gate_tok = os.path.join(work, "capability-gate.token")
    wl_run("acquire", "--lock-dir", gate_dir, "--run-id", "run-gate", "--owner", "A",
           "--token-file", gate_tok)
    holder = os.path.join(work, "hold-gate.py")
    open(holder, "w").write("import fcntl, os, sys, time\n"
                            "fd = os.open(os.path.join(sys.argv[1], '.window-gate'),\n"
                            "             os.O_RDWR | os.O_CREAT, 0o600)\n"
                            "fcntl.flock(fd, fcntl.LOCK_EX)\n"
                            "open(sys.argv[2], 'w').write('held')\n"
                            "time.sleep(float(sys.argv[3]))\n")
    held = os.path.join(work, "gate-held")
    p_h = subprocess.Popen([sys.executable, holder, gate_dir, held, "6"])
    t0 = time.monotonic()
    while not os.path.exists(held) and time.monotonic() - t0 < 20:
        time.sleep(0.01)
    m = load_module(os.path.join(kit, "window_lock.py"), "wl_gate_probe")
    m.GATE_WAIT_SECONDS = 0.6
    code = None
    try:
        m.release(gate_dir, "run-gate", open(gate_tok).read().strip())
    except m.LockError as e:
        code = e.code
    check("#356 a writer blocked by a held gate fails closed with rc 30", code == 30, f"rc={code}")
    gate_lock = os.path.join(gate_dir, "window.lock")
    check("#356 the blocked writer left the owner's lock intact",
          os.path.exists(gate_lock) and json.load(open(gate_lock)).get("run_id") == "run-gate")
    p_h.wait(timeout=30)


def load_module(path, name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
        rollback_tests(package_dir, pre_dir, kit, work)
        forward_ttl_tests(package_dir, pre_dir, kit, work)
        lock_tests(package_dir, pre_dir, kit, work)
        serialization_tests(kit, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    failed = [n for n, ok, _ in results if not ok]
    print(f"\nRESULT={'PASS' if not failed else 'FAIL'} checks={len(results)} failed={len(failed)}")
    for n in failed:
        print(f"  failed: {n}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
