#!/usr/bin/env python3
"""Offline verification of the HTTPS + trust-anchors profile (#203, spec #200).

Воспроизводимо на текущем HEAD, БЕЗ сети и БЕЗ кластера. Прогоняет профиль
`profile.py` (render/plan/verify) на offline-фикстурах и негативные сценарии:
незаданный контур, чужой CA, изменённый якорь, конфликт ресурсов, возврат к
отозванному ключу. «Успешный render» НЕ является развёртыванием (live BLOCKED).

Запуск:
  python3 offline_verify_https.py

Выход: 0 = все проверки PASS (fail-closed иначе); фикстуры сгенерированы
локально (openssl) и маркированы OFFLINE.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import profile as P  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []


def record(name, status, detail):
    assert status in ("PASS", "FAIL", "SKIP", "STOP"), status
    RESULTS.append((name, status, detail))
    print("%-20s %-4s  %s" % (name, status, detail))


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


# ---------------------------------------------------------------------------
# Fixture generation (offline, local openssl)
# ---------------------------------------------------------------------------
def _gen_fixtures(d: Path) -> dict:
    """Generate test Fulcio root/intermediate + Rekor key + a SECOND (foreign)
    root. Returns dict of file paths."""
    def sh(*args):
        r = run(list(args), cwd=str(d))
        if r.returncode != 0:
            raise RuntimeError("openssl failed: %s -> %s" % (args, r.stderr))
        return r

    cfg = d / "ca-profile.cnf"
    cfg.write_text("""[req]\ndistinguished_name = dn\nprompt = no\n\n[dn]\n\n[v3_ca]\nbasicConstraints = critical,CA:TRUE\nkeyUsage = critical,keyCertSign,cRLSign\nsubjectKeyIdentifier = hash\n\n[v3_leaf]\nbasicConstraints = critical,CA:FALSE\nkeyUsage = critical,digitalSignature\nextendedKeyUsage = codeSigning\n""")

    # root A
    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout",
       "-out", "root-a.key")
    sh("openssl", "req", "-new", "-x509", "-key", "root-a.key", "-sha256", "-days", "3650",
       "-subj", "/O=offline-test/CN=Offline-Root-A",
       "-addext", "basicConstraints=critical,CA:TRUE",
       "-addext", "keyUsage=critical,keyCertSign,cRLSign",
       "-out", "root-a.crt")
    # intermediate A signed by root A
    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "int-a.key")
    sh("openssl", "req", "-new", "-key", "int-a.key", "-sha256",
       "-subj", "/O=offline-test/CN=Offline-Int-A", "-out", "int-a.csr")
    sh("openssl", "x509", "-req", "-in", "int-a.csr", "-CA", "root-a.crt", "-CAkey", "root-a.key",
       "-CAcreateserial", "-sha256", "-days", "1825",
       "-extfile", str(cfg), "-extensions", "v3_ca", "-out", "int-a.crt")

    # root B (foreign CA)
    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "root-b.key")
    sh("openssl", "req", "-new", "-x509", "-key", "root-b.key", "-sha256", "-days", "3650",
       "-subj", "/O=offline-test/CN=Offline-Root-B",
       "-addext", "basicConstraints=critical,CA:TRUE",
       "-addext", "keyUsage=critical,keyCertSign,cRLSign",
       "-out", "root-b.crt")

    # Rekor key + SPKI DER
    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "rekor.key")
    sh("openssl", "ec", "-in", "rekor.key", "-pubout", "-out", "rekor.pub.pem")
    sh("openssl", "ec", "-in", "rekor.key", "-pubout", "-outform", "DER", "-out", "rekor.pub.der")

    return {
        "root_a": d / "root-a.crt",
        "int_a": d / "int-a.crt",
        "root_b": d / "root-b.crt",
        "rekor_pub_pem": d / "rekor.pub.pem",
        "rekor_pub_der": d / "rekor.pub.der",
    }


def _build_anchors(d: Path, fx: dict, root_crt: Path, tag="v1") -> Path:
    """Build /anchors/<tag>/ with manifest.json + current.json (real SHA/fp)."""
    anchors = d / ("anchors-" + tag)
    ver = anchors / "v1"
    ver.mkdir(parents=True)

    root_pem = root_crt.read_bytes()
    int_pem = fx["int_a"].read_bytes()
    rekor_pem = fx["rekor_pub_pem"].read_bytes()

    (ver / "fulcio-root.pem").write_bytes(root_pem)
    (ver / "fulcio-intermediate.pem").write_bytes(int_pem)
    (ver / "rekor.pem").write_bytes(rekor_pem)

    manifest = {
        "mediaType": P.ANCHOR_MANIFEST_MEDIA_TYPE,
        "version": "v1",
        "publishedAt": "2026-11-29T00:00:00Z",
        "anchors": [
            {"role": "fulcio-root", "name": "fulcio-root.pem", "format": "x509-pem",
             "sha256": P.sha256_hex(root_pem),
             "derSha256Fingerprint": P.der_fingerprint(root_pem)},
            {"role": "fulcio-intermediate", "name": "fulcio-intermediate.pem", "format": "x509-pem",
             "sha256": P.sha256_hex(int_pem),
             "derSha256Fingerprint": P.der_fingerprint(int_pem)},
            {"role": "rekor", "name": "rekor.pem", "format": "spki-pem",
             "sha256": P.sha256_hex(rekor_pem),
             "derSha256Fingerprint": P.der_fingerprint(rekor_pem)},
        ],
        "revoked": [],
        "overlapWith": [],
        "independentSource": {
            "id": "offline-test-independent-source",
            "version": "1",
            "pinnedRootFingerprint": P.der_fingerprint(root_pem),
        },
    }
    (ver / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (anchors / "current.json").write_text(
        json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}) + "\n")
    return anchors


def _valid_circuit() -> dict:
    return {
        "circuit": {
            "namespace": "sigstore",
            "dns_zone": "offline.test",
            "gateway_class": "eg",
            "fqdns": {"fulcio": "fulcio.offline.test",
                      "rekor": "rekor.offline.test",
                      "trust": "trust.offline.test"},
            "issuer": {"name": "sigstore-ca", "kind": "ClusterIssuer", "group": "cert-manager.io"},
            "services": {"fulcio": {"name": "fulcio", "namespace": "sigstore", "port": 80},
                         "rekor": {"name": "rekor", "namespace": "sigstore", "port": 80},
                         "trust": {"name": "trust", "namespace": "sigstore", "port": 80}},
            "tls_renewal": {"duration": "720h", "renewBefore": "168h"},
            "visibility": "172.30.140.0/24",
            "dns": [{"name": "fulcio.offline.test", "type": "A", "target": "172.30.140.110", "ttl": 300},
                    {"name": "rekor.offline.test", "type": "A", "target": "172.30.140.110", "ttl": 300},
                    {"name": "trust.offline.test", "type": "A", "target": "172.30.140.110", "ttl": 300}],
        }
    }


def _placeholder_circuit() -> dict:
    return {
        "circuit": {
            "namespace": "<sigstore-namespace>",
            "dns_zone": "<contour>",
            "gateway_class": "<gateway-class>",
            "fqdns": {"fulcio": "fulcio.<contour>",
                      "rekor": "rekor.<contour>",
                      "trust": "trust.<contour>"},
            "issuer": {"name": "<issuer-name>", "kind": "ClusterIssuer", "group": "cert-manager.io"},
            "services": {"fulcio": {"name": "fulcio", "namespace": "sigstore", "port": 80},
                         "rekor": {"name": "rekor", "namespace": "sigstore", "port": 80},
                         "trust": {"name": "trust", "namespace": "sigstore", "port": 80}},
            "tls_renewal": {"duration": "720h", "renewBefore": "168h"},
            "visibility": "<allowed-client-segment>",
            "dns": [{"name": "fulcio.<contour>", "type": "A", "target": "<ingress-address>", "ttl": 300}],
        }
    }


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
def check_circuit() -> None:
    errs = P.validate_circuit(_valid_circuit())
    record("CIRCUIT_VALID", "PASS" if not errs else "FAIL",
           "valid circuit -> %d errors" % len(errs))

    errs = P.validate_circuit(_placeholder_circuit())
    ok = bool(errs)
    record("CIRCUIT_UNSET", "PASS" if ok else "FAIL",
           "placeholder circuit -> %d STOP reasons (fail-closed)" % len(errs))


def check_render() -> None:
    try:
        docs = P.render(_valid_circuit())
    except P.ProfileError as e:
        record("RENDER", "FAIL", "STOP: %s" % e)
        return
    kinds = {}
    for d in docs:
        kinds.setdefault(d["kind"], []).append(d)
    gw = kinds.get("Gateway", [{}])[0]
    listeners = gw.get("spec", {}).get("listeners", [])
    https_only = all(l.get("port") == 443 and l.get("protocol") == "HTTPS" for l in listeners)
    names = {l["name"] for l in listeners}
    record("RENDER_GATEWAY", "PASS" if (https_only and names == {"fulcio-https", "rekor-https", "trust-https"}) else "FAIL",
           "Gateway 3×HTTPS listeners (no HTTP): %s" % ", ".join(sorted(names)))
    record("RENDER_ROUTES", "PASS" if len(kinds.get("HTTPRoute", [])) == 3 else "FAIL",
           "3 HTTPRoutes (fulcio/rekor/trust)")
    record("RENDER_CERTS", "PASS" if len(kinds.get("Certificate", [])) == 3 else "FAIL",
           "3 cert-manager Certificates")
    trust = [d for d in kinds.get("HTTPRoute", []) if d["metadata"]["name"] == "trust"][0]
    paths = [m.get("path", {}).get("value")
             for m in trust["spec"]["rules"][0].get("matches", [])]
    record("RENDER_TRUST_PATH", "PASS" if paths == ["/anchors/"] else "FAIL",
           "trust route paths = /anchors/ only (no admin/DB/metrics export)")
    cm = kinds.get("ConfigMap", [])
    has_anchors_cm = any(d["metadata"]["name"] == "trust-anchors" for d in cm)
    record("RENDER_TRUST_CM", "PASS" if has_anchors_cm else "FAIL",
           "trust-anchors ConfigMap present")


def check_plan() -> None:
    try:
        res = P.plan(_valid_circuit(), inventory=[])
    except P.ProfileError as e:
        record("PLAN", "FAIL", "STOP: %s" % e)
        return
    created = [i for i, a in res["changes"] if a == "CREATE"]
    record("PLAN_CREATE", "PASS" if created and res["idempotent"] is False else "FAIL",
           "empty inventory -> %d CREATE" % len(created))

    docs = P.render(_valid_circuit())
    try:
        res2 = P.plan(_valid_circuit(), inventory=docs)
    except P.ProfileError as e:
        record("PLAN_IDEMPOTENT", "FAIL", "STOP: %s" % e)
        return
    record("PLAN_IDEMPOTENT", "PASS" if res2["idempotent"] else "FAIL",
           "re-plan over rendered docs -> no changes (idempotent)")

    # conflict: a foreign Gateway already owns fulcio.offline.test
    conflict_inv = [{
        "apiVersion": "gateway.networking.k8s.io/v1", "kind": "Gateway",
        "metadata": {"name": "other-gateway", "namespace": "other"},
        "spec": {"gatewayClassName": "eg",
                 "listeners": [{"name": "x", "port": 443, "protocol": "HTTPS",
                                "hostname": "fulcio.offline.test"}]},
    }]
    try:
        P.plan(_valid_circuit(), inventory=conflict_inv)
        record("PLAN_CONFLICT", "FAIL", "foreign Gateway conflict NOT detected")
    except P.ProfileError as e:
        record("PLAN_CONFLICT", "PASS", "STOP on foreign hostname owner: %s" % e)


def check_anchors() -> None:
    with tempfile.TemporaryDirectory(prefix="offline-anchors-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        anchors = _build_anchors(d, fx, fx["root_a"])

        # positive
        errs = P.validate_anchors(anchors)
        record("ANCHORS_POSITIVE", "PASS" if not errs else "FAIL",
               "valid anchors -> %d errors" % len(errs))

        # foreign CA: independent source pinnedRootFingerprint = root B
        indep_foreign = {"id": "offline-test-independent-source", "version": "1",
                         "pinnedRootFingerprint": P.der_fingerprint(fx["root_b"].read_bytes())}
        errs = P.validate_anchors(anchors, independent=indep_foreign)
        ok = any("foreign CA" in e for e in errs)
        record("ANCHORS_FOREIGN_CA", "PASS" if ok else "FAIL",
               "foreign CA pinned root -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # modified anchor: flip one byte in root.pem, keep manifest sha256
        mod = d / "anchors-mod"
        (mod / "v1").mkdir(parents=True)
        for f in ("fulcio-root.pem", "fulcio-intermediate.pem", "rekor.pem"):
            (mod / "v1" / f).write_bytes((anchors / "v1" / f).read_bytes())
        (mod / "v1" / "manifest.json").write_text(
            (anchors / "v1" / "manifest.json").read_text())
        (mod / "current.json").write_text((anchors / "current.json").read_text())
        root_data = bytearray((mod / "v1" / "fulcio-root.pem").read_bytes())
        # flip a byte in the DER body (after the PEM header), keeping it parseable-ish
        idx = root_data.find(b"\nMII")
        if idx >= 0:
            root_data[idx + 1] ^= 0x01
        (mod / "v1" / "fulcio-root.pem").write_bytes(bytes(root_data))
        errs = P.validate_anchors(mod)
        ok = any("MODIFIED anchor" in e or "SHA-256 mismatch" in e for e in errs)
        record("ANCHORS_MODIFIED", "PASS" if ok else "FAIL",
               "modified anchor -> SHA-256 mismatch STOP (%s)" % ("; ".join(errs) or "NONE"))

        # revoked reuse: mark fulcio-root revoked
        rev = d / "anchors-rev"
        (rev / "v1").mkdir(parents=True)
        for f in ("fulcio-root.pem", "fulcio-intermediate.pem", "rekor.pem"):
            (rev / "v1" / f).write_bytes((anchors / "v1" / f).read_bytes())
        mf = json.loads((anchors / "v1" / "manifest.json").read_text())
        mf["revoked"] = ["fulcio-root"]
        (rev / "v1" / "manifest.json").write_text(json.dumps(mf, indent=2))
        (rev / "current.json").write_text((anchors / "current.json").read_text())
        errs = P.validate_anchors(rev)
        ok = any("revoked" in e for e in errs)
        record("ANCHORS_REVOKED", "PASS" if ok else "FAIL",
               "revoked anchor published -> STOP (%s)" % ("; ".join(errs) or "NONE"))


def check_secret_scan() -> None:
    patterns = [
        (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "PEM private key"),
        (r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", "compact JWT"),
        (r"ghp_[A-Za-z0-9]{36}", "github PAT"),
        (r"AKIA[0-9A-Z]{16}", "AWS key"),
    ]
    hits = []
    for f in HERE.iterdir():
        if f.suffix not in (".md", ".yaml", ".json", ".example", ".py"):
            continue
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            for pat, label in patterns:
                if re.search(pat, line):
                    hits.append("%s:%s" % (f.name, label))
    record("SECRET_SCAN", "PASS" if not hits else "FAIL",
           "no PEM/JWT/token in https package" if not hits else "HITS: " + ",".join(hits))


def main() -> int:
    check_circuit()
    check_render()
    check_plan()
    check_anchors()
    check_secret_scan()

    failed = [n for n, s, _ in RESULTS if s == "FAIL"]
    passed = [n for n, s, _ in RESULTS if s == "PASS"]
    print("\n---- SUMMARY ----")
    print("checks=%d passed=%d failed=%d" % (len(RESULTS), len(passed), len(failed)))
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print("OFFLINE_HTTPS_ANCHORS_VERIFICATION = PASS (offline fixtures; live BLOCKED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
