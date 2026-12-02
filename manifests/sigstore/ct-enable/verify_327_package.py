#!/usr/bin/env python3
"""P8C #327/#330 - one command that reproduces the whole admission package from a
clean clone, and fails if any part of it is not reproducible.

Runs, and aggregates:
  1. build_limited_package.py   - the render and the derivation of the limited
                                  artifacts, compared byte for byte with the
                                  committed ones (source gate == applied gate),
                                  the gate's command set against the applet
                                  inventory of the pinned image, and the rollback
                                  guard's identity set against the render;
  2. verify_ct_enable.sh        - the #320 verifier, so the fix does not regress
                                  the previously accepted offline result;
  3. test_package_327.py        - the gate matrix (one negative control per
                                  contract boundary) inside the PINNED image
                                  rootfs as well as on the host, and the offline
                                  rollback including the identity-set refusals;
  4. verify_evidence_index.py   - the #324 index is complete, the #330 index is
                                  complete;
  5. static guards              - the read-only scripts contain no mutating verb,
                                  the rollback never reads a Secret, never deletes
                                  the log key or a Trillian object and never takes
                                  a delete coordinate from the object file;
  6. applet inventory           - re-derived from the pinned image rootfs and
                                  compared with the committed list.

Usage (from a clean clone):
  python3 manifests/sigstore/ct-enable/verify_327_package.py \
      --evidence evidence/P8/<ts>-330-r1-ct-gate-rollback \
      --pinned-rootfs /path/to/extracted/curlimages-curl-rootfs \
      --chart /path/to/scaffold-0.6.125

--pinned-rootfs is the unpacked rootfs of the gate image (see
pinned-image-applets.txt for the exact digests and the extraction steps). The
in-image gate run is mandatory: pass --allow-no-pinned-image only on a host that
cannot unpack the image, and expect the result to say so.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

KIT = "manifests/sigstore/ct-enable"
RESULT = re.compile(r"^RESULT=(PASS|FAIL) checks=(\d+) failed=(\d+)", re.M)


def run(label, cmd, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=1800)
    out = r.stdout + r.stderr
    m = RESULT.search(out)
    checks = int(m.group(2)) if m else 0
    ok = r.returncode == 0 and (m is None or m.group(1) == "PASS")
    print(f"\n===== {label}: rc={r.returncode} checks={checks} -> {'PASS' if ok else 'FAIL'}")
    tail = out.strip().splitlines()
    for line in tail[-6:]:
        print(f"  {line}")
    return ok, checks, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", required=True, help="the #327 evidence dir (committed artifacts)")
    ap.add_argument("--chart", help="extracted scaffold-0.6.125 chart dir")
    ap.add_argument("--pinned-rootfs", help="extracted rootfs of the pinned gate image (chroot target)")
    ap.add_argument("--allow-no-pinned-image", action="store_true",
                    help="skip the in-image run; the result then explicitly reports that it was skipped")
    a = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", "..", ".."))
    sys.path.insert(0, here)
    import preflight_prestate as PF          # the rollback guard's reference set
    import build_limited_package as BUILD    # the applet-inventory reader
    ev = os.path.abspath(a.evidence)
    py = sys.executable
    chart = a.chart or ""
    total = 0
    failed_steps = []

    if not a.pinned_rootfs and not a.allow_no_pinned_image:
        print("===== pinned image rootfs: NOT GIVEN")
        print("the gate matrix must run inside the pinned image; pass --pinned-rootfs <dir> "
              "or --allow-no-pinned-image")
        return 2
    pinned = os.path.abspath(a.pinned_rootfs) if a.pinned_rootfs else ""
    if pinned and not os.path.isdir(pinned):
        print(f"===== pinned image rootfs: {pinned} does not exist")
        return 2

    tmp = tempfile.mkdtemp(prefix="p8c327-verify-")
    steps = []

    steps.append(("render + derivation (#327)", [py, os.path.join(here, "build_limited_package.py"),
                                                 "--baseline", os.path.join(here, "values-baseline.yaml"),
                                                 "--patch-dir", here, "--chart", chart or "/nonexistent",
                                                 "--out-dir", tmp, "--check-dir", ev]))

    steps.append(("legacy verifier (#320)", ["bash", os.path.join(here, "verify_ct_enable.sh"), chart]))

    steps.append(("gate + rollback tests (#327/#330)",
                  [py, os.path.join(here, "test_package_327.py"),
                   "--kit", here, "--package-dir", ev, "--pre-dir", ev]
                  + (["--pinned-rootfs", pinned] if pinned else [])))

    ok, checks, out = run(steps[0][0], steps[0][1], cwd=root)
    total += checks
    if not ok:
        failed_steps.append(steps[0][0])
        if not chart:
            print("  (no --chart given: the chart must be provided, the pinned 0.6.125 extract)")

    ok, checks, out = run(steps[1][0], steps[1][1], cwd=root)
    total += checks
    if not ok:
        failed_steps.append(steps[1][0])

    ok, checks, out = run(steps[2][0], steps[2][1], cwd=root)
    total += checks
    if not ok:
        failed_steps.append(steps[2][0])

    # ---- 4. evidence indexes
    for idx in ("evidence/P8/20261201T094338Z-324-ct-san-proof/INDEX.md", os.path.join(ev, "INDEX.md")):
        p = os.path.join(root, idx) if not os.path.isabs(idx) else idx
        label = f"index completeness: {os.path.relpath(p, root)}"
        if not os.path.exists(p):
            print(f"\n===== {label}: MISSING")
            failed_steps.append(label)
            continue
        ok, checks, out = run(label, [py, os.path.join(here, "verify_evidence_index.py"), p,
                                      "--allow-unlisted-defaults"], cwd=root)
        total += checks
        if not ok:
            failed_steps.append(label)

    # ---- 5. static guards on the read-only / rollback code
    print("\n===== static guards")
    guards = []
    pre_src = open(os.path.join(here, "preflight_prestate.py")).read()
    rb = open(os.path.join(here, "rollback_fulcio_ct.py")).read()
    gate = open(os.path.join(here, "ctlog-get-roots-gate.sh")).read()
    gate_code = "\n".join(l for l in gate.split("\n") if l.strip() and not l.strip().startswith("#"))

    # AST: every kubectl verb preflight issues must be "get"
    import ast
    verbs = set()
    for node in ast.walk(ast.parse(pre_src)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in ("run", "get_json") and node.args \
                and isinstance(node.args[0], ast.Constant):
            verbs.add(str(node.args[0].value))
    mutating_verbs = {"apply", "patch", "delete", "replace", "edit", "create", "rollout"}
    guards.append(("preflight issues get-only kubectl calls (no mutating verb in any call)",
                   "get" in verbs and not (verbs & mutating_verbs),
                   f"verbs observed as first argv: {sorted(verbs & mutating_verbs) or 'none mutating'}"))
    guards.append(("preflight touches Secret objects by name only, never with -o json",
                   'kb.exists("secret"' in pre_src
                   and not re.search(r'"secret"[^\n]*"-o"[^\n]*"json"', pre_src)
                   and '"-o", "name"' in pre_src))

    mutating = [i for i in (rb.find('kcmd + ["patch"'), rb.find('kcmd + ["delete"')) if i >= 0]
    guard_call = rb.find("guard_delete_list(ct_path)")
    guards.append(("rollback guards the delete list before the first mutation",
                   guard_call >= 0 and mutating and guard_call < min(mutating)))
    # #329 remark 2: identity set, not kind+name+count
    guards.append(("the guard compares an exact (apiVersion, kind, namespace, name) set",
                   "CT_ADMITTED" in pre_src and "frozenset" in pre_src
                   and "admitted - ident" in pre_src and "ident - admitted" in pre_src))
    guards.append(("the guard refuses a duplicate document, a foreign namespace and a missing namespace",
                   "duplicate identity" in pre_src and "refusing to guess a default" in pre_src
                   and "is admitted only as" in pre_src and "unique identity count" in pre_src))
    guards.append(("the guard no longer trusts a document count or a kind/name pair",
                   "object count" not in rb and "if len(objs) != 12" not in rb))
    guards.append(("rollback never deletes through the object file (no `delete -f`)",
                   '"delete", "-f"' not in rb and '"-f", ct_path' not in rb))
    guards.append(("rollback deletes explicit kind/name/namespace from the validated set",
                   'kcmd + ["delete", f"{kind}/{name}", "-n", ns' in rb))
    guards.append(("the admitted set counts exactly 12 unique tuples",
                   len(PF.CT_ADMITTED) == 12 and len({t[1] + "/" + t[3] for t in PF.CT_ADMITTED}) == 12,
                   f"{len(PF.CT_ADMITTED)} tuples"))
    guards.append(("rollback refuses to run unless the state is exactly FORWARD_STATE",
                   'state != "FORWARD_STATE"' in rb))
    guards.append(("gate is fail-closed: explicit 200 check and non-zero exit on every other outcome",
                   '= "200"' in gate_code and "exit 1" in gate_code and "exit 0" in gate_code))
    guards.append(("gate has no allow-list bypass in executable code (no --fail / || true / set +e)",
                   "--fail" not in gate_code and "|| true" not in gate_code and "set +e" not in gate_code))
    # #331 remark: a control byte that is not LF/TAB/CR was accepted inside an
    # additional key or an additional string value, so rc=0 did not imply valid JSON
    scan_idx = gate_code.find('> "$scan"')
    guards.append(("the control-byte scan reads the raw body and runs before the JSON reader",
                   'scan="$tmp.scan"' in gate_code
                   and "tr -d '\\011\\012\\015" in gate_code
                   and scan_idx >= 0
                   and '< "$tmp"' in gate_code.split('> "$scan"')[0].split("tr -d ", 1)[-1]
                   and scan_idx < gate_code.index("awk -v diag="),
                   f"scan at {scan_idx}, reader at {gate_code.find('awk -v diag=')}"))
    # #332 remark: a pipeline carries only the status of its last command, so a
    # failing tr/wc turned an unexamined body into rc=0; every step must be checked
    guards.append(("the scan cannot fail open: tr and wc each have their own status check before awk",
                   "tr_rc=$?" in gate_code and "wc_rc=$?" in gate_code
                   and '[ "$tr_rc" -eq 0 ] ||' in gate_code
                   and '[ "$wc_rc" -eq 0 ] ||' in gate_code
                   and gate_code.index("tr_rc=$?") < gate_code.index("wc_rc=$?")
                   < gate_code.index("awk -v diag=")
                   and "| wc -c" not in gate_code,
                   "separate commands, no pipeline"))
    guards.append(("the scan's byte count is validated as a number before it is compared",
                   'case "$bad_bytes" in' in gate_code and "*[!0-9]*" in gate_code
                   and gate_code.index('case "$bad_bytes" in') < gate_code.index('if [ "$bad_bytes" -ne 0 ]')))
    guards.append(("the string reader refuses every byte below 0x20, not only LF, TAB and CR",
                   'if (c < " ") {' in gate_code and "export LC_ALL=C" in gate_code,
                   "byte comparison in the C locale"))

    # ---- #352: exclusivity, TTL accounting and the offline forward derivation
    wl = open(os.path.join(here, "window_lock.py")).read()
    guards.append(("#352 preflight verifies the window lock before its first kubectl call",
                   "window_lock.verify" in pre_src
                   and pre_src.index("window_lock.verify") < pre_src.index("live = read_live")))
    guards.append(("#352 rollback verifies the window lock before the guard and the first mutation",
                   "window_lock.verify" in rb
                   and rb.index("window_lock.verify") < rb.index("guard_delete_list(ct_path)")
                   and rb.index("window_lock.verify") < rb.index('kcmd + ["patch"')))
    guards.append(("#352 a lock is published atomically and never taken over by age",
                   "os.link(tmp, path)" in wl and "FileExistsError" in wl
                   and "utime" not in wl and "expire" not in wl.lower()
                   and "def unique_out" in wl and "os.mkdir(out)" in wl))
    guards.append(("#352 forward derivation models API defaulting instead of filtering live fields",
                   "def default_added_containers" in pre_src
                   and '("terminationMessagePath", "/dev/termination-log")' in pre_src
                   and '("terminationMessagePolicy", "File")' in pre_src
                   and "def default_image_pull_policy" in pre_src))
    guards.append(("#352 absence is legitimate only after the Job's OWN deadline, with evidence",
                   "deadline = comp_dt + timedelta(seconds=ttl)" in pre_src
                   and "early loss" in pre_src
                   and "no job completion evidence was supplied" in pre_src))
    guards.append(("#352 the 12 admitted identities are 10 permanent + 2 Jobs with TTL 3600",
                   len(PF.PERMANENT_ADMITTED) == 10 and len(PF.JOB_ADMITTED) == 2
                   and PF.JOB_TTL_SECONDS == 3600,
                   f"{len(PF.PERMANENT_ADMITTED)} permanent + {len(PF.JOB_ADMITTED)} Jobs"))
    guards.append(("#352 creation stage records a UID/Complete/completionTime/TTL proof per Job",
                   "def created_accounting" in pre_src and "JOB-STATE=CREATED" in pre_src
                   and "None if problems else" in pre_src))
    # ---- #355: ownership is a capability; no test clock on the production path
    guards.append(("#355 acquire mints a capability and stores only its SHA-256 plus an instance",
                   "secrets.token_hex(32)" in wl and "token_sha256" in wl
                   and "secrets.token_hex(16)" in wl and "def token_hash" in wl))
    guards.append(("#355 verify requires the capability, not just the run ID",
                   "def verify(lock_dir, run_id, token=None)" in wl
                   and 'secrets.compare_digest(token_hash(d["instance"], token)' in wl
                   and "a run ID is evidence, not ownership" in wl))
    guards.append(("#355 release is a compare-and-delete of the acquired instance",
                   'current.get("instance") != d["instance"]' in wl
                   and 'current.get("token_sha256") != d["token_sha256"]' in wl
                   and "changed during the run" in wl
                   and "replaced during release" in wl))
    guards.append(("#355 a capability file is never reused (O_EXCL, rc 34)",
                   "os.O_WRONLY | os.O_CREAT | os.O_EXCL" in wl and "RC_TOKEN_EXISTS = 34" in wl))
    guards.append(("#355 an older-schema lock is refused as LOCK_INVALID, never guessed",
                   'SCHEMA = "p8c-window-lock/2"' in wl and "pre-capability lock" in wl))
    guards.append(("#355 the mutating rollback resolves the capability before the guard",
                   "window_lock.resolve_token" in rb
                   and rb.index("window_lock.resolve_token") < rb.index("guard_delete_list(ct_path)")))
    guards.append(("#355 no --now CLI override on the mutating rollback (no test clock on the combat path)",
                   'add_argument("--now"' not in rb and "a.now" not in rb
                   and "def utc_now" in rb and "datetime.now(timezone.utc)" in rb,
                   "rollback clock is system UTC only"))
    guards.append(("#355 no --now CLI override on the read-only preflight either",
                   'add_argument("--now"' not in pre_src and "a.now" not in pre_src
                   and "def utc_now" in pre_src))
    guards.append(("#355 both production CLIs accept the capability file",
                   '"--token-file"' in rb and '"--token-file"' in pre_src))
    # ---- #356: publication and deletion are one critical section; acquire needs a channel
    guards.append(("#356 every writer takes an flock on a permanent gate inode inside the lock dir",
                   "import fcntl" in wl and "def gate(lock_dir)" in wl
                   and 'GATE_FILE = ".window-gate"' in wl
                   and "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)" in wl
                   and "os.O_RDWR | os.O_CREAT" in wl
                   and "GATE_WAIT_SECONDS" in wl))
    guards.append(("#356 the gate inode is never unlinked (a deleted gate would split the mutex)",
                   not any("unlink" in ln and "GATE_FILE" in ln for ln in wl.splitlines()),
                   "no unlink of the gate"))
    guards.append(("#356 release re-verifies and unlinks under ONE gate hold",
                   "with gate(lock_dir):" in wl
                   and wl.index("def release(") < wl.index("with gate(lock_dir):", wl.index("def release("))
                   < wl.index("d = verify(lock_dir, run_id, token)", wl.index("def release("))
                   < wl.index("os.unlink(path)", wl.index("def release("))
                   and wl.index("os.unlink(path)", wl.index("def release("))
                   < wl.index("return d", wl.index("def release("))))
    guards.append(("#356 acquire publishes under the same gate",
                   "with gate(lock_dir):" in wl
                   and wl.index("def acquire(") < wl.index("with gate(lock_dir):", wl.index("def acquire("))
                   < wl.index("os.link(tmp, path)", wl.index("def acquire("))))
    guards.append(("#356 a direct acquire without a capability channel is refused before any side effect",
                   "RC_NO_CHANNEL = 35" in wl
                   and "if not token_file and not in_memory:" in wl
                   and wl.index("if not token_file and not in_memory:", wl.index("def acquire("))
                   < wl.index("os.makedirs(lock_dir", wl.index("def acquire("))))
    guards.append(("#356 run is the in-memory channel and no subcommand prints the capability",
                   "in_memory=True" in wl and "print(token" not in wl
                   and "print(TOKEN_ENV" not in wl))
    for g in guards:
        name, ok = g[0], g[1]
        detail = f"  [{g[2]}]" if len(g) > 2 else ""
        print(f"{'PASS' if ok else 'FAIL'}  {name}{detail}")
        total += 1
        if not ok:
            failed_steps.append(f"static guard: {name}")

    # ---- 6. the applet inventory, re-derived from the pinned image rootfs
    print("\n===== pinned applet inventory (re-derived from the image rootfs)")
    if pinned:
        inv_image, committed = BUILD.applet_inventory(os.path.join(here, "pinned-image-applets.txt"))
        rendered = json.load(open(os.path.join(ev, "limited-fulcio-patch.json")))
        gate_image = [i["image"] for i in rendered[1]["value"] if i["name"] == "verify-ctlog-get-roots"][0]
        inv_checks = [
            ("the inventory header names the image the rendered gate actually runs",
             inv_image == gate_image, f"{inv_image} vs {gate_image}"),
            ("the inventory is not a subset: it lists the whole busybox of that image",
             len(committed) > 100, f"{len(committed)} words"),
        ]
        r = subprocess.run(["chroot", pinned, "/bin/busybox", "--list"], capture_output=True, text=True)
        live = {l.strip() for l in r.stdout.splitlines() if l.strip()}
        if os.path.exists(os.path.join(pinned, "usr/bin/curl")):
            live.add("curl")
        inv_checks.append((f"busybox --list inside the rootfs succeeds ({len(live)} words)",
                           r.returncode == 0 and len(live) > 100, r.stderr.strip()[:80]))
        inv_checks.append(("the committed applet list == the list derived from the rootfs",
                           live == committed,
                           f"only-on-disk={sorted(live - committed)[:5]} only-committed={sorted(committed - live)[:5]}"))
        for name, ok, detail in inv_checks:
            print(f"{'PASS' if ok else 'FAIL'}  {name}  [{detail}]")
            total += 1
            if not ok:
                failed_steps.append(f"inventory: {name}")
    else:
        print("SKIPPED (no --pinned-rootfs): the applet inventory was not re-derived")
        print(f"FAIL  the applet inventory cannot be trusted without the image rootfs")
        total += 1
        failed_steps.append("inventory: not re-derived")

    print()
    print(f"PACKAGE={'PASS' if not failed_steps else 'FAIL'} checks={total} failed_steps={len(failed_steps)}")
    for s in failed_steps:
        print(f"  failed: {s}")
    return 0 if not failed_steps else 1


if __name__ == "__main__":
    sys.exit(main())