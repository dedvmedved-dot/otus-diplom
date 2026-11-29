#!/usr/bin/env python3
"""CLI consumer verifier for a published /anchors/<version>/ tree.

Verifies a published trust-anchor tree against BOTH:
  (a) its own immutable manifest.json — schema + per-file SHA-256 + the SHA-256
      fingerprint of the DER certificate (x509) or DER SubjectPublicKeyInfo (spki),
  (b) an INDEPENDENT pinned source (anchors/expected-fingerprints.pinned.json) —
      the previously-pinned root + per-role fingerprints. No trust-on-first-use:
      a missing/empty pinned root or ANY fingerprint mismatch is a hard failure.

This is the consumer command: scripts/tests assert its EXIT CODE, not internal
error lists.

Exit codes:
  0  PASS — manifest, file bytes and independent pins all agree
  1  verification failed (any check)
  2  usage / missing input (missing dir, pins file, manifest, ...)

No private keys, secrets or cluster access; deterministic and offline.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from pathlib import Path

import jsonschema
import yaml

HERE = Path(__file__).resolve().parent

_PEM_BODY = re.compile(
    r"-----BEGIN [^-]+-----\s*(.*?)\s*-----END [^-]+-----", re.S
)


def der_fingerprint(pem_text: str) -> str:
    """SHA-256 of the base64-decoded PEM body (DER cert for x509, DER SPKI for keys)."""
    m = _PEM_BODY.search(pem_text)
    if not m:
        raise ValueError("no PEM block found")
    return hashlib.sha256(base64.b64decode(m.group(1))).hexdigest()


def verify_anchors_dir(anchors_dir: Path, pins: dict) -> list[str]:
    """Return a list of error strings; empty list == verified."""
    errs: list[str] = []
    if not anchors_dir.is_dir():
        return [f"anchors dir not found: {anchors_dir}"]

    cur_file = anchors_dir / "current-version"
    if not cur_file.is_file():
        errs.append("current-version pointer missing")
        return errs
    version = cur_file.read_text().strip()
    if not version:
        errs.append("current-version pointer empty")
        return errs

    vdir = anchors_dir / version
    if not vdir.is_dir():
        errs.append(f"version dir not found: {vdir}")
        return errs

    manifest_path = vdir / "manifest.json"
    if not manifest_path.is_file():
        errs.append(f"manifest.json not found in {vdir}")
        return errs
    try:
        manifest = json.loads(manifest_path.read_text())
    except Exception as e:  # noqa: BLE001
        errs.append(f"manifest.json unreadable: {e}")
        return errs

    schema = json.loads((HERE / "anchors" / "manifest.schema.json").read_text())
    try:
        jsonschema.validate(manifest, schema)
    except jsonschema.ValidationError as e:
        errs.append(f"manifest schema: {e.message}")

    if manifest.get("version") != version:
        errs.append(f"manifest.version {manifest.get('version')!r} != current-version {version!r}")

    # Per-file SHA-256 + DER/SPKI fingerprint (from the manifest's own claims).
    # The manifest's declared roles/fingerprints are collected separately (below)
    # for the independent-pin cross-check, independent of file-byte verification.
    for e in manifest.get("anchors", []):
        f = vdir / e["name"]
        if not f.is_file():
            errs.append(f"{e['name']}: file missing")
            continue
        data = f.read_bytes()
        if hashlib.sha256(data).hexdigest() != e["sha256"]:
            errs.append(f"{e['name']}: sha256(file) mismatch")
            continue
        try:
            got = der_fingerprint(data.decode("latin-1"))
        except Exception as ex:  # noqa: BLE001
            errs.append(f"{e['name']}: cannot parse PEM: {ex}")
            continue
        if got != e["fingerprint"]["value"]:
            errs.append(f"{e['name']}: DER/SPKI fingerprint mismatch")

    # Independent pinned source (no-TOFU): required, non-empty, per-role match.
    # Cross-check uses the MANIFEST's declared fingerprints (what is published),
    # which is orthogonal to whether the on-disk bytes currently match.
    manifest_roles = {e["role"]: e["fingerprint"]["value"] for e in manifest.get("anchors", [])}
    src = pins.get("source") or {}
    if not src.get("id") or not src.get("pinned_root_fingerprint"):
        errs.append("independentSource: id/pinned_root_fingerprint empty — no-TOFU BLOCKED")
    pin_anchors = {a.get("role"): a for a in pins.get("anchors", [])}
    if not pin_anchors:
        errs.append("independent pins: anchors empty — доверие при первом обращении не устанавливается")
    for role, fp in manifest_roles.items():
        pin = pin_anchors.get(role)
        if pin is None:
            errs.append(f"independent pins: роль {role!r} отсутствует в независимом источнике")
            continue
        if pin.get("fingerprint_sha256_der") != fp:
            errs.append(f"independent pins: {role} fingerprint mismatch (pinned vs published)")
    for role in pin_anchors:
        if role not in manifest_roles:
            errs.append(f"independent pins: роль {role!r} есть в pins, но отсутствует в manifest")

    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--anchors-dir", required=True, help="published /anchors/ root (has current-version + vN/)")
    ap.add_argument("--pins", required=True, help="expected-fingerprints.pinned.json (independent source)")
    args = ap.parse_args()

    anchors_dir = Path(args.anchors_dir)
    pins_path = Path(args.pins)
    if not pins_path.is_file():
        print(f"STOP: pins file not found: {pins_path}", file=sys.stderr)
        return 2
    try:
        pins = json.loads(pins_path.read_text())
    except Exception as e:  # noqa: BLE001
        print(f"STOP: pins file unreadable: {e}", file=sys.stderr)
        return 2

    errs = verify_anchors_dir(anchors_dir, pins)
    if errs:
        for e in errs:
            print(f"FAIL: {e}", file=sys.stderr)
        return 1
    print("ANCHORS_VERIFIED = PASS (manifest + files + independent pins)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
