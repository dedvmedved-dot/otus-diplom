#!/usr/bin/env python3
"""Rollback of the OWN HTTPS-route / trust-anchor resources to a saved good snapshot.

Invoked via rollback.sh (thin wrapper). Fail-closed semantics:

  - a snapshot (saved good state) is REQUIRED; missing -> STOP (rc=3)
  - owner/content check: every document in snapshot/all.yaml must be a resource
    OWNED by this package (kind+namespace+name in the OWNED set AND carrying the
    `app.kubernetes.io/part-of=sigstore-https-trust` label). A foreign object ->
    STOP (rc=3). The snapshot is never blindly applied.
  - restore = apply the snapshot; then remove the RESIDUE only: owned resources
    that are NOT present in the snapshot (never the resources just restored).
  - any kubectl failure aborts the rollback with its exit code (no silent drift).

Shared resources (namespace, GatewayClass, Services fulcio/rekor, bootstrap
Secrets) are NOT in the OWNED set and are NEVER touched (defense in depth).

Usage:
  rollback.py [--plan] [SNAPSHOT_DIR] [--namespace NS]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent

OWN_LABEL = "app.kubernetes.io/part-of"
OWN_LABEL_VALUE = "sigstore-https-trust"

# Complete owned set: (kind, name). Namespace is supplied at runtime (--namespace /
# SIGSTORE_NS, default "sigstore"). The kubectl `resource` form is the fully
# qualified plural used for delete; the `kind` form is what appears in manifests.
OWNED = [
    {"kind": "Gateway",     "resource": "gateways.gateway.networking.k8s.io", "name": "sigstore-gateway"},
    {"kind": "HTTPRoute",   "resource": "httproutes.gateway.networking.k8s.io", "name": "fulcio"},
    {"kind": "HTTPRoute",   "resource": "httproutes.gateway.networking.k8s.io", "name": "rekor"},
    {"kind": "HTTPRoute",   "resource": "httproutes.gateway.networking.k8s.io", "name": "trust"},
    {"kind": "Certificate", "resource": "certificates.cert-manager.io", "name": "sigstore-tls"},
    {"kind": "Deployment",  "resource": "deployments.apps", "name": "trust"},
    {"kind": "Service",     "resource": "services", "name": "trust"},
    {"kind": "ConfigMap",   "resource": "configmaps", "name": "trust-anchors"},
    {"kind": "ConfigMap",   "resource": "configmaps", "name": "trust-nginx-conf"},
]

# Resources that must NEVER be deleted (shared / owned by another package /
# managed by cert-manager or bootstrap). Defense in depth on top of the OWNED set.
SHARED_GUARD = {
    ("Namespace", "sigstore"),
    ("GatewayClass", "eg"),
    ("Service", "sigstore/fulcio"),
    ("Service", "sigstore/rekor"),
    ("Secret", "sigstore/fulcio-server-secret"),
    ("Secret", "sigstore/rekor-signer"),
    ("Secret", "sigstore/fulcio-root-key"),
}


def _owned_identities(ns: str) -> set[tuple[str, str, str]]:
    return {(o["kind"], ns, o["name"]) for o in OWNED}


def _owned_resource(kind: str) -> str | None:
    for o in OWNED:
        if o["kind"] == kind:
            return o["resource"]
    return None


def parse_snapshot(all_yaml: Path, ns: str) -> tuple[set[tuple[str, str, str]], list[str]]:
    """Validate snapshot/all.yaml (owner + content check).

    Returns (present, errs): `present` is the set of owned identities found in the
    snapshot; `errs` lists every invalid/foreign document. Any error makes the
    snapshot unusable (fail-closed)."""
    present: set[tuple[str, str, str]] = set()
    errs: list[str] = []
    try:
        docs = [d for d in yaml.safe_load_all(all_yaml.read_text()) if isinstance(d, dict)]
    except Exception as e:  # noqa: BLE001
        return present, [f"snapshot unreadable: {e}"]

    owned = _owned_identities(ns)
    for i, d in enumerate(docs, 1):
        kind = d.get("kind")
        meta = d.get("metadata") or {}
        name = meta.get("name")
        dns = meta.get("namespace")
        if not d.get("apiVersion") or not kind or not name:
            errs.append(f"doc {i}: missing apiVersion/kind/metadata.name")
            continue
        if not dns:
            errs.append(f"doc {i}: {kind}/{name}: metadata.namespace missing")
            continue
        if (kind, dns, name) not in owned:
            errs.append(f"doc {i}: foreign resource {kind}/{dns}/{name} — не принадлежит пакету")
            continue
        labels = meta.get("labels") or {}
        if labels.get(OWN_LABEL) != OWN_LABEL_VALUE:
            errs.append(f"doc {i}: {kind}/{name}: missing owner label {OWN_LABEL}={OWN_LABEL_VALUE}")
            continue
        present.add((kind, dns, name))
    return present, errs


def _run(cmd: list[str], plan: bool) -> int:
    if plan:
        print(" ".join(cmd))
        return 0
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"STOP: команда завершилась с кодом {r.returncode}: {' '.join(cmd)}",
              file=sys.stderr)
        if r.stderr.strip():
            print(r.stderr.strip(), file=sys.stderr)
        return r.returncode
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("snapshot", nargs="?", default="./snapshot")
    ap.add_argument("--namespace", default=os.environ.get("SIGSTORE_NS", "sigstore"))
    args = ap.parse_args()

    ns = args.namespace
    snap = Path(args.snapshot) / "all.yaml"
    if not snap.is_file():
        print(f"STOP: snapshot {snap} отсутствует — нечего восстанавливать (без изменений)",
              file=sys.stderr)
        return 3

    present, errs = parse_snapshot(snap, ns)
    if errs:
        for e in errs:
            print(f"STOP: {e}", file=sys.stderr)
        return 3

    # Residue = owned resources absent from the good snapshot (things the failed
    # apply introduced). Restored resources are NOT re-deleted.
    residue = sorted(_owned_identities(ns) - present,
                     key=lambda t: (t[0], t[2]))

    print(f"# rollback: restore own resources to saved good version ({Path(args.snapshot)})")

    rc = _run(["kubectl", "apply", "-f", str(snap)], args.plan)
    if rc:
        return rc

    for kind, dns, name in residue:
        res = _owned_resource(kind)
        assert res, kind
        # Defense in depth: refuse to delete anything in the shared guard.
        guard_key = (kind, f"{dns}/{name}")
        if guard_key in SHARED_GUARD or (kind, name) in SHARED_GUARD:
            print(f"# SKIP (shared/guarded): {kind}/{name}")
            continue
        rc = _run(["kubectl", "-n", dns, "delete", res, name, "--ignore-not-found"], args.plan)
        if rc:
            return rc

    print("# guard: shared resources (namespace, GatewayClass, fulcio/rekor Services, "
          "bootstrap Secrets) are NEVER deleted by this rollback")
    return 0


if __name__ == "__main__":
    sys.exit(main())
