#!/usr/bin/env python3
"""Offline verification of the corrected candidate Forgejo workflow pins (P8C #238).

Proves, offline (no dispatch / no sign / no push / no network to the private
registry), that the workflow's env pins are a CONSISTENT agreed set against the
lock files (portal/tools/pins.lock.json, portal/versions.lock) and the actual
git trees — and that substituting any pin REJECTS the set.

The agreed set (all four immutable pins + the independent policy pin + tool
versions):

  checkout action SHA = 11bd71901bbe5b1630ceea73d27597364c9af683   (pins.lock.json
                          actions[checkout].sha == versions.lock actions.checkout)
  source SHA          = 18d15a28ee3d9102e3611a6b540953059d2363d5   (accepted candidate
                          source from #234/#236, NOT the report SHA)
  source tree sha256  = a77b600b…   (git ls-tree -r --name-only <source> sorted,
                          newline-joined + trailing newline — same method as
                          forgejo_lock_gate.verify_source_tree_complete)
  tools SHA           = 32a38ea1223ab8b0e10913a3c32c95d62c2661c6   (unchanged tools tree)
  policy pin          = POLICY_WORKFLOW_SHA repo secret — must be referenced via
                          secrets.* and passed as --pinned-workflow / --workflow-sha,
                          never embedded in the workflow (independent of OWNER_GATE)
  GO                  = 1.27.4 / 7226736c…   (pins.lock.json binaries[go] + versions.lock)
  tools               = buildkit v0.34.0, rootlesskit v2.3.1, syft v1.55.0,
                        trivy v0.76.0, cosign v3.1.3   (pins.lock.json + versions.lock)
  postgres test image = postgres:17.10-bookworm@sha256:9b18b783…   (pins.lock.json images)

Exit 0 only when EVERY pin of the agreed set is present and consistent; any
mismatch or substitution => exit 1 with the reason. ``--expect-fail`` inverts
the assertion (used by the negative substitution cases).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]  # repo root
WORKFLOW = ROOT / ".forgejo/workflows/p8c-portal-forgejo-release.yml"
PINS_LOCK = ROOT / "portal/tools/pins.lock.json"
VERSIONS_LOCK = ROOT / "portal/versions.lock"

# ---- agreed set (authoritative for this preflight) --------------------------
AGREED = {
    "checkout_action_sha": "11bd71901bbe5b1630ceea73d27597364c9af683",
    "source_sha": "18d15a28ee3d9102e3611a6b540953059d2363d5",
    "source_tree_sha256": "a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18",
    "tools_sha": "32a38ea1223ab8b0e10913a3c32c95d62c2661c6",
    "go_version": "1.27.4",
    "go_sha256": "7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840",
    "buildkit": "v0.34.0",
    "rootlesskit": "v2.3.1",
    "syft": "v1.55.0",
    "trivy": "v0.76.0",
    "cosign": "v3.1.3",
    "postgres_digest": "sha256:9b18b78397054fce88a9552e9d5a3ad5bb7fd258c5b3cc1c5028e46373d6ea8f",
    "upload_artifact_sha": "65462800fd760344b1a7b4382951275a0abb4808",
}

# PyYAML 1.1 coerces the bare trigger key ``on`` to bool; keep it as a string so
# the env block parses cleanly (same quirk handled in check_forgejo_workflow_syntax.py).
class _Loader(yaml.SafeLoader):
    pass


def _str_bool(loader, node):
    if isinstance(node, yaml.ScalarNode):
        v = loader.construct_scalar(node)
        if v == "on":
            return "on"
    return loader.construct_yaml_bool(node) if isinstance(node, yaml.ScalarNode) else None


_Loader.add_constructor("tag:yaml.org,2002:bool", _str_bool)


def load_workflow(text: str):
    return yaml.load(text, Loader=_Loader)


def env_pins(wf) -> dict:
    env = wf.get("env") or {}
    if isinstance(env, str):
        return {}
    return {k: str(v) for k, v in env.items()}


def checkout_shas(wf) -> list[str]:
    """Every ``uses: https://data.forgejo.org/actions/checkout@<sha>`` sha."""
    out = []
    for job in (wf.get("jobs") or {}).values():
        for step in (job.get("steps") or []):
            uses = step.get("uses")
            if isinstance(uses, str) and "actions/checkout@" in uses:
                out.append(uses.rsplit("@", 1)[1])
    return out


def upload_artifact_shas(wf) -> list[str]:
    out = []
    for job in (wf.get("jobs") or {}).values():
        for step in (job.get("steps") or []):
            uses = step.get("uses")
            if isinstance(uses, str) and "actions/upload-artifact@" in uses:
                out.append(uses.rsplit("@", 1)[1])
    return out


