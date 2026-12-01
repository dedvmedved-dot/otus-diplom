#!/usr/bin/env python3
"""
Offline verification of the P8C #284 Portal pin-alignment diff (#291, phase A).

Scope (read-only, no push/apply/dispatch/live-issuance):
  - The workflow .forgejo/workflows/p8c-portal-forgejo-release.yml is the ONLY
    file changed by the diff under test.  It aligns:
      * PINNED_SOURCE_SHA      4c09d6b4… -> 18d15a28…  (accepted #236 source)
      * PINNED_SOURCE_TREE_SHA256  e273368f… -> a77b600b… (derived from the tree)
      * checkout action pin    11d5960a… -> 11bd7190…  (pins.lock/versions.lock)
  - The REAL gate logic (forgejo_lock_gate.py, extracted from the pinned tools
    tree) is invoked in `inventory` mode for both the positive and negative
    (SHA-substitution) cases.  No stub re-implementation.

Exit code: 0 only when every check yields the EXPECTED outcome (fail-closed).
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]  # /root/otus-291
WORKFLOW = REPO / ".forgejo/workflows/p8c-portal-forgejo-release.yml"
PINS_LOCK = REPO / "portal/tools/pins.lock.json"
VERSIONS_LOCK = REPO / "portal/versions.lock"

OLD_SOURCE_SHA = "4c09d6b4a85e2d021516244988f48b92eade7acf"
NEW_SOURCE_SHA = "18d15a28ee3d9102e3611a6b540953059d2363d5"
TOOLS_SHA = "32a38ea1223ab8b0e10913a3c32c95d62c2661c6"
OLD_TREE_SHA256 = "e273368f01ef242d1fe267647d0c8c1c18f84cfc52e99f9d3974a51bccc13e01"
NEW_TREE_SHA256 = "a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18"
OLD_CHECKOUT = "11d5960a326750d5838078e36cf38b85af677262"
NEW_CHECKOUT = "11bd71901bbe5b1630ceea73d27597364c9af683"

SHA_RE = re.compile(r"^[0-9a-f]{40}$")

CHECKS = []  # (name, expected_ok: bool, ok: bool, detail)


def git(*args: str, cwd: Path = REPO) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True
    ).stdout


def record(name, expected_ok, ok, detail=""):
    CHECKS.append((name, expected_ok, ok, detail))


def tree_sha256(sha: str) -> str:
    out = git("ls-tree", "-r", "--name-only", sha)
    entries = out.splitlines()
    return hashlib.sha256(("\n".join(sorted(entries)) + "\n").encode()).hexdigest()


def main() -> int:
    # ---------------------------------------------------------------- static
    # 1. The NEW source ref exists and is the accepted #236 source commit.
    try:
        typ = git("cat-file", "-t", NEW_SOURCE_SHA).strip()
        subj = git("log", "-1", "--format=%s", NEW_SOURCE_SHA).strip()
        record("NEW_SOURCE_SHA exists+identity (#236 source)",
               True, typ == "commit" and "P8C #234" in subj,
               f"type={typ} subject={subj!r}")
    except subprocess.CalledProcessError as e:
        record("NEW_SOURCE_SHA exists+identity", True, False, str(e))

    # 2. Recomputed tree sha256 of the NEW source matches the new pin.
    recomputed_new = tree_sha256(NEW_SOURCE_SHA)
    record("PINNED_SOURCE_TREE_SHA256 recompute == new pin",
           True, recomputed_new == NEW_TREE_SHA256,
           f"recomputed={recomputed_new}")

    # 3. Sanity: the OLD pin/tree pair is self-consistent (method proven).
    recomputed_old = tree_sha256(OLD_SOURCE_SHA)
    record("method sanity: OLD tree sha256 == old pin",
           True, recomputed_old == OLD_TREE_SHA256,
           f"recomputed={recomputed_old}")

    # 4. Checkout pin consistency with the two in-repo lock files.
    pins = json.loads(PINS_LOCK.read_text())
    checkout_in_pinslock = next(
        (a["sha"] for a in pins.get("actions", []) if a.get("id") == "checkout"), None)
    vl = VERSIONS_LOCK.read_text()
    m = re.search(r'^\s*checkout:\s*"([0-9a-f]{40})"', vl, re.M)
    checkout_in_versions = m.group(1) if m else None
    record("checkout pin == pins.lock.json", True,
           checkout_in_pinslock == NEW_CHECKOUT, f"pins.lock={checkout_in_pinslock}")
    record("checkout pin == portal/versions.lock", True,
           checkout_in_versions == NEW_CHECKOUT, f"versions.lock={checkout_in_versions}")

    # 5. Workflow now references ONLY the new values.
    wf = WORKFLOW.read_text()
    record("workflow has 0 stale source/tree/checkout refs", True,
           (OLD_SOURCE_SHA not in wf and OLD_TREE_SHA256 not in wf
            and OLD_CHECKOUT not in wf),
           f"old_source={wf.count(OLD_SOURCE_SHA)} old_tree={wf.count(OLD_TREE_SHA256)} "
           f"old_checkout={wf.count(OLD_CHECKOUT)}")
    record("workflow has new source (2x), tree (1x), checkout (6x)", True,
           wf.count(NEW_SOURCE_SHA) == 2 and wf.count(NEW_TREE_SHA256) == 1
           and wf.count(NEW_CHECKOUT) == 6,
           f"source={wf.count(NEW_SOURCE_SHA)} tree={wf.count(NEW_TREE_SHA256)} "
           f"checkout={wf.count(NEW_CHECKOUT)}")

    # 6. YAML well-formedness + top-level structure.
    try:
        doc = yaml.safe_load(wf)
        has_on = ("on" in doc) or (True in doc)
        record("workflow YAML well-formed + name/on/jobs", True,
               isinstance(doc, dict) and isinstance(doc.get("name"), str)
               and has_on and isinstance(doc.get("jobs"), dict),
               f"name={doc.get('name')!r} jobs={list(doc.get('jobs', {}))}")
    except Exception as e:  # noqa: BLE001
        record("workflow YAML well-formed + name/on/jobs", True, False, str(e))

    # 7. Balanced ${{ }} expressions.
    record("workflow ${{ }} expressions balanced", True,
           wf.count("${{") == wf.count("}}"),
           f"open={wf.count('${{')} close={wf.count('}}')}")

    # ------------------------------------------------- real gate (inventory)
    # The gate module computes TRUSTED_TOOLS_ROOT = Path(__file__).parents[2] at
    # import, so it MUST live at <tools-root>/portal/tools/forgejo_lock_gate.py.
    tools_root = Path(tempfile.mkdtemp(prefix="tools-root-"))
    gate_dir = tools_root / "portal" / "tools"
    gate_dir.mkdir(parents=True, exist_ok=True)
    gate_path = gate_dir / "forgejo_lock_gate.py"
    gate_path.write_text(git("show", f"{TOOLS_SHA}:portal/tools/forgejo_lock_gate.py"))

    src_inv = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
    src_inv.write(git("ls-tree", "-r", "--name-only", NEW_SOURCE_SHA))
    src_inv.close()
    tools_inv = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
    tools_inv.write(git("ls-tree", "-r", "--name-only", TOOLS_SHA))
    tools_inv.close()

    def run_inventory(source_sha, tree_sha):
        r = subprocess.run(
            ["python3", str(gate_path), "inventory",
             "--source-inventory", src_inv.name,
             "--tools-inventory", tools_inv.name,
             "--pinned-source", source_sha,
             "--pinned-tools", TOOLS_SHA,
             "--source-tree-sha256", tree_sha],
            capture_output=True, text=True)
        try:
            detail = r.stdout.strip()
        except Exception:  # noqa: BLE001
            detail = r.stdout
        return r.returncode, detail

    # 8. Positive: real gate passes with the new pins.
    rc, detail = run_inventory(NEW_SOURCE_SHA, NEW_TREE_SHA256)
    record("REAL gate inventory (new pins) -> PASS", True, rc == 0,
           f"rc={rc} {detail}")

    # 9. Negative: substituted (old) tree sha256 -> gate FAILS (tamper detected).
    rc, detail = run_inventory(NEW_SOURCE_SHA, OLD_TREE_SHA256)
    record("NEGATIVE: substituted tree sha256 -> gate FAILS", True, rc != 0,
           f"rc={rc} {detail}")

    # 10. Negative: source/tools pins made identical -> gate FAILS.
    r = subprocess.run(
        ["python3", str(gate_path), "inventory",
         "--source-inventory", src_inv.name,
         "--tools-inventory", tools_inv.name,
         "--pinned-source", TOOLS_SHA,
         "--pinned-tools", TOOLS_SHA,
         "--source-tree-sha256", NEW_TREE_SHA256],
        capture_output=True, text=True)
    record("NEGATIVE: source==tools pin -> gate FAILS", True, r.returncode != 0,
           f"rc={r.returncode} {r.stdout.strip()}")

    # ------------------------------------------------- source-pin checkout check
    # Faithful reproduction of the workflow's runtime check:
    #   test "$(git -C src rev-parse HEAD)" = "$PINNED_SOURCE_SHA" || exit 1
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "src"
        subprocess.run(["git", "-C", str(REPO), "worktree", "add", "--detach",
                        str(src), NEW_SOURCE_SHA],
                       capture_output=True, text=True, check=True)
        head = git("-C", str(src), "rev-parse", "HEAD").strip()

        # positive: correct pin
        p = subprocess.run(["bash", "-c",
                            f'test "$(git -C "{src}" rev-parse HEAD)" = "{NEW_SOURCE_SHA}"'],
                           capture_output=True)
        record("source-pin checkout check (correct pin) -> PASS", True,
               p.returncode == 0 and head == NEW_SOURCE_SHA,
               f"HEAD={head[:12]}… rc={p.returncode}")

        # negative: substituted pin (old SHA) -> the check exits 1
        p = subprocess.run(["bash", "-c",
                            f'test "$(git -C "{src}" rev-parse HEAD)" = "{OLD_SOURCE_SHA}"'],
                           capture_output=True)
        record("NEGATIVE: substituted source pin -> check FAILS", True,
               p.returncode != 0, f"HEAD={head[:12]}… vs {OLD_SOURCE_SHA[:12]}… rc={p.returncode}")

        subprocess.run(["git", "-C", str(REPO), "worktree", "remove", "--force",
                        str(src)], capture_output=True, text=True)

    # -------------------------------------------------------------- verdict
    failed = [c for c in CHECKS if c[2] != c[1]]
    print("=" * 72)
    for name, expected, ok, detail in CHECKS:
        status = "PASS" if ok == expected else "FAIL"
        print(f"[{status}] {name}")
        if detail:
            print(f"        {detail}")
    print("=" * 72)
    print(f"CHECKS_TOTAL={len(CHECKS)} CHECKS_PASS={len(CHECKS) - len(failed)} "
          f"CHECKS_FAIL={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
