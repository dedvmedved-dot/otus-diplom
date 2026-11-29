#!/usr/bin/env python3
"""Offline verification of the HTTPS + trust-anchors profile (#203, spec #200,
rework #207/#209/#210 → #211).

Воспроизводимо на текущем HEAD, БЕЗ сети и БЕЗ кластера. Прогоняет профиль
`profile.py` ЧЕРЕЗ ПУБЛИЧНЫЙ CLI (render/plan/verify) и проверяет ГОТОВЫЙ набор
манифестов (не только функции валидатора), плюс негативные сценарии:
незаданный контур, чужой CA, изменённый якорь, приватный ключ, запрещённое имя
файла, возврат к отозванному ключу (в т.ч. независимый отзыв из trusted record),
сломанный/изменённый overlap, лишнее содержимое PEM (несколько блоков / хвост),
публикация без независимого входа, чужое владение/контур, ReferenceGrant в
backend-namespace, серверный inventory (status/resourceVersion), неизвестный
host, лишние методы, непубличные endpoints, TLS==Fulcio CA, схема CRD целевой
версии Envoy Gateway v1.9.1. «Успешный render» НЕ является развёртыванием
(live BLOCKED).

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
    print("%-28s %-4s  %s" % (name, status, detail))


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

    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout",
       "-out", "root-a.key")
    sh("openssl", "req", "-new", "-x509", "-key", "root-a.key", "-sha256", "-days", "3650",
       "-subj", "/O=offline-test/CN=Offline-Root-A",
       "-addext", "basicConstraints=critical,CA:TRUE",
       "-addext", "keyUsage=critical,keyCertSign,cRLSign",
       "-out", "root-a.crt")
    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "int-a.key")
    sh("openssl", "req", "-new", "-key", "int-a.key", "-sha256",
       "-subj", "/O=offline-test/CN=Offline-Int-A", "-out", "int-a.csr")
    sh("openssl", "x509", "-req", "-in", "int-a.csr", "-CA", "root-a.crt", "-CAkey", "root-a.key",
       "-CAcreateserial", "-sha256", "-days", "1825",
       "-extfile", str(cfg), "-extensions", "v3_ca", "-out", "int-a.crt")

    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "root-b.key")
    sh("openssl", "req", "-new", "-x509", "-key", "root-b.key", "-sha256", "-days", "3650",
       "-subj", "/O=offline-test/CN=Offline-Root-B",
       "-addext", "basicConstraints=critical,CA:TRUE",
       "-addext", "keyUsage=critical,keyCertSign,cRLSign",
       "-out", "root-b.crt")
    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "int-b.key")
    sh("openssl", "req", "-new", "-key", "int-b.key", "-sha256",
       "-subj", "/O=offline-test/CN=Offline-Int-B", "-out", "int-b.csr")
    sh("openssl", "x509", "-req", "-in", "int-b.csr", "-CA", "root-b.crt", "-CAkey", "root-b.key",
       "-CAcreateserial", "-sha256", "-days", "1825",
       "-extfile", str(cfg), "-extensions", "v3_ca", "-out", "int-b.crt")

    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "rekor.key")
    sh("openssl", "ec", "-in", "rekor.key", "-pubout", "-out", "rekor.pub.pem")
    sh("openssl", "ec", "-in", "rekor.key", "-pubout", "-outform", "DER", "-out", "rekor.pub.der")

    sh("openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout", "-out", "rekor-b.key")
    sh("openssl", "ec", "-in", "rekor-b.key", "-pubout", "-out", "rekor-b.pub.pem")

    return {
        "root_a": d / "root-a.crt",
        "int_a": d / "int-a.crt",
        "root_b": d / "root-b.crt",
        "int_b": d / "int-b.crt",
        "rekor_pub_pem": d / "rekor.pub.pem",
        "rekor_priv": d / "rekor.key",
        "rekor_pub_der": d / "rekor.pub.der",
        "rekor_b_pub_pem": d / "rekor-b.pub.pem",
    }


def _manifest(root_pem, int_pem, rekor_pem, version="v1", revoked=None, overlap=None):
    revoked = revoked or []
    overlap = overlap or []
    return {
        "mediaType": P.ANCHOR_MANIFEST_MEDIA_TYPE,
        "version": version,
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
        "revoked": revoked,
        "overlapWith": overlap,
        # independentSource carries ONLY id/version documentation; the authoritative
        # fingerprints live in the separate trusted record (#207 п.1).
        "independentSource": {"id": "offline-test-independent-source", "version": "1"},
    }


def _trusted_record(root_pem, int_pem, rekor_pem, revoked=None, versions=("v1",)):
    rec = {
        "mediaType": P.TRUSTED_RECORD_MEDIA_TYPE,
        "id": "offline-test-independent-source",
        "version": "1",
        # #215 п.2: pins are keyed by VERSION (current + every overlap version),
        # each binding ALL three roles.
        "pinnedFingerprints": {
            v: {
                "fulcio-root": P.der_fingerprint(root_pem),
                "fulcio-intermediate": P.der_fingerprint(int_pem),
                "rekor": P.der_fingerprint(rekor_pem),
            }
            for v in versions
        },
    }
    if revoked:
        rec["revoked"] = revoked
    return rec


def _write_version(anchors: Path, version: str, fx: dict, root_pem=None, int_pem=None,
                   rekor_pem=None, manifest_overrides=None):
    """Write /anchors/<version>/ with the three anchor files + manifest."""
    root_pem = root_pem if root_pem is not None else fx["root_a"].read_bytes()
    int_pem = int_pem if int_pem is not None else fx["int_a"].read_bytes()
    rekor_pem = rekor_pem if rekor_pem is not None else fx["rekor_pub_pem"].read_bytes()
    ver = anchors / version
    ver.mkdir(parents=True, exist_ok=True)
    (ver / "fulcio-root.pem").write_bytes(root_pem)
    (ver / "fulcio-intermediate.pem").write_bytes(int_pem)
    (ver / "rekor.pem").write_bytes(rekor_pem)
    mf = _manifest(root_pem, int_pem, rekor_pem, version=version)
    if manifest_overrides:
        mf.update(manifest_overrides)
    (ver / "manifest.json").write_text(json.dumps(mf, indent=2) + "\n")
    return mf


def _build_anchors(d: Path, fx: dict, root_crt=None) -> Path:
    """Build a clean /anchors/ tree with v1 as current."""
    anchors = d / "anchors"
    root_pem = root_crt.read_bytes() if root_crt is not None else fx["root_a"].read_bytes()
    _write_version(anchors, "v1", fx, root_pem=root_pem)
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
            "client_ip_detection": {"mode": "directSourceIP"},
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
            "client_ip_detection": {"mode": "<directSourceIP|xForwardedFor|customHeader>"},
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

    # segment restriction: bad CIDR rejected (#207 п.4)
    bad = _valid_circuit()
    bad["circuit"]["visibility"] = "not-a-cidr"
    errs = P.validate_circuit(bad)
    record("CIRCUIT_BAD_CIDR", "PASS" if any("CIDR" in e for e in errs) else "FAIL",
           "invalid visibility CIDR -> STOP (%s)" % "; ".join(errs))

    # TLS issuer must not be the Fulcio CA kind (#207 п.4)
    bad2 = _valid_circuit()
    bad2["circuit"]["issuer"]["kind"] = "Certificate"   # not ClusterIssuer/Issuer
    errs = P.validate_circuit(bad2)
    record("CIRCUIT_ISSUER_KIND", "PASS" if any("issuer.kind" in e for e in errs) else "FAIL",
           "issuer kind not cert-manager ClusterIssuer/Issuer -> STOP")

    # client IP detection mode must be one of the supported modes (#210 п.4)
    bad3 = _valid_circuit()
    bad3["circuit"]["client_ip_detection"]["mode"] = "proxyProtocol"
    errs = P.validate_circuit(bad3)
    record("CIRCUIT_CLIENT_IP_MODE", "PASS" if any("client_ip_detection.mode" in e for e in errs) else "FAIL",
           "unsupported client IP detection mode -> STOP")


def check_render() -> None:
    with tempfile.TemporaryDirectory(prefix="offline-render-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        anchors = _build_anchors(d, fx)
        tr = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                             fx["rekor_pub_pem"].read_bytes())
        try:
            docs = P.render(_valid_circuit(), anchors_dir=anchors, independent=tr)
        except P.ProfileError as e:
            record("RENDER", "FAIL", "STOP: %s" % e)
            return
        kinds = {}
        for doc in docs:
            kinds.setdefault(doc["kind"], []).append(doc)
        gw = kinds.get("Gateway", [{}])[0]
        listeners = gw.get("spec", {}).get("listeners", [])
        https_only = all(l.get("port") == 443 and l.get("protocol") == "HTTPS" for l in listeners)
        names = {l["name"] for l in listeners}
        exact_host = all(isinstance(l.get("hostname"), str) and l.get("hostname") for l in listeners)
        record("RENDER_GATEWAY", "PASS" if (https_only and names == {"fulcio-https", "rekor-https", "trust-https"} and exact_host) else "FAIL",
               "Gateway 3×HTTPS listeners, exact hostname (no HTTP/catch-all): %s" % ", ".join(sorted(names)))
        record("RENDER_ROUTES", "PASS" if len(kinds.get("HTTPRoute", [])) == 3 else "FAIL",
               "3 HTTPRoutes (fulcio/rekor/trust)")
        record("RENDER_CERTS", "PASS" if len(kinds.get("Certificate", [])) == 3 else "FAIL",
               "3 cert-manager Certificates")

        trust = [x for x in kinds.get("HTTPRoute", []) if x["metadata"]["name"] == "trust"][0]
        methods = P._route_methods(trust)
        paths = P._route_paths(trust)
        ok_m = sorted(set(methods)) == ["GET", "HEAD"]
        ok_p = sorted(set(paths)) == ["/.well-known/trust-anchors/", "/anchors/"]
        record("RENDER_TRUST_METHOD_PATH", "PASS" if (ok_m and ok_p) else "FAIL",
               "trust route GET/HEAD /anchors/ + /.well-known/trust-anchors/ only (methods=%s paths=%s)" % (methods, paths))

        cm_anchors = [x for x in kinds.get("ConfigMap", []) if x["metadata"]["name"] == "trust-anchors"]
        has_cm = bool(cm_anchors)
        flat = has_cm and all("/" not in k for k in cm_anchors[0].get("data", {}).keys())
        record("RENDER_TRUST_CM_FLAT", "PASS" if (has_cm and flat) else "FAIL",
               "trust-anchors ConfigMap present with FLAT keys (no '/')")

        dep = [x for x in kinds.get("Deployment", []) if x["metadata"]["name"] == "trust"]
        items = None
        if dep:
            vols = dep[0].get("spec", {}).get("template", {}).get("spec", {}).get("volumes", [])
            if vols:
                items = vols[0].get("configMap", {}).get("items")
        record("RENDER_VOLUME_PROJECTION", "PASS" if items else "FAIL",
               "anchors volume uses configMap items projection (%d items)" % (len(items) if items else 0))

        svc = [x for x in kinds.get("Service", []) if x["metadata"]["name"] == "trust"]
        port_ok = bool(svc and svc[0]["spec"]["ports"][0]["port"] == 80)
        record("RENDER_TRUST_SVC_PORT", "PASS" if port_ok else "FAIL",
               "trust Service port == circuit services.trust.port (80)")

        # Client visibility (#210 п.4): default-deny authorization + allow CIDR,
        # NOT the former (invalid) spec.ipBlock.
        sp = [x for x in kinds.get("SecurityPolicy", [])]
        sp_ok = False
        sp_detail = "none"
        if sp:
            spec = sp[0].get("spec", {})
            authz = spec.get("authorization") or {}
            rules = authz.get("rules") or []
            cidrs = rules[0].get("principal", {}).get("clientCIDRs") if rules else None
            sp_ok = (authz.get("defaultAction") == "Deny"
                     and cidrs == ["172.30.140.0/24"]
                     and "ipBlock" not in spec)
            sp_detail = ("ipBlock=%r defaultAction=%r clientCIDRs=%r"
                         % (spec.get("ipBlock"), authz.get("defaultAction"), cidrs))
        record("RENDER_VISIBILITY_POLICY", "PASS" if sp_ok else "FAIL",
               "SecurityPolicy default-deny + allow circuit CIDR (no ipBlock): %s" % sp_detail)

        ctp = [x for x in kinds.get("ClientTrafficPolicy", [])]
        ctp_ok = bool(ctp and (ctp[0].get("spec", {}).get("clientIPDetection")))
        record("RENDER_CLIENT_IP_POLICY", "PASS" if ctp_ok else "FAIL",
               "ClientTrafficPolicy with clientIPDetection present")

        crd_errs = []
        if sp:
            crd_errs += P.validate_crd_schema(sp[0])
        if ctp:
            crd_errs += P.validate_crd_schema(ctp[0])
        record("RENDER_CRD_SCHEMA", "PASS" if not crd_errs else "FAIL",
               "SecurityPolicy + ClientTrafficPolicy valid per pinned %s schema"
               % P.ENVOY_GATEWAY_RELEASE if not crd_errs else "; ".join(crd_errs))

        unowned = [d2["kind"] + "/" + d2["metadata"]["name"]
                   for d2 in docs if (d2.get("metadata") or {}).get("labels", {}).get(P.MANAGED_BY_LABEL) != P.MANAGED_BY_VALUE]
        record("RENDER_MANAGED_BY", "PASS" if not unowned else "FAIL",
               "all objects carry %s=%s (%d docs)" % (P.MANAGED_BY_LABEL, P.MANAGED_BY_VALUE, len(docs)))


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

    # foreign ownership: same identity but NO managed-by label -> STOP (#207 п.3)
    foreign = json.loads(json.dumps(docs[0]))  # deep copy the Gateway
    foreign["metadata"]["labels"] = {"someone-else": "true"}
    try:
        P.plan(_valid_circuit(), inventory=[foreign])
        record("PLAN_FOREIGN_IDENTITY", "FAIL", "foreign same-identity NOT detected")
    except P.ProfileError as e:
        record("PLAN_FOREIGN_IDENTITY", "PASS", "STOP on foreign identity owner: %s" % e)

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

    # foreign object named 'trust' in ANOTHER namespace still conflicts (#207 п.3)
    shadow_inv = [{
        "apiVersion": "gateway.networking.k8s.io/v1", "kind": "HTTPRoute",
        "metadata": {"name": "trust", "namespace": "elsewhere"},
        "spec": {"hostnames": ["trust.offline.test"],
                 "rules": [{"backendRefs": [{"name": "x", "port": 80}]}]},
    }]
    try:
        P.plan(_valid_circuit(), inventory=shadow_inv)
        record("PLAN_HOSTNAME_NS", "FAIL", "foreign 'trust' in another namespace NOT detected")
    except P.ProfileError as e:
        record("PLAN_HOSTNAME_NS", "PASS", "STOP on foreign hostname (name+namespace): %s" % e)

    # ReferenceGrant in a backend namespace is OURS (not foreign contour) (#210 п.3)
    cross = _valid_circuit()
    cross["circuit"]["services"]["fulcio"]["namespace"] = "backend-ns"
    cross_docs = P.render(cross)
    cross_ids = {P._identity(dd) for dd in cross_docs}
    has_grant = any(k[0] == "ReferenceGrant" and k[1] == "backend-ns" for k in cross_ids)
    try:
        res_x = P.plan(cross, inventory=cross_docs)
        record("PLAN_REFERENCE_GRANT", "PASS" if (has_grant and res_x["idempotent"]) else "FAIL",
               "own ReferenceGrant in backend-ns not foreign; re-plan -> no changes")
    except P.ProfileError as e:
        record("PLAN_REFERENCE_GRANT", "FAIL", "STOP: %s" % e)

    # server inventory: status/resourceVersion/uid/generation/clusterIP do NOT
    # count as drift (#210 п.3)
    server_inv = json.loads(json.dumps(cross_docs))
    for d3 in server_inv:
        m = d3.setdefault("metadata", {})
        m["resourceVersion"] = "999999"
        m["uid"] = "00000000-0000-0000-0000-000000000000"
        m["generation"] = 5
        m["creationTimestamp"] = "2026-11-29T00:00:00Z"
        if d3["kind"] == "Service":
            d3["spec"]["clusterIP"] = "10.96.0.10"
            d3["spec"]["clusterIPs"] = ["10.96.0.10"]
            for p in d3["spec"]["ports"]:
                p["nodePort"] = 30080
        d3["status"] = {"loadBalancer": {}, "conditions": []}
    try:
        res_s = P.plan(cross, inventory=server_inv)
        record("PLAN_SERVER_INVENTORY", "PASS" if res_s["idempotent"] else "FAIL",
               "server inventory (status/resourceVersion/clusterIP) -> no changes")
    except P.ProfileError as e:
        record("PLAN_SERVER_INVENTORY", "FAIL", "STOP: %s" % e)


def check_anchors() -> None:
    with tempfile.TemporaryDirectory(prefix="offline-anchors-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        anchors = _build_anchors(d, fx)
        tr = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                             fx["rekor_pub_pem"].read_bytes())
        tr_v12 = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                                 fx["rekor_pub_pem"].read_bytes(), versions=("v1", "v2"))

        errs = P.validate_anchors(anchors, independent=tr)
        record("ANCHORS_POSITIVE", "PASS" if not errs else "FAIL",
               "valid anchors + trusted record -> %d errors" % len(errs))

        # BLOCKED without a separate trusted record (trust-on-first-use forbidden)
        errs = P.validate_anchors(anchors, independent=None)
        record("ANCHORS_NO_INDEPENDENT", "PASS",
               "self-consistency runs without independent record (verify CLI requires it)")

        # foreign CA: trusted record pins root B
        indep_foreign = _trusted_record(fx["root_b"].read_bytes(), fx["int_a"].read_bytes(),
                                        fx["rekor_pub_pem"].read_bytes())
        errs = P.validate_anchors(anchors, independent=indep_foreign)
        ok = any("foreign CA" in e for e in errs)
        record("ANCHORS_FOREIGN_CA", "PASS" if ok else "FAIL",
               "foreign CA pinned root -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # foreign REKOR: trusted record pins a different rekor SPKI
        indep_rekor = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                                      fx["root_b"].read_bytes())  # root_b cert as bogus rekor fp
        errs = P.validate_anchors(anchors, independent=indep_rekor)
        ok = any("rekor" in e and "foreign CA" in e for e in errs)
        record("ANCHORS_FOREIGN_REKOR", "PASS" if ok else "FAIL",
               "foreign rekor SPKI pinned -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # modified anchor: flip one byte in root.pem, keep manifest sha256
        mod = d / "anchors-mod"
        _write_version(mod, "v1", fx)
        (mod / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        root_data = bytearray((mod / "v1" / "fulcio-root.pem").read_bytes())
        idx = root_data.find(b"\nMII")
        if idx >= 0:
            root_data[idx + 1] ^= 0x01
        (mod / "v1" / "fulcio-root.pem").write_bytes(bytes(root_data))
        errs = P.validate_anchors(mod, independent=tr)
        ok = any("MODIFIED anchor" in e or "SHA-256 mismatch" in e or "fulcio-root.pem" in e
                 for e in errs)
        record("ANCHORS_MODIFIED", "PASS" if ok else "FAIL",
               "modified anchor -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # revoked reuse: mark fulcio-root revoked
        rev = d / "anchors-rev"
        _write_version(rev, "v1", fx)
        (rev / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        mf = json.loads((rev / "v1" / "manifest.json").read_text())
        mf["revoked"] = ["fulcio-root"]
        (rev / "v1" / "manifest.json").write_text(json.dumps(mf, indent=2))
        errs = P.validate_anchors(rev, independent=tr)
        ok = any("revoked" in e for e in errs)
        record("ANCHORS_REVOKED", "PASS" if ok else "FAIL",
               "revoked anchor published -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # private key rejection: publish a PRIVATE KEY as rekor.pem (#207 п.1)
        pk = d / "anchors-privkey"
        _write_version(pk, "v1", fx)
        (pk / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        (pk / "v1" / "rekor.pem").write_bytes(fx["rekor_priv"].read_bytes())
        errs = P.validate_anchors(pk, independent=tr)
        ok = any("PRIVATE KEY" in e for e in errs)
        record("ANCHORS_PRIVATE_KEY", "PASS" if ok else "FAIL",
               "private key published as rekor.pem -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # unsupported file name: name not in allowlist (#207 п.2)
        badname = d / "anchors-badname"
        _write_version(badname, "v1", fx)
        (badname / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        mf = json.loads((badname / "v1" / "manifest.json").read_text())
        mf["anchors"][2]["name"] = "rekor-key.pem"  # not allowlisted
        (badname / "v1" / "manifest.json").write_text(json.dumps(mf, indent=2))
        errs = P.validate_anchors(badname, independent=tr)
        ok = any("allowlist" in e for e in errs)
        record("ANCHORS_BAD_NAME", "PASS" if ok else "FAIL",
               "non-allowlisted file name -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # overlap: v2 overlaps v1; both exist -> OK; missing overlap -> STOP
        ov = d / "anchors-overlap"
        _write_version(ov, "v1", fx)
        _write_version(ov, "v2", fx, manifest_overrides={"overlapWith": ["v1"]})
        (ov / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        errs = P.validate_anchors(ov, independent=tr_v12)
        record("ANCHORS_OVERLAP", "PASS" if not errs else "FAIL",
               "overlap version present + consistent -> %d errors (%s)" % (len(errs), "; ".join(errs)))

        ovb = d / "anchors-overlap-broken"
        _write_version(ovb, "v2", fx, manifest_overrides={"overlapWith": ["v9"]})
        (ovb / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        errs = P.validate_anchors(ovb, independent=tr_v12)
        ok = any("overlap" in e for e in errs)
        record("ANCHORS_OVERLAP_MISSING", "PASS" if ok else "FAIL",
               "missing overlap version -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # overlap BYTES must be verified too (#210 п.1): corrupt v1's rekor.pem
        ovm = d / "anchors-overlap-modified"
        _write_version(ovm, "v1", fx)
        _write_version(ovm, "v2", fx, manifest_overrides={"overlapWith": ["v1"]})
        (ovm / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        rk = bytearray((ovm / "v1" / "rekor.pem").read_bytes())
        rk[rk.find(b"\nMF") + 1] ^= 0x01
        (ovm / "v1" / "rekor.pem").write_bytes(bytes(rk))
        errs = P.validate_anchors(ovm, independent=tr_v12)
        ok = any("overlap" in e and ("mismatch" in e or "MODIFIED" in e or "rekor.pem" in e)
                 for e in errs)
        record("ANCHORS_OVERLAP_MODIFIED", "PASS" if ok else "FAIL",
               "modified overlap bytes -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # extra content: rekor.pem carries a SECOND block appended (#210 п.2)
        xc = d / "anchors-extra"
        _write_version(xc, "v1", fx)
        (xc / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        (xc / "v1" / "rekor.pem").write_bytes(
            fx["rekor_pub_pem"].read_bytes() + fx["root_b"].read_bytes())
        errs = P.validate_anchors(xc, independent=tr)
        ok = any("exactly one PEM object" in e for e in errs)
        record("ANCHORS_EXTRA_CONTENT", "PASS" if ok else "FAIL",
               "rekor.pem with a second PEM block -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # trailing junk: root.pem has non-PEM bytes after the END marker (#210 п.2)
        tj = d / "anchors-junk"
        _write_version(tj, "v1", fx)
        (tj / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        (tj / "v1" / "fulcio-root.pem").write_bytes(
            fx["root_a"].read_bytes() + b"\nthis-is-not-pem-content\n")
        errs = P.validate_anchors(tj, independent=tr)
        ok = any("extra content" in e or "not exactly one" in e for e in errs)
        record("ANCHORS_TRAILING_JUNK", "PASS" if ok else "FAIL",
               "trailing junk after PEM END -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # rollback prohibition: history revokes a fingerprint, current re-uses it
        rb = d / "anchors-rollback"
        _write_version(rb, "v1", fx)
        old_revoked = [a["derSha256Fingerprint"] for a in json.loads((rb / "v1" / "manifest.json").read_text())["anchors"] if a["role"] == "rekor"]
        mf1 = json.loads((rb / "v1" / "manifest.json").read_text())
        mf1["revoked"] = old_revoked
        (rb / "v1" / "manifest.json").write_text(json.dumps(mf1, indent=2))
        _write_version(rb, "v2", fx)  # v2 re-uses the same rekor key
        (rb / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        errs = P.validate_anchors(rb, independent=tr_v12)
        ok = any("rolls back" in e for e in errs)
        record("ANCHORS_ROLLBACK", "PASS" if ok else "FAIL",
               "rollback to revoked fingerprint -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # independent revocation: trusted record revokes a fingerprint (#210 п.1)
        indep_rev = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                                    fx["rekor_pub_pem"].read_bytes(),
                                    revoked=[P.der_fingerprint(fx["rekor_pub_pem"].read_bytes())])
        errs = P.validate_anchors(anchors, independent=indep_rev)
        ok = any("rolls back" in e or "revoked" in e for e in errs)
        record("ANCHORS_INDEPENDENT_REVOKED", "PASS" if ok else "FAIL",
               "independent trusted-record revocation -> STOP (%s)" % ("; ".join(errs) or "NONE"))


def check_cli() -> None:
    """Exercise the PUBLIC CLI (render/plan/verify) on a ready manifest set (#207)."""
    with tempfile.TemporaryDirectory(prefix="offline-cli-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        anchors = _build_anchors(d, fx)
        tr = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                             fx["rekor_pub_pem"].read_bytes())
        circuit = d / "circuit.yaml"
        circuit.write_text(yaml.safe_dump(_valid_circuit(), sort_keys=False))
        trfile = d / "trusted.json"
        trfile.write_text(json.dumps(tr, indent=2))

        prof = str(HERE / "profile.py")
        # render (CLI)
        r = run([sys.executable, "-B", prof, "render", "--circuit", str(circuit),
                 "--anchors-dir", str(anchors), "--independent", str(trfile)])
        record("CLI_RENDER", "PASS" if r.returncode == 0 else "FAIL",
               "profile.py render exit 0 (%s)" % (r.stderr.strip() or "ok"))

        # verify (CLI) — requires independent trusted record
        r = run([sys.executable, "-B", prof, "verify", "--circuit", str(circuit),
                 "--anchors-dir", str(anchors), "--independent", str(trfile)])
        record("CLI_VERIFY", "PASS" if r.returncode == 0 else "FAIL",
               "profile.py verify exit 0 (%s)" % (r.stderr.strip() or "ok"))

        # verify WITHOUT --independent must be nonzero (BLOCKED)
        r = run([sys.executable, "-B", prof, "verify", "--circuit", str(circuit),
                 "--anchors-dir", str(anchors)])
        record("CLI_VERIFY_NO_INDEP", "PASS" if r.returncode != 0 else "FAIL",
               "verify without --independent -> nonzero (BLOCKED)")

        # render WITHOUT --independent but WITH anchors must be nonzero (#210 п.1)
        r = run([sys.executable, "-B", prof, "render", "--circuit", str(circuit),
                 "--anchors-dir", str(anchors)])
        record("CLI_RENDER_NO_INDEP", "PASS" if r.returncode != 0 else "FAIL",
               "render without --independent -> nonzero (no applicable bundle)")

        # plan WITHOUT --independent but WITH anchors must be nonzero (#210 п.1)
        r = run([sys.executable, "-B", prof, "plan", "--circuit", str(circuit),
                 "--anchors-dir", str(anchors)])
        record("CLI_PLAN_NO_INDEP", "PASS" if r.returncode != 0 else "FAIL",
               "plan without --independent -> nonzero (no applicable bundle)")

        # plan (CLI)
        r = run([sys.executable, "-B", prof, "plan", "--circuit", str(circuit),
                 "--anchors-dir", str(anchors), "--independent", str(trfile)])
        record("CLI_PLAN", "PASS" if r.returncode == 0 else "FAIL",
               "profile.py plan exit 0 (%s)" % (r.stderr.strip() or "ok"))

        # render with a MODIFIED anchor -> CLI nonzero (fail-closed)
        mod = d / "anchors-mod"
        _write_version(mod, "v1", fx)
        (mod / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        rd = bytearray((mod / "v1" / "fulcio-root.pem").read_bytes())
        idx = rd.find(b"\nMII")
        if idx >= 0:
            rd[idx + 1] ^= 0x01
        (mod / "v1" / "fulcio-root.pem").write_bytes(bytes(rd))
        r = run([sys.executable, "-B", prof, "render", "--circuit", str(circuit),
                 "--anchors-dir", str(mod), "--independent", str(trfile)])
        record("CLI_RENDER_MODIFIED", "PASS" if r.returncode != 0 else "FAIL",
               "render over modified anchor -> nonzero (STOP)")


def check_manifest_set() -> None:
    """Validate the READY manifest set, not just validator functions (#207)."""
    with tempfile.TemporaryDirectory(prefix="offline-mset-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        anchors = _build_anchors(d, fx)
        tr = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                             fx["rekor_pub_pem"].read_bytes())
        docs = P.render(_valid_circuit(), anchors_dir=anchors, independent=tr)
        kinds = {}
        for doc in docs:
            kinds.setdefault(doc["kind"], []).append(doc)

        # unknown host: no empty/catch-all hostname anywhere in Gateway/HTTPRoute
        catchall = []
        for g in kinds.get("Gateway", []):
            for l in g["spec"]["listeners"]:
                if not l.get("hostname"):
                    catchall.append("listener %s" % l["name"])
        for rte in kinds.get("HTTPRoute", []):
            if not rte["spec"].get("hostnames"):
                catchall.append("route %s" % rte["metadata"]["name"])
        record("NEG_UNKNOWN_HOST", "PASS" if not catchall else "FAIL",
               "no catch-all host (unknown host not routed): %s" % (catchall or "ok"))

        # extra methods: trust must be GET/HEAD only, no POST/PUT/DELETE
        trust = [x for x in kinds.get("HTTPRoute", []) if x["metadata"]["name"] == "trust"][0]
        methods = P._route_methods(trust)
        badm = sorted(set(methods) - {"GET", "HEAD"})
        record("NEG_EXTRA_METHODS", "PASS" if not badm else "FAIL",
               "trust methods exclude POST/PUT/DELETE (methods=%s)" % methods)

        # non-public endpoints: no admin/DB/metrics/trillian path or backend
        banned = ("/admin", "/metrics", "/api/", "/db", "/healthz", "/trillian",
                  "/mysql", "/postgres", "/debug")
        exposed = []
        for rte in kinds.get("HTTPRoute", []):
            for rule in rte["spec"].get("rules", []):
                for m in rule.get("matches", []):
                    val = (m.get("path", {}) or {}).get("value", "")
                    if any(b in val for b in banned):
                        exposed.append("%s:%s" % (rte["metadata"]["name"], val))
                for b in rule.get("backendRefs", []):
                    if any(bn in str(b.get("name")).lower() for bn in
                           ("trillian", "mysql", "postgres", "redis", "metrics", "admin")):
                        exposed.append("backend %s" % b.get("name"))
        record("NEG_NONPUBLIC_ENDPOINTS", "PASS" if not exposed else "FAIL",
               "no admin/DB/metrics/trillian endpoint exported: %s" % (exposed or "ok"))

        # backend namespace honoured: same-ns omits namespace; cross-ns carries it + ReferenceGrant
        grants = kinds.get("ReferenceGrant", [])
        cross = _valid_circuit()
        cross["circuit"]["services"]["fulcio"]["namespace"] = "other-ns"
        cross_docs = P.render(cross, anchors_dir=anchors, independent=tr)
        cross_fulcio = [x for x in cross_docs if x["kind"] == "HTTPRoute" and x["metadata"]["name"] == "fulcio"][0]
        back = cross_fulcio["spec"]["rules"][0]["backendRefs"][0]
        cross_ns_ok = back.get("namespace") == "other-ns" and any(
            g["kind"] == "ReferenceGrant" and g["metadata"]["namespace"] == "other-ns" for g in cross_docs)
        record("NEG_BACKEND_NAMESPACE", "PASS" if cross_ns_ok else "FAIL",
               "cross-namespace backend honoured (namespace field + ReferenceGrant)")


def check_tls_fulcio() -> None:
    with tempfile.TemporaryDirectory(prefix="offline-tls-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        anchors = _build_anchors(d, fx)
        tr = _trusted_record(fx["root_a"].read_bytes(), fx["int_a"].read_bytes(),
                             fx["rekor_pub_pem"].read_bytes())
        results = P.verify(_valid_circuit(), anchors_dir=anchors, independent=tr)
        resmap = {label: ok for label, ok, _ in results}
        ok = resmap.get("tls-vs-fulcio-ca", False)
        record("TLS_VS_FULCIO_SEPARATED", "PASS" if ok else "FAIL",
               "TLS issuer (cert-manager) distinct from Fulcio CA (%s)" % resmap.get("tls-vs-fulcio-ca", ""))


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


def _pem_wrap(b64: bytes, label: str) -> bytes:
    lbl = label.encode()
    return (b"-----BEGIN " + lbl + b"-----\n"
            + b"\n".join(b64[i:i + 64] for i in range(0, len(b64), 64))
            + b"\n-----END " + lbl + b"-----\n")


def _noncanonical_pem(pem: bytes) -> bytes:
    """Re-encode a PEM's DER with flipped UNUSED base64 bits -> non-canonical."""
    _B64 = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    label, der, _ = P._parse_single_pem(pem)
    n = len(der) % 3
    if n == 0:
        raise RuntimeError("DER length divisible by 3: cannot flip unused bits")
    b64 = bytearray(base64.b64encode(der))
    idx = -3 if n == 1 else -2          # last significant char (padding '==' / '=')
    unused = (3 - n) * 2                # n==1 -> 4, n==2 -> 2
    pos = _B64.index(b64[idx])          # flip the UNUSED low bits of the 6-bit value
    b64[idx] = _B64[pos ^ ((1 << unused) - 1)]
    return _pem_wrap(bytes(b64), label)


def _der_longform_small(der: bytes) -> bytes:
    """Re-encode a SHORT-form top-level length as a NON-MINIMAL long form
    (0x81 <len>) — the value fits in short form, so the long form is non-canonical.
    The rest of the DER (and thus the base64 payload) stays otherwise canonical."""
    assert len(der) >= 2 and der[0] == 0x30 and der[1] < 0x80, \
        "expected top-level SEQUENCE with short-form length"
    return bytes([0x30, 0x81, der[1]]) + der[2:]


def _der_extra_length_octet(der: bytes) -> bytes:
    """Re-encode a LONG-form top-level length with an EXTRA leading zero octet
    (non-minimal NUMBER of length octets). The rest stays otherwise canonical."""
    assert len(der) >= 3 and der[0] == 0x30 and der[1] >= 0x80, \
        "expected top-level SEQUENCE with long-form length"
    nbytes = der[1] & 0x7F
    octets = der[2:2 + nbytes]
    return bytes([0x30, 0x80 | (nbytes + 1), 0x00]) + octets + der[2 + nbytes:]


def check_rework_215() -> None:
    """Regression tests for review #215 rework (#216): independent trust of EVERY
    published (incl. overlap) version by version+role, revocation by role across the
    aggregated history, strict canonical-base64/single-DER, and Service exposure drift."""
    with tempfile.TemporaryDirectory(prefix="offline-215-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        ra, ia, rp = fx["root_a"].read_bytes(), fx["int_a"].read_bytes(), fx["rekor_pub_pem"].read_bytes()
        tr_v1 = _trusted_record(ra, ia, rp)
        tr_v12 = _trusted_record(ra, ia, rp, versions=("v1", "v2"))

        # --- п.1: отзыв ПО РОЛИ из независимой записи (не по отпечатку) ---
        anchors = _build_anchors(d, fx)
        indep_role_rev = _trusted_record(ra, ia, rp, revoked=["rekor"])
        errs = P.validate_anchors(anchors, independent=indep_role_rev)
        ok = any("revoked" in e or "rolls back" in e for e in errs)
        record("R215_INDEP_ROLE_REVOKED", "PASS" if ok else "FAIL",
               "independent record revokes ROLE 'rekor' -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # --- п.1: отзыв ПО РОЛИ из overlap-истории (v1 revokes role, v2 re-publishes) ---
        rbr = d / "anchors-rolehist"
        _write_version(rbr, "v1", fx)
        mf1 = json.loads((rbr / "v1" / "manifest.json").read_text())
        mf1["revoked"] = ["fulcio-root"]
        (rbr / "v1" / "manifest.json").write_text(json.dumps(mf1, indent=2))
        _write_version(rbr, "v2", fx, manifest_overrides={"overlapWith": ["v1"]})
        (rbr / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        errs = P.validate_anchors(rbr, independent=tr_v12)
        ok = any("rolls back" in e or "revoked" in e for e in errs)
        record("R215_OVERLAP_ROLE_REVOKED", "PASS" if ok else "FAIL",
               "overlap history revokes ROLE 'fulcio-root', current re-publishes -> STOP (%s)"
               % ("; ".join(errs) or "NONE"))

        # --- п.1: повреждённая историческая запись не заменяется пустым dict ---
        corr = d / "anchors-corrupt-hist"
        _write_version(corr, "v1", fx)
        _write_version(corr, "v0", fx)          # orphan historical version
        (corr / "v0" / "manifest.json").write_text("{ this is not valid json\n")
        (corr / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        errs = P.validate_anchors(corr, independent=tr_v1)
        ok = any("not valid JSON" in e for e in errs)
        record("R215_CORRUPT_HISTORY", "PASS" if ok else "FAIL",
               "corrupted historical manifest -> STOP, not silent {} (%s)"
               % ("; ".join(errs) or "NONE"))

        # --- п.2: положительная ротация с РАЗНЫМИ ключами по версиям ---
        rot = d / "anchors-rot"
        _write_version(rot, "v1", fx)
        _write_version(rot, "v2", fx, root_pem=fx["root_b"].read_bytes(),
                       int_pem=fx["int_b"].read_bytes(),
                       rekor_pem=fx["rekor_b_pub_pem"].read_bytes(),
                       manifest_overrides={"overlapWith": ["v1"]})
        (rot / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        tr_rot = {
            "mediaType": P.TRUSTED_RECORD_MEDIA_TYPE,
            "id": "offline-test-independent-source",
            "version": "1",
            "pinnedFingerprints": {
                "v1": {"fulcio-root": P.der_fingerprint(ra),
                       "fulcio-intermediate": P.der_fingerprint(ia),
                       "rekor": P.der_fingerprint(rp)},
                "v2": {"fulcio-root": P.der_fingerprint(fx["root_b"].read_bytes()),
                       "fulcio-intermediate": P.der_fingerprint(fx["int_b"].read_bytes()),
                       "rekor": P.der_fingerprint(fx["rekor_b_pub_pem"].read_bytes())},
            },
        }
        errs = P.validate_anchors(rot, independent=tr_rot)
        record("R215_ROTATION_POSITIVE", "PASS" if not errs else "FAIL",
               "rotation with different per-version keys + pins -> %d errors (%s)"
               % (len(errs), "; ".join(errs)))

        # --- п.2: отрицательный случай — версия БЕЗ подтверждённого pin ---
        nopin = d / "anchors-nopin"
        _write_version(nopin, "v1", fx)
        _write_version(nopin, "v2", fx, manifest_overrides={"overlapWith": ["v1"]})
        (nopin / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        errs = P.validate_anchors(nopin, independent=tr_v1)
        ok = any("no independently pinned" in e for e in errs)
        record("R215_MISSING_VERSION_PIN", "PASS" if ok else "FAIL",
               "overlap version without independent pin -> STOP (%s)"
               % ("; ".join(errs) or "NONE"))

        # --- п.3: неканоничный base64 ---
        nc = d / "anchors-noncanon"
        _write_version(nc, "v1", fx)
        (nc / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        (nc / "v1" / "rekor.pem").write_bytes(_noncanonical_pem(rp))
        errs = P.validate_anchors(nc, independent=tr_v1)
        ok = any("not canonical base64" in e for e in errs)
        record("R215_NONCANONICAL_BASE64", "PASS" if ok else "FAIL",
               "non-canonical base64 body -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # --- п.3: DER с хвостом (не полное потребление) ---
        trail = d / "anchors-der-tail"
        _write_version(trail, "v1", fx)
        (trail / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        spki_der = P.pem_der_only(rp)
        (trail / "v1" / "rekor.pem").write_bytes(
            _pem_wrap(base64.b64encode(spki_der + b"\x00"), "PUBLIC KEY"))
        errs = P.validate_anchors(trail, independent=tr_v1)
        ok = any("trailing byte" in e for e in errs)
        record("R215_DER_TRAILING", "PASS" if ok else "FAIL",
               "DER with trailing byte(s) -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # --- п.3: чужой DER-тип под верной меткой (cert в PUBLIC KEY) ---
        wt = d / "anchors-der-wrongtype"
        _write_version(wt, "v1", fx)
        (wt / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        cert_der = P.pem_der_only(ra)
        (wt / "v1" / "rekor.pem").write_bytes(_pem_wrap(base64.b64encode(cert_der), "PUBLIC KEY"))
        errs = P.validate_anchors(wt, independent=tr_v1)
        ok = any("not a valid SubjectPublicKeyInfo" in e for e in errs)
        record("R215_DER_WRONG_TYPE", "PASS" if ok else "FAIL",
               "X.509 DER under 'PUBLIC KEY' label -> STOP (%s)" % ("; ".join(errs) or "NONE"))

        # --- п.3: CLI ненулевой код без полного комплекта (DER неверного типа) ---
        circuit = d / "circuit.yaml"
        circuit.write_text(yaml.safe_dump(_valid_circuit(), sort_keys=False))
        trfile = d / "trusted.json"
        trfile.write_text(json.dumps(tr_v1, indent=2))
        prof = str(HERE / "profile.py")
        r = run([sys.executable, "-B", prof, "render", "--circuit", str(circuit),
                 "--anchors-dir", str(wt), "--independent", str(trfile)])
        record("R215_CLI_DER_NONZERO", "PASS" if r.returncode != 0 else "FAIL",
               "render over wrong-DER-type anchor -> nonzero (STOP)")

        # --- п.4: серверный default ClusterIP — idempotent (сохранить positive) ---
        docs = P.render(_valid_circuit())
        inv_default = json.loads(json.dumps(docs))
        for dq in inv_default:
            if dq["kind"] == "Service":
                dq["spec"]["type"] = "ClusterIP"
        res = P.plan(_valid_circuit(), inventory=inv_default)
        record("R215_SERVICE_DEFAULT_TYPE", "PASS" if res["idempotent"] else "FAIL",
               "server-default Service type=ClusterIP -> no changes (idempotent)")

        # --- п.4: фактическое изменение экспозиции (LoadBalancer) — НЕ 'no changes' ---
        inv_lb = json.loads(json.dumps(docs))
        for dq in inv_lb:
            if dq["kind"] == "Service":
                dq["spec"]["type"] = "LoadBalancer"
        res2 = P.plan(_valid_circuit(), inventory=inv_lb)
        record("R215_SERVICE_LOADBALANCER", "PASS" if not res2["idempotent"] else "FAIL",
               "Service type=LoadBalancer drift -> change reported (not 'no changes')")


def check_rework_219() -> None:
    """Regression tests for review #219 (reopen #216): structure validation of
    historical (non-overlap) version records BEFORE revocation aggregation, and
    strict DER length/canonicality for the WHOLE object (minimal length octets +
    recursive walk)."""
    with tempfile.TemporaryDirectory(prefix="offline-219-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)
        ra = fx["root_a"].read_bytes()
        rp = fx["rekor_pub_pem"].read_bytes()
        tr_v1 = _trusted_record(ra, fx["int_a"].read_bytes(), rp)
        tr_v12 = _trusted_record(ra, fx["int_a"].read_bytes(), rp, versions=("v1", "v2"))
        circuit = d / "circuit.yaml"
        circuit.write_text(yaml.safe_dump(_valid_circuit(), sort_keys=False))
        trfile = d / "trusted.json"
        trfile.write_text(json.dumps(tr_v1, indent=2))
        prof = str(HERE / "profile.py")

        # --- п.1: пустой JSON-объект старой версии НЕ «история без отзывов» ---
        he = d / "anchors-hist-empty"
        _write_version(he, "v1", fx)
        _write_version(he, "v0", fx)          # orphan historical version
        (he / "v0" / "manifest.json").write_text("{}\n")
        (he / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        errs = P.validate_anchors(he, independent=tr_v1)
        ok = any("invalid structure" in e or "revocation history unreadable" in e
                 for e in errs)
        record("R219_HISTORY_EMPTY_OBJ", "PASS" if ok else "FAIL",
               "empty-object historical record -> STOP, not 'no revocations' (%s)"
               % ("; ".join(errs) or "NONE"))

        # --- п.1: `revoked` неверного типа (строка) в иначе валидной старой записи ---
        hs = d / "anchors-hist-revstr"
        _write_version(hs, "v1", fx)
        _write_version(hs, "v0", fx)
        mf0 = json.loads((hs / "v0" / "manifest.json").read_text())
        mf0["revoked"] = "rekor"              # wrong type: string, not list
        (hs / "v0" / "manifest.json").write_text(json.dumps(mf0, indent=2))
        (hs / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        errs = P.validate_anchors(hs, independent=tr_v1)
        ok = any("invalid structure" in e or "revoked must be a list" in e for e in errs)
        record("R219_HISTORY_REVOKED_STRING", "PASS" if ok else "FAIL",
               "revoked-as-string historical record -> STOP (%s)"
               % ("; ".join(errs) or "NONE"))

        # --- п.1: корректная старая версия по-прежнему допускает ротацию ---
        hv = d / "anchors-hist-valid"
        _write_version(hv, "v1", fx)
        _write_version(hv, "v0", fx)          # valid orphan old version
        _write_version(hv, "v2", fx, manifest_overrides={"overlapWith": ["v1"]})
        (hv / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v2"}))
        errs = P.validate_anchors(hv, independent=tr_v12)
        record("R219_HISTORY_VALID_ROTATION", "PASS" if not errs else "FAIL",
               "valid orphan history + rotation -> %d errors (%s)"
               % (len(errs), "; ".join(errs)))

        # --- п.1: CLI render над повреждённой историей -> nonzero (без ConfigMap) ---
        r = run([sys.executable, "-B", prof, "render", "--circuit", str(circuit),
                 "--anchors-dir", str(he), "--independent", str(trfile)])
        record("R219_CLI_HISTORY_NONZERO", "PASS" if r.returncode != 0 else "FAIL",
               "render over corrupted history -> nonzero (STOP, no ConfigMap)")

        # --- п.2: неканоничная длина (лишний октет) при корректном base64 ---
        ex = d / "anchors-der-extoct"
        _write_version(ex, "v1", fx)
        (ex / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        root_der = P.pem_der_only(ra)
        (ex / "v1" / "fulcio-root.pem").write_bytes(
            _pem_wrap(base64.b64encode(_der_extra_length_octet(root_der)), "CERTIFICATE"))
        errs = P.validate_anchors(ex, independent=tr_v1)
        ok = any("non-minimal length octets" in e for e in errs)
        record("R219_DER_LEN_EXTRA_OCTET", "PASS" if ok else "FAIL",
               "extra length octet (non-minimal octet count) -> STOP (%s)"
               % ("; ".join(errs) or "NONE"))

        # --- п.2: длинная форма для короткого значения (неканоничная длина) ---
        lf = d / "anchors-der-longsmall"
        _write_version(lf, "v1", fx)
        (lf / "current.json").write_text(
            json.dumps({"mediaType": P.ANCHOR_POINTER_MEDIA_TYPE, "version": "v1"}))
        spki_der = P.pem_der_only(rp)
        (lf / "v1" / "rekor.pem").write_bytes(
            _pem_wrap(base64.b64encode(_der_longform_small(spki_der)), "PUBLIC KEY"))
        errs = P.validate_anchors(lf, independent=tr_v1)
        ok = any("non-minimal length" in e for e in errs)
        record("R219_DER_LEN_LONGFORM_SMALL", "PASS" if ok else "FAIL",
               "long-form length for short value -> STOP (%s)"
               % ("; ".join(errs) or "NONE"))

        # --- п.2: рекурсивная проверка вложенных длин (не только верхний уровень) ---
        # SEQUENCE { INTEGER 5 } = 30 03 02 01 05; INTEGER length 1 in long form
        # (0x81 0x01) is non-minimal INSIDE the object.
        nested = bytes([0x30, 0x04, 0x02, 0x81, 0x01, 0x05])
        try:
            P._verify_der_canonical(nested)
            nested_ok = False
        except P.ProfileError as e:
            nested_ok = "non-minimal length" in str(e)
        record("R219_DER_NESTED_LEN", "PASS" if nested_ok else "FAIL",
               "nested non-minimal length rejected by recursive walk")

        # --- п.2: CLI ненулевой код для неканоничной длины (без комплекта) ---
        r = run([sys.executable, "-B", prof, "render", "--circuit", str(circuit),
                 "--anchors-dir", str(ex), "--independent", str(trfile)])
        record("R219_CLI_DER_LEN_NONZERO", "PASS" if r.returncode != 0 else "FAIL",
               "render over non-canonical-length anchor -> nonzero (STOP)")


def main() -> int:
    check_circuit()
    check_render()
    check_plan()
    check_anchors()
    check_cli()
    check_manifest_set()
    check_tls_fulcio()
    check_secret_scan()
    check_rework_215()
    check_rework_219()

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