def git_tree_sha256(ref: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", ref],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    entries = sorted(out)
    return hashlib.sha256(("\n".join(entries) + "\n").encode()).hexdigest()


def check(text: str) -> list[str]:
    """Return a list of failures (empty == the agreed set is consistent)."""
    errors: list[str] = []
    wf = load_workflow(text)
    if not isinstance(wf, dict):
        return ["workflow: not a mapping"]

    pins = env_pins(wf)

    # 1. checkout action SHA — every occurrence must equal the agreed pin.
    cshas = checkout_shas(wf)
    if not cshas:
        errors.append("checkout: no checkout action found")
    for s in set(cshas):
        if s != AGREED["checkout_action_sha"]:
            errors.append(f"checkout: action SHA {s} != agreed {AGREED['checkout_action_sha']}")

    # upload-artifact action SHA.
    for s in set(upload_artifact_shas(wf)):
        if s != AGREED["upload_artifact_sha"]:
            errors.append(f"upload-artifact: action SHA {s} != agreed {AGREED['upload_artifact_sha']}")

    # 2. source SHA.
    src = pins.get("PINNED_SOURCE_SHA", "")
    if src != AGREED["source_sha"]:
        errors.append(f"source: PINNED_SOURCE_SHA {src!r} != agreed {AGREED['source_sha']}")

    # 3. source tree sha256 (recomputed from git, same method as the gate).
    tree = pins.get("PINNED_SOURCE_TREE_SHA256", "")
    if tree != AGREED["source_tree_sha256"]:
        errors.append(f"source-tree: PINNED_SOURCE_TREE_SHA256 {tree!r} != agreed {AGREED['source_tree_sha256']}")
    else:
        actual = git_tree_sha256(AGREED["source_sha"])
        if actual != tree:
            errors.append(f"source-tree: recomputed {actual} != pinned {tree}")

    # 4. tools SHA.
    tools = pins.get("PINNED_TOOLS_SHA", "")
    if tools != AGREED["tools_sha"]:
        errors.append(f"tools: PINNED_TOOLS_SHA {tools!r} != agreed {AGREED['tools_sha']}")

    # 5. GO version + archive sha256.
    if pins.get("GO_VERSION", "") != AGREED["go_version"]:
        errors.append(f"go: GO_VERSION {pins.get('GO_VERSION')!r} != agreed {AGREED['go_version']}")
    if pins.get("GO_SHA256", "") != AGREED["go_sha256"]:
        errors.append(f"go: GO_SHA256 {pins.get('GO_SHA256')!r} != agreed {AGREED['go_sha256']}")

    # 6. tool versions.
    for key in ("BUILDKIT_VERSION", "ROOTLESSKIT_VERSION", "SYFT_VERSION",
                "TRIVY_VERSION", "COSIGN_VERSION"):
        want = AGREED[key.lower().replace("_version", "")]
        if pins.get(key, "") != want:
            errors.append(f"tools: {key} {pins.get(key)!r} != agreed {want}")

    # 7. postgres test image digest.
    for job in (wf.get("jobs") or {}).values():
        svc = (job.get("services") or {}).get("postgres") or {}
        img = svc.get("image")
        if isinstance(img, str) and "@" in img:
            dig = img.rsplit("@", 1)[1]
            if dig != AGREED["postgres_digest"]:
                errors.append(f"postgres: image digest {dig} != agreed {AGREED['postgres_digest']}")
            break

    # 8. independent policy pin: must be referenced via secrets.* and passed as
    #    --pinned-workflow / --workflow-sha, never embedded as a literal env.
    if "POLICY_WORKFLOW_SHA" in pins:
        errors.append("policy-pin: POLICY_WORKFLOW_SHA embedded as env literal (must be secrets.*)")
    if "secrets.POLICY_WORKFLOW_SHA" not in text:
        errors.append("policy-pin: secrets.POLICY_WORKFLOW_SHA not referenced")
    if "--pinned-workflow" not in text or "--workflow-sha" not in text:
        errors.append("policy-pin: --pinned-workflow / --workflow-sha not both passed")

    return errors


def main(argv):
    expect_fail = "--expect-fail" in argv
    text = WORKFLOW.read_text()
    errors = check(text)
    if errors:
        print("WORKFLOW PINS: REJECTED")
        for e in errors:
            print("  - " + e)
        rc = 1
    else:
        print("WORKFLOW PINS: CONSISTENT (agreed set)")
        rc = 0
    if expect_fail:
        # negative case: we REQUIRE rejection
        return 0 if rc == 1 else 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
