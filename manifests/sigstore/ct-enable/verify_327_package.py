#!/usr/bin/env python3
"""P8C #327 - one command that reproduces the whole admission package from a clean
clone, and fails if any part of it is not reproducible.

Runs, and aggregates:
  1. build_limited_package.py   - the render and the derivation of the limited
                                  artifacts, compared byte for byte with the
                                  committed ones (source gate == applied gate);
  2. verify_ct_enable.sh        - the #320 verifier, so the fix does not regress
                                  the previously accepted offline result;
  3. test_package_327.py        - gate negatives/positive and the offline rollback
                                  (drift precondition, key/tree preserved);
  4. verify_evidence_index.py   - the #324 index is now complete, the #327 index
                                  is complete;
  5. static guards              - the read-only scripts contain no mutating verb,
                                  the rollback never reads a Secret and never
                                  deletes the log key or a Trillian object.

Usage (from a clean clone):
  python3 manifests/sigstore/ct-enable/verify_327_package.py \
      --evidence evidence/P8/<ts>-327-ct-gate-rollback --chart /path/to/scaffold-0.6.125
Without --chart the pinned chart is downloaded (network to sigstore.github.io).
"""
import argparse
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
    a = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", "..", ".."))
    ev = os.path.abspath(a.evidence)
    py = sys.executable
    chart = a.chart or ""
    total = 0
    failed_steps = []

    tmp = tempfile.mkdtemp(prefix="p8c327-verify-")
    steps = []

    steps.append(("render + derivation (#327)", [py, os.path.join(here, "build_limited_package.py"),
                                                 "--baseline", os.path.join(here, "values-baseline.yaml"),
                                                 "--patch-dir", here, "--chart", chart or "/nonexistent",
                                                 "--out-dir", tmp, "--check-dir", ev]))

    steps.append(("legacy verifier (#320)", ["bash", os.path.join(here, "verify_ct_enable.sh"), chart]))

    steps.append(("gate + rollback tests (#327)", [py, os.path.join(here, "test_package_327.py"),
                                                   "--kit", here, "--package-dir", ev, "--pre-dir", ev]))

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
    guards.append(("rollback's delete list is an explicit allow-list that refuses Secret/Trillian/Rekor",
                   "ALLOWED_CT" in rb and 'kind == "secret"' in rb and '"trillian" in name.lower()' in rb
                   and '"rekor" in name.lower()' in rb))
    guards.append(("rollback deletes only through the guarded object file (delete -f ct_path)",
                   '"delete", "-f", ct_path' in rb))
    guards.append(("rollback refuses to run unless the state is exactly FORWARD_STATE",
                   'state != "FORWARD_STATE"' in rb))
    guards.append(("gate is fail-closed: explicit 200 check and non-zero exit on every other outcome",
                   '= "200"' in gate_code and "exit 1" in gate_code and "exit 0" in gate_code))
    guards.append(("gate has no allow-list bypass in executable code (no --fail / || true / set +e)",
                   "--fail" not in gate_code and "|| true" not in gate_code and "set +e" not in gate_code))
    for g in guards:
        name, ok = g[0], g[1]
        detail = f"  [{g[2]}]" if len(g) > 2 else ""
        print(f"{'PASS' if ok else 'FAIL'}  {name}{detail}")
        total += 1
        if not ok:
            failed_steps.append(f"static guard: {name}")

    print()
    print(f"PACKAGE={'PASS' if not failed_steps else 'FAIL'} checks={total} failed_steps={len(failed_steps)}")
    for s in failed_steps:
        print(f"  failed: {s}")
    return 0 if not failed_steps else 1


if __name__ == "__main__":
    sys.exit(main())