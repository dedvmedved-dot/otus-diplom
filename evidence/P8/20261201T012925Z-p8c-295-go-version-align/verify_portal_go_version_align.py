#!/usr/bin/env python3
"""
Offline verification of the P8C #295 Go-toolchain alignment in the Portal
Forgejo release workflow.

Scope (read-only: no push/apply/dispatch/issuance, no network):
  - Goal: every EFFECTIVE Go version/toolchain reference of
    .forgejo/workflows/p8c-portal-forgejo-release.yml must equal the toolchain of
    the ACCEPTED build #236 (source commit 18d15a28…, review #236 FINAL ACCEPTED).
  - Reference is NOT hardcoded dogma: it is read from the pinned source tree
    itself, at the PINNED_SOURCE_SHA parsed out of the workflow:
        src@18d15a28:portal/tools/pins.lock.json   -> binaries[id=go]
        src@18d15a28:portal/versions.lock          -> application.go /
                                                      application.go_archive_sha256
    That is exactly what the accepted #236 build compiled with (Go 1.27.4,
    sha256 7226736c…) and it is the only toolchain source the build can use,
    because install-verified-go.sh downloads https://go.dev/dl/go$GO_VERSION…
    and verifies $GO_SHA256 — both supplied by the workflow `env:` block.
  - Pins (source / tree / checkout / tools) must be UNCHANGED by this diff.

Negative controls (must FAIL, i.e. exit 1):
  1. GO_VERSION reverted to 1.27.3 (with its own sha256)
  2. GO_VERSION=1.27.4 but GO_SHA256 of 1.27.3  (cross-mismatched pair)
  3. GO_VERSION bumped to a version the reference does not carry (1.27.5)
  4. GO_SHA256 tampered by one hex digit

Exit code 0 only when EVERY check yields its EXPECTED outcome (fail-closed).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_WORKFLOW = REPO / ".forgejo/workflows/p8c-portal-forgejo-release.yml"

# Pins that this task must NOT change (base = head of PR #292).
EXPECTED_SOURCE_SHA = "18d15a28ee3d9102e3611a6b540953059d2363d5"
EXPECTED_TREE_SHA256 = "a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18"
EXPECTED_TOOLS_SHA = "32a38ea1223ab8b0e10913a3c32c95d62c2661c6"
EXPECTED_CHECKOUT = "11bd71901bbe5b1630ceea73d27597364c9af683"
STALE_CHECKOUT = "11d5960a326750d5838078e36cf38b85af677262"

# The superseded pair (#293 finding: workflow said 1.27.3 while #236 built 1.27.4)
OLD_GO_VERSION = "1.27.3"
OLD_GO_SHA256 = "65efbc80fdc1fa2cd2631cad5b481777a68e8725f34e89f50fc6ac714e379b40"

CHECKS: list[tuple[str, bool, bool, str]] = []  # (name, expected_ok, ok, detail)


def record(name: str, expected_ok: bool, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, expected_ok, ok, detail))


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(REPO), capture_output=True, text=True, check=True
    ).stdout


def env_value(text: str, key: str) -> list[str]:
    """All top-level `KEY: "value"` occurrences inside the workflow env block."""
    return re.findall(rf'^\s*{key}:\s*"([^"]*)"\s*$', text, re.M)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workflow", default=str(DEFAULT_WORKFLOW),
                    help="workflow file under test (default: repo workflow)")
    ap.add_argument("--skip-pin-checks", action="store_true",
                    help="skip the 'pins unchanged' checks (used by negative controls)")
    args = ap.parse_args()
    wf_path = Path(args.workflow)
    wf = wf_path.read_text()

    # ---------------------------------------------------------------- reference
    # 1. The reference tree exists and is the accepted #236 source commit.
    src_sha = (env_value(wf, "PINNED_SOURCE_SHA") or [EXPECTED_SOURCE_SHA])[0]
    try:
        typ = git("cat-file", "-t", src_sha).strip()
        subj = git("log", "-1", "--format=%s", src_sha).strip()
        record("reference source commit exists (#236 accepted source)",
               True, typ == "commit" and "P8C #234" in subj and "1.27.4" in subj,
               f"{src_sha[:12]}… type={typ} subject={subj!r}")
    except subprocess.CalledProcessError as e:  # pragma: no cover
        record("reference source commit exists (#236 accepted source)", True, False, str(e))

    # 2. Reference toolchain straight out of the pinned source tree.
    pins = json.loads(git("show", f"{src_sha}:portal/tools/pins.lock.json"))
    go_pin = next(b for b in pins["binaries"] if b["id"] == "go")
    versions_lock = git("show", f"{src_sha}:portal/versions.lock")
    m_v = re.search(r'^\s*go:\s*"([^"]+)"', versions_lock, re.M)
    m_s = re.search(r'^\s*go_archive_sha256:\s*"([0-9a-f]{64})"', versions_lock, re.M)
    ref_version = go_pin["version"]
    ref_sha = go_pin["sha256"]

    record("reference pins.lock.json defines a go toolchain", True,
           bool(ref_version) and bool(re.fullmatch(r"[0-9a-f]{64}", ref_sha)),
           f"pins.lock go={ref_version} sha256={ref_sha[:12]}…")
    record("reference pins.lock.json go version == 1.27.4 (as reviewed in #236)",
           True, ref_version == "1.27.4", f"pins.lock={ref_version}")
    record("reference versions.lock agrees with pins.lock.json",
           True,
           bool(m_v) and bool(m_s) and m_v.group(1) == ref_version and m_s.group(1) == ref_sha,
           f"versions.lock go={m_v.group(1) if m_v else None} "
           f"sha256={(m_s.group(1)[:12] + '…') if m_s else None}")
    record("reference URL is https://go.dev/dl/go<version>.linux-amd64.tar.gz", True,
           go_pin["url"] == f"https://go.dev/dl/go{ref_version}.linux-amd64.tar.gz",
           go_pin["url"])

    # ------------------------------------------------------- effective versions
    go_versions = env_value(wf, "GO_VERSION")
    go_shas = env_value(wf, "GO_SHA256")

    record("workflow declares exactly ONE effective GO_VERSION", True,
           len(go_versions) == 1, f"count={len(go_versions)} values={go_versions}")
    record("workflow declares exactly ONE effective GO_SHA256", True,
           len(go_shas) == 1, f"count={len(go_shas)} values={go_shas}")

    wf_version = go_versions[0] if go_versions else None
    wf_sha = go_shas[0] if go_shas else None

    record("effective GO_VERSION == reference (#236) version", True,
           wf_version == ref_version, f"workflow={wf_version} reference={ref_version}")
    record("effective GO_SHA256 == reference (#236) sha256", True,
           wf_sha == ref_sha, f"workflow={wf_sha} reference={ref_sha}")

    # No stale 1.27.3 toolchain anywhere in the executed workflow.
    record("workflow has 0 references to the superseded Go 1.27.3", True,
           OLD_GO_VERSION not in wf and OLD_GO_SHA256 not in wf,
           f"version_hits={wf.count(OLD_GO_VERSION)} sha_hits={wf.count(OLD_GO_SHA256)}")
    # No other Go pin smuggled in (image tags, setup-go, hardcoded archive URL).
    hardcoded = re.findall(r"go1\.27\.[0-9]+|golang:1\.[0-9.]+|setup-go", wf)
    record("workflow has no second/hardcoded Go version source", True,
           not hardcoded, f"hits={hardcoded}")

    # Effectiveness proof: the install script consumes the env pair and pins the
    # toolchain locally (GOTOOLCHAIN=local), so no auto-download can override it.
    try:
        script = git("show", f"{src_sha}:portal/tools/install-verified-go.sh")
        uses_env = ('${GO_VERSION:?' in script) and ('${GO_SHA256:?' in script)
        local_tc = "GOTOOLCHAIN=local" in script
        record("install-verified-go.sh@reference consumes GO_VERSION/GO_SHA256 "
               "(env is the effective source) + GOTOOLCHAIN=local", True,
               uses_env and local_tc,
               f"uses_env={uses_env} gotoolchain_local={local_tc}")
    except subprocess.CalledProcessError as e:  # pragma: no cover
        record("install-verified-go.sh@reference consumes env pair", True, False, str(e))

    install_steps = len(re.findall(r"bash portal/tools/install-verified-go\.sh", wf))

    # ---------------------------------------------------------- pins unchanged
    if not args.skip_pin_checks:
        tree = (env_value(wf, "PINNED_SOURCE_TREE_SHA256") or [None])[0]
        tools = (env_value(wf, "PINNED_TOOLS_SHA") or [None])[0]
        record("pin PINNED_SOURCE_SHA unchanged (18d15a28…)", True,
               src_sha == EXPECTED_SOURCE_SHA, f"workflow={src_sha}")
        record("pin PINNED_SOURCE_TREE_SHA256 unchanged (a77b600b…)", True,
               tree == EXPECTED_TREE_SHA256, f"workflow={tree}")
        record("pin PINNED_TOOLS_SHA unchanged (32a38ea1…)", True,
               tools == EXPECTED_TOOLS_SHA, f"workflow={tools}")
        record("checkout pin unchanged (11bd7190…, 6 steps, 0 stale 11d5960a…)",
               True,
               wf.count(EXPECTED_CHECKOUT) == 6 and STALE_CHECKOUT not in wf,
               f"new={wf.count(EXPECTED_CHECKOUT)} stale={wf.count(STALE_CHECKOUT)}")

    # ------------------------------------------------------- structure sanity
    try:
        import yaml  # noqa: PLC0415
        doc = yaml.safe_load(wf)
        env = doc.get("env", {})
        record("workflow YAML well-formed; env carries the matched pair", True,
               isinstance(doc, dict) and isinstance(env, dict)
               and env.get("GO_VERSION") == wf_version
               and env.get("GO_SHA256") == wf_sha,
               f"name={doc.get('name')!r} GO_VERSION={env.get('GO_VERSION')} "
               f"GO_SHA256={(env.get('GO_SHA256') or '')[:12]}…")
    except Exception as e:  # noqa: BLE001  # pragma: no cover
        record("workflow YAML well-formed; env carries the matched pair", True, False, str(e))

    record("workflow ${{ }} expressions still balanced", True,
           wf.count("${{") == wf.count("}}"),
           f"open={wf.count('${{')} close={wf.count('}}')}")
    record("both Go install steps unchanged (2x install-verified-go.sh)", True,
           install_steps == 2, f"steps={install_steps}")

    # --------------------------------------------------------- negative controls
    def run_tampered(label: str, old: str, new: str, expected_rc_nonzero: bool = True):
        """Copy the workflow, apply a textual substitution, re-run this checker."""
        assert old in wf, f"negative control '{label}': pattern not found"
        tampered = wf.replace(old, new, 1)
        with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False,
                                         encoding="utf-8") as fh:
            fh.write(tampered)
            tmp = fh.name
        r = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--workflow", tmp,
             "--skip-pin-checks"],
            capture_output=True, text=True)
        hits = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("[FAIL]")]
        record(f"NEGATIVE: {label} -> checker FAILS (exit {r.returncode})", True,
               (r.returncode != 0) == expected_rc_nonzero,
               f"rc={r.returncode} failed_checks={len(hits)}"
               + (f" first={hits[0][:80]}" if hits else ""))
        Path(tmp).unlink(missing_ok=True)

    if wf_version == ref_version and wf_sha == ref_sha:
        run_tampered("revert GO_VERSION/GO_SHA256 to 1.27.3 pair",
                     f'GO_VERSION: "{ref_version}"',
                     f'GO_VERSION: "{OLD_GO_VERSION}"')
        run_tampered("cross-mismatched pair: 1.27.4 version + 1.27.3 sha256",
                     ref_sha, OLD_GO_SHA256)
        run_tampered("bump to 1.27.5 (not in the accepted #236 reference)",
                     f'GO_VERSION: "{ref_version}"',
                     'GO_VERSION: "1.27.5"')
        run_tampered("tampered sha256 (one hex digit flipped)",
                     ref_sha, "0" + ref_sha[1:])
    else:
        record("NEGATIVE controls executed (only on the aligned workflow)", True,
               False, "workflow under test is not aligned; negatives skipped")

    # ------------------------------------------------------------------ verdict
    failed = [c for c in CHECKS if c[2] != c[1]]
    print("=" * 78)
    print(f"workflow under test: {wf_path}")
    print(f"reference: #236 source {src_sha} (go {ref_version}, sha256 {ref_sha})")
    print("=" * 78)
    for name, expected, ok, detail in CHECKS:
        status = "PASS" if ok == expected else "FAIL"
        print(f"[{status}] {name}")
        if detail:
            print(f"        {detail}")
    print("=" * 78)
    print(f"CHECKS_TOTAL={len(CHECKS)} CHECKS_PASS={len(CHECKS) - len(failed)} "
          f"CHECKS_FAIL={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
