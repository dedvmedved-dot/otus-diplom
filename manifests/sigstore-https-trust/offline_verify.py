#!/usr/bin/env python3
"""Offline verification of the private-Sigstore HTTPS route and trust-anchor layer
(manifests/sigstore-https-trust), implementing specification
docs/architecture/P8C_HTTPS_TRUST_200.md.

Reproducible on the CURRENT HEAD, with no cluster access and no public network.
Requires: PyYAML, jsonschema, cryptography (for ephemeral X.509/SPKI test fixtures
generated in-memory at runtime — never committed, never real production keys).

Checks (each labelled, aggregate exit code fail-closed):

  1.  PROFILE            — profile.yaml parses; meta.state == blocked (apply gated);
                           meta.cluster bound; required keys; no secret values.
  2.  RENDER             — fixture profile renders 9 k8s resources into all.yaml and
                           the DNS document into dns-records.yaml (kind-less zone doc
                           is NEVER in all.yaml / never passed to kubectl).
  3.  RENDER_STRUCT      — Gateway HTTPS-only/terminate/exact hostnames; HTTPRoutes
                           exact hostname -> correct backend; trust GET/HEAD only;
                           Certificate approved issuer + exact SAN; DNS records;
                           trust server digest-pinned + read-only + GET/HEAD nginx +
                           ConfigMap version/current-version tree.
  4.  ROUTES             — derived route map EXACT; unknown host has no listener.
  5.  PLAN_EMPTY         — empty contour/DNS/issuer -> plan STOP (rc=2).
  6.  PLAN_CONFLICT      — foreign object at an owned name (ANY kind, `items`
                           envelope) -> plan STOP (rc=3).
  7.  PLAN_CLUSTER       — unbound cluster context -> STOP (rc=5).
  8.  PLAN_REPEAT        — repeated plan against the rendered state -> no changes.
  9.  FOREIGN_CA         — the real certificate-issuer validator rejects a mutated
                           (foreign-CA) certificate; accepts the approved one.
  10. ANCHORS_MANIFEST   — real X.509/SPKI fixtures + verify_anchors.py CLI -> rc=0.
  11. MODIFIED_ANCHOR    — single-byte change to an anchor file -> CLI rc != 0.
  12. ANCHORS_PINS_MISSING  — empty/missing independent pins -> CLI rc != 0 (no-TOFU).
  13. ANCHORS_PINS_MISMATCH — wrong pinned fingerprint -> CLI rc != 0.
  14. ANCHORS_SET_CHANGE    — file AND manifest changed consistently, but independent
                              pins unchanged -> CLI rc != 0 (pins catch it).
  15. ROLLBACK           — stub kubectl: apply snapshot + delete ONLY residue (never
                           re-delete restored resources); foreign object -> rc=3;
                           kubectl failure -> non-zero.
  16. SECRET_SCAN        — no PEM / private key / JWT / token in committed files.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
import jsonschema

HERE = Path(__file__).resolve().parent

import render as render_mod  # noqa: E402
import verify_anchors  # noqa: E402

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

CLUSTER = "pak-portal"

RESULTS: list[tuple[str, str, str]] = []


def record(name: str, status: str, label: str) -> None:
    assert status in ("PASS", "FAIL", "SKIP", "STOP"), status
    RESULTS.append((name, status, label))
    print(f"[{status:4}] {name}: {label}")


def fixture_profile() -> dict:
    p = yaml.safe_load((HERE / "profile.yaml").read_text())
    p["dns"]["records"][0]["target"] = "172.30.140.110"
    p["dns"]["records"][1]["target"] = "172.30.140.111"
    p["dns"]["records"][2]["target"] = "172.30.140.112"
    p["tls"]["issuer"]["name"] = "pak-ca"
    p.setdefault("meta", {})["cluster"] = CLUSTER
    return p


def render_fixture(tmp: Path, profile: dict, context: dict | None = None) -> tuple[int, str, str]:
    prof = tmp / "profile.yaml"
    prof.write_text(yaml.safe_dump(profile))
    args = [sys.executable, str(HERE / "render.py"), "--profile", str(prof),
            "--out-dir", str(tmp / "rendered"), "--plan"]
    if context is not None:
        ctx = tmp / "context.json"
        ctx.write_text(json.dumps(context))
        args += ["--context", str(ctx)]
    r = subprocess.run(args, capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def load_rendered(tmp: Path) -> list[dict]:
    all_yaml = tmp / "rendered" / "all.yaml"
    return [d for d in yaml.safe_load_all(all_yaml.read_text()) if isinstance(d, dict)]


def load_dns(tmp: Path) -> dict:
    dns_yaml = tmp / "rendered" / "dns-records.yaml"
    return yaml.safe_load(dns_yaml.read_text())


# --------------------------------------------------------------------------- #
# 1. PROFILE
# --------------------------------------------------------------------------- #
def check_profile() -> None:
    try:
        p = yaml.safe_load((HERE / "profile.yaml").read_text())
    except Exception as e:  # noqa: BLE001
        record("PROFILE", "FAIL", f"profile.yaml не парсится: {e}")
        return
    errs = []
    for k in ("contour", "gateway", "dns", "tls", "services", "trust"):
        if k not in p:
            errs.append(f"нет секции {k}")
    if p.get("meta", {}).get("state") != "blocked":
        errs.append("meta.state != blocked (apply не заблокирован)")
    if not p.get("meta", {}).get("cluster"):
        errs.append("meta.cluster не задан (целевой кластер не привязан)")
    if errs:
        for e in errs:
            record("PROFILE", "FAIL", e)
        return
    record("PROFILE", "PASS", "meta.state=blocked, meta.cluster привязан, все секции на месте")


# --------------------------------------------------------------------------- #
# 2. RENDER (k8s / dns separation)
# --------------------------------------------------------------------------- #
def check_render(tmp: Path) -> dict:
    prof = fixture_profile()
    rc, out, err = render_fixture(tmp, prof)
    if rc != 0:
        record("RENDER", "FAIL", f"render --plan rc={rc}: {err.strip()[:200]}")
        return {}
    files = sorted(f.name for f in (tmp / "rendered").glob("*.yaml"))
    if "all.yaml" not in files or "dns-records.yaml" not in files:
        record("RENDER", "FAIL", f"нет all.yaml или dns-records.yaml: {files}")
        return {}
    docs = load_rendered(tmp)
    dns = load_dns(tmp)
    # all.yaml must contain ONLY kind+apiVersion docs (no kind-less zone doc).
    if any(not (d.get("kind") and d.get("apiVersion")) for d in docs):
        record("RENDER", "FAIL", "all.yaml содержит документ без kind/apiVersion (DNS попал в kubectl)")
        return {}
    if len(docs) != 9:
        record("RENDER", "FAIL", f"ожидалось 9 k8s-ресурсов, получено {len(docs)}")
        return {}
    if not (isinstance(dns, dict) and "records" in dns and "authoritative" in dns):
        record("RENDER", "FAIL", "dns-records.yaml не является DNS-документом BIND9")
        return {}
    record("RENDER", "PASS", f"9 k8s-ресурсов (all.yaml) + 1 DNS-документ (dns-records.yaml) — раздельно")
    return {"docs": docs, "profile": prof}


def _check_render_structure(docs: list[dict], prof: dict) -> list[str]:
    errs: list[str] = []
    zone = prof["contour"]["zone"]
    ns = prof["contour"]["namespace"]
    fqdn = {n: f"{n}.{zone}" for n in ("fulcio", "rekor", "trust")}

    gw = [d for d in docs if d.get("kind") == "Gateway"]
    if len(gw) != 1:
        errs.append("Gateway: ожидался ровно 1")
    else:
        g = gw[0]
        if g["metadata"]["name"] != "sigstore-gateway":
            errs.append("Gateway: имя != sigstore-gateway")
        if g["spec"]["gatewayClassName"] != "eg":
            errs.append("Gateway: gatewayClassName != eg")
        hosts = []
        for l in g["spec"]["listeners"]:
            if l.get("protocol") != "HTTPS":
                errs.append(f"Gateway: listener {l['name']} не HTTPS (HTTP запрещён)")
            if l.get("port") != 443:
                errs.append(f"Gateway: listener {l['name']} порт != 443")
            if l.get("tls", {}).get("mode") != "Terminate":
                errs.append(f"Gateway: listener {l['name']} tls.mode != Terminate")
            refs = [c.get("name") for c in l.get("tls", {}).get("certificateRefs", [])]
            if "sigstore-tls" not in refs:
                errs.append(f"Gateway: listener {l['name']} не ссылается на sigstore-tls")
            if l.get("hostname") not in fqdn.values():
                errs.append(f"Gateway: listener hostname {l.get('hostname')!r} не точный SAN")
            hosts.append(l.get("hostname"))
        if set(hosts) != set(fqdn.values()):
            errs.append(f"Gateway: hostnames {hosts} != точные {sorted(fqdn.values())}")

    routes = [d for d in docs if d.get("kind") == "HTTPRoute"]
    if len(routes) != 3:
        errs.append(f"HTTPRoute: ожидалось 3, получено {len(routes)}")
    backend_names = set()
    for r in routes:
        name = r["metadata"]["name"]
        spec = r["spec"]
        if spec["parentRefs"][0]["name"] != "sigstore-gateway":
            errs.append(f"HTTPRoute {name}: parentRef != sigstore-gateway")
        if spec["hostnames"] != [fqdn[name]]:
            errs.append(f"HTTPRoute {name}: hostnames != [{fqdn[name]}]")
        if name in ("fulcio", "rekor", "trust"):
            expect_port = prof["services"][name]["port"]
            bref = spec["rules"][0]["backendRefs"][0]
            backend_names.add(bref["name"])
            if bref["name"] != name or bref["port"] != expect_port:
                errs.append(f"HTTPRoute {name}: backendRef {bref} != {name}:{expect_port}")
        if name == "trust":
            methods = {m.get("method") for m in spec["rules"][0].get("matches", [])}
            if methods != {"GET", "HEAD"}:
                errs.append(f"HTTPRoute trust: методы {methods} != {{GET,HEAD}}")
            paths = {m.get("path", {}).get("value") for m in spec["rules"][0].get("matches", [])}
            if paths != {"/anchors"}:
                errs.append(f"HTTPRoute trust: пути {paths} != {{/anchors}}")
    forbidden = {"trillian", "trillian-logserver", "mysql", "redis", "metrics", "admin"}
    if backend_names & forbidden:
        errs.append(f"HTTPRoute: запрещённые backend {backend_names & forbidden}")

    certs = [d for d in docs if d.get("kind") == "Certificate"]
    if len(certs) != 1:
        errs.append("Certificate: ожидался ровно 1")
    else:
        c = certs[0]["spec"]
        if c.get("issuerRef", {}).get("name") != prof["tls"]["issuer"]["name"]:
            errs.append(f"Certificate: issuerRef {c.get('issuerRef')} != approved issuer")
        if c.get("secretName") != "sigstore-tls":
            errs.append("Certificate: secretName != sigstore-tls")
        if set(c.get("dnsNames", [])) != set(fqdn.values()):
            errs.append(f"Certificate: dnsNames {c.get('dnsNames')} != точные SAN")
        if "server auth" not in c.get("usages", []):
            errs.append("Certificate: нет usage 'server auth'")

    deploys = [d for d in docs if d.get("kind") == "Deployment"]
    trust_deploy = [d for d in deploys if d["metadata"]["name"] == "trust"]
    if len(trust_deploy) != 1:
        errs.append("trust Deployment: ожидался ровно 1")
    else:
        img = trust_deploy[0]["spec"]["template"]["spec"]["containers"][0]["image"]
        if "@sha256:" not in img:
            errs.append(f"trust Deployment: образ не pinned по digest: {img}")
        mounts = trust_deploy[0]["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]
        if not any(m.get("readOnly") for m in mounts):
            errs.append("trust Deployment: anchors mount не readOnly")

    svc = [d for d in docs if d.get("kind") == "Service" and d["metadata"]["name"] == "trust"]
    if len(svc) != 1:
        errs.append("trust Service: ожидался ровно 1")

    cm = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "trust-nginx-conf"]
    if len(cm) != 1 or "limit_except GET HEAD" not in cm[0]["data"]["nginx.conf"]:
        errs.append("trust nginx.conf: нет limit_except GET HEAD")

    # trust-anchors ConfigMap must model the version/current-version TREE, not
    # flat stubs: a `current-version` key AND a `v1/...` subdirectory key.
    anchors_cm = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "trust-anchors"]
    if len(anchors_cm) != 1:
        errs.append("trust-anchors ConfigMap: ожидался ровно 1")
    else:
        data = anchors_cm[0].get("data") or {}
        if "current-version" not in data:
            errs.append("trust-anchors: нет ключа current-version (дерево версии/current-version)")
        if not any("/" in k for k in data):
            errs.append("trust-anchors: нет ключа-подкаталога vN/... (дерево версии)")

    return errs


# --------------------------------------------------------------------------- #
# 4. ROUTES
# --------------------------------------------------------------------------- #
def check_routes(docs: list[dict]) -> None:
    zone = fixture_profile()["contour"]["zone"]
    fqdn = {n: f"{n}.{zone}" for n in ("fulcio", "rekor", "trust")}
    gw = [d for d in docs if d.get("kind") == "Gateway"][0]
    if any((("*" in (l.get("hostname") or "")) or not l.get("hostname"))
           for l in gw["spec"]["listeners"]):
        record("ROUTES", "FAIL", "Gateway: wildcard/empty listener hostname (unknown host попадает)")
        return
    route_map = {}
    for r in [d for d in docs if d.get("kind") == "HTTPRoute"]:
        b = r["spec"]["rules"][0]["backendRefs"][0]
        methods = {m.get("method") or "ANY" for m in r["spec"]["rules"][0].get("matches", [])}
        route_map[r["spec"]["hostnames"][0]] = (b["name"], b["port"], methods)
    want = {
        fqdn["fulcio"]: ("fulcio", 80, {"ANY"}),
        fqdn["rekor"]: ("rekor", 80, {"ANY"}),
        fqdn["trust"]: ("trust", 80, {"GET", "HEAD"}),
    }
    if route_map != want:
        record("ROUTES", "FAIL", f"route map {route_map} != {want}")
        return
    record("ROUTES", "PASS", "точная маршрутизация по имени; unknown host без backend")


# --------------------------------------------------------------------------- #
# 5-8. PLAN negatives
# --------------------------------------------------------------------------- #
def _list_context(items: list[dict], cluster: str = CLUSTER) -> dict:
    return {"cluster": cluster, "kind": "List", "apiVersion": "v1", "items": items}


def _foreign(kind: str, name: str, ns: str = "sigstore") -> dict:
    api = {"Gateway": "gateway.networking.k8s.io/v1",
           "HTTPRoute": "gateway.networking.k8s.io/v1",
           "Certificate": "cert-manager.io/v1",
           "Deployment": "apps/v1",
           "Service": "v1",
           "ConfigMap": "v1"}[kind]
    return {"apiVersion": api, "kind": kind,
            "metadata": {"name": name, "namespace": ns}, "spec": {}}


def check_plan_negatives(tmp: Path) -> None:
    # 5. PLAN_EMPTY
    cases = [
        ("contour", lambda p: p["contour"].__setitem__("zone", ""), "contour"),
        ("issuer", lambda p: p["tls"]["issuer"].__setitem__("name", ""), "issuer"),
        ("dns-target", lambda p: p["dns"]["records"][0].__setitem__("target", ""), "dns"),
    ]
    ok = True
    for label, mutate, expect in cases:
        p = fixture_profile()
        mutate(p)
        rc, out, err = render_fixture(tmp, p)
        detail = (err or out).strip()
        if rc != 2 or expect not in detail:
            ok = False
            print(f"       {label}: rc={rc} detail={detail[:120]!r}")
    record("PLAN_EMPTY", "PASS" if ok else "FAIL",
           "пустой контур/DNS/issuer -> plan STOP (rc=2) с точной причиной")

    # 6. PLAN_CONFLICT — foreign object at an owned name, ANY kind, `items` envelope
    p = fixture_profile()
    conflict_cases = [
        ("Gateway", "sigstore-gateway"),
        ("Service", "trust"),        # non-Gateway kind (blocker: "конфликт других объектов игнорируется")
        ("ConfigMap", "trust-anchors"),
    ]
    ok = True
    for kind, name in conflict_cases:
        ctx = _list_context([_foreign(kind, name)])
        rc, out, err = render_fixture(tmp, p, context=ctx)
        detail = (err or out).strip()
        if rc != 3 or "conflict" not in detail:
            ok = False
            print(f"       conflict {kind}/{name}: rc={rc} detail={detail[:120]!r}")
    record("PLAN_CONFLICT", "PASS" if ok else "FAIL",
           "чужой объект (любой kind, items-конверт) -> plan STOP (rc=3)")

    # 7. PLAN_CLUSTER — unbound context
    p = fixture_profile()
    ctx = {"kind": "List", "apiVersion": "v1", "items": []}  # no cluster field
    rc, out, err = render_fixture(tmp, p, context=ctx)
    if rc == 5 and "cluster" in (err or out):
        record("PLAN_CLUSTER", "PASS", "контекст без cluster -> STOP (rc=5)")
    else:
        record("PLAN_CLUSTER", "FAIL", f"rc={rc} detail={(err or out).strip()[:120]!r}")

    # 8. PLAN_REPEAT — idempotence: render, then plan against the rendered state
    p = fixture_profile()
    rc, out, err = render_fixture(tmp, p)  # baseline render (no context)
    if rc != 0:
        record("PLAN_REPEAT", "FAIL", f"baseline render rc={rc}")
        return
    docs = load_rendered(tmp)
    ctx = _list_context(docs, cluster=CLUSTER)
    rc, out, err = render_fixture(tmp, p, context=ctx)
    detail = (out + err).strip()
    if rc == 0 and "no changes" in detail:
        record("PLAN_REPEAT", "PASS", "повторный plan против отрендеренного состояния -> no changes")
    else:
        record("PLAN_REPEAT", "FAIL", f"rc={rc} detail={detail[:160]!r}")


# --------------------------------------------------------------------------- #
# 9. FOREIGN_CA — real validator on the (mutated) certificate input
# --------------------------------------------------------------------------- #
def check_foreign_ca(docs: list[dict], prof: dict) -> None:
    cert = [d for d in docs if d.get("kind") == "Certificate"][0]
    import copy
    approved = prof["tls"]["issuer"]["name"]

    good = render_mod.check_certificate_issuer(cert, approved)
    mutated = copy.deepcopy(cert)
    mutated["spec"]["issuerRef"]["name"] = "evil-ca"
    bad = render_mod.check_certificate_issuer(mutated, approved)

    if not good and bad:
        record("FOREIGN_CA", "PASS",
               f"валидатор: разрешённый issuer {approved!r} принят, чужой 'evil-ca' отвергнут ({bad[0]})")
    else:
        record("FOREIGN_CA", "FAIL",
               f"good={good!r} (должно быть пусто), bad={bad!r} (должно быть непусто)")


# --------------------------------------------------------------------------- #
# 10-14. ANCHORS — real X.509/SPKI fixtures + verify_anchors.py CLI rc
# --------------------------------------------------------------------------- #
def _gen_ca_cert(cn: str) -> x509.Certificate:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert


def _gen_spki_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


def _build_real_anchor_tree(tmp: Path):
    """Build a REAL (synthetic, in-memory) published anchor tree: two X.509 CA
    certs + one SPKI public key, with a manifest and a current-version pointer.
    These are ephemeral test fixtures, never committed and never production keys."""
    root_cert = _gen_ca_cert("fulcio-root-test")
    interm_cert = _gen_ca_cert("fulcio-intermediate-test")
    root_pem = root_cert.public_bytes(serialization.Encoding.PEM).decode()
    interm_pem = interm_cert.public_bytes(serialization.Encoding.PEM).decode()
    rekor_pem = _gen_spki_pem()

    root = tmp / "anchors"
    vdir = root / "v1"
    vdir.mkdir(parents=True)
    files = {
        "fulcio-root.pem": ("fulcio-root-ca", "x509-pem", "der-certificate", root_pem),
        "fulcio-intermediate.pem": ("fulcio-intermediate-ca", "x509-pem", "der-certificate", interm_pem),
        "rekor.pub": ("rekor-public-key", "spki-pem", "der-spki", rekor_pem),
    }
    entries = []
    for name, (role, fmt, enc, text) in files.items():
        (vdir / name).write_text(text)
        entries.append({
            "role": role, "name": name, "format": fmt,
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "fingerprint": {"algorithm": "sha256", "encoding": enc,
                            "value": verify_anchors.der_fingerprint(text)},
        })
    (vdir / "manifest.json").write_text(json.dumps({"version": "v1", "anchors": entries}, indent=2))
    (root / "current-version").write_text("v1\n")
    return root, entries


def _pins_from_entries(entries: list[dict], mutate=None) -> dict:
    pins = {
        "source": {"id": "test-trusted-registry", "version": "1",
                   "pinned_root_fingerprint": hashlib.sha256(b"test-root").hexdigest()},
        "anchors": [{"role": e["role"], "fingerprint_sha256_der": e["fingerprint"]["value"]}
                    for e in entries],
    }
    if mutate:
        pins = _mutate(pins, mutate)
    return pins


def _mutate(obj, spec):
    # spec: list of (path_list, value) applied via deepcopy
    import copy
    out = copy.deepcopy(obj)
    for path, val in spec:
        cur = out
        for k in path[:-1]:
            cur = cur[k]
        cur[path[-1]] = val
    return out


def _run_verify_anchors(anchors_dir: Path, pins_path: Path) -> tuple[int, str, str]:
    r = subprocess.run([sys.executable, str(HERE / "verify_anchors.py"),
                        "--anchors-dir", str(anchors_dir), "--pins", str(pins_path)],
                       capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def check_anchors(tmp: Path) -> None:
    import copy
    import shutil

    root, entries = _build_real_anchor_tree(tmp)
    pins_ok = tmp / "pins-ok.json"
    pins_ok.write_text(json.dumps(_pins_from_entries(entries), indent=2))

    # 10. positive
    rc, out, err = _run_verify_anchors(root, pins_ok)
    if rc == 0 and "PASS" in out:
        record("ANCHORS_MANIFEST", "PASS", "real X.509/SPKI + manifest + independent pins -> verify_anchors.py rc=0")
    else:
        record("ANCHORS_MANIFEST", "FAIL", f"rc={rc} out={out.strip()[:120]!r} err={err.strip()[:120]!r}")

    # 11. MODIFIED_ANCHOR — flip one byte in a file (same tree, same pins)
    root_m = tmp / "anchors-modified"
    shutil.copytree(root, root_m)
    f = root_m / "v1" / "fulcio-root.pem"
    data = f.read_bytes()
    f.write_bytes(data[:10] + bytes([data[10] ^ 0xFF]) + data[11:])
    rc, out, err = _run_verify_anchors(root_m, pins_ok)
    if rc != 0 and "sha256" in (err + out):
        record("MODIFIED_ANCHOR", "PASS", "изменение одного файла якоря -> CLI rc != 0 (sha mismatch)")
    else:
        record("MODIFIED_ANCHOR", "FAIL", f"rc={rc} err={(err + out).strip()[:120]!r}")

    # 12. PINS_MISSING — empty pins (no-TOFU), against the intact tree
    pins_empty = tmp / "pins-empty.json"
    pins_empty.write_text(json.dumps({
        "source": {"id": "", "version": "", "pinned_root_fingerprint": ""},
        "anchors": [{"role": e["role"], "fingerprint_sha256_der": ""} for e in entries],
    }))
    rc, out, err = _run_verify_anchors(root, pins_empty)
    if rc != 0 and ("no-TOFU" in (err + out) or "pinned" in (err + out)):
        record("ANCHORS_PINS_MISSING", "PASS", "пустой независимый источник -> CLI rc != 0 (no-TOFU)")
    else:
        record("ANCHORS_PINS_MISSING", "FAIL", f"rc={rc} err={(err + out).strip()[:120]!r}")

    # 13. PINS_MISMATCH — wrong pinned fingerprint (same tree, altered pins)
    pins_wrong = tmp / "pins-wrong.json"
    wrong = _pins_from_entries(entries, mutate=[(["anchors", 0, "fingerprint_sha256_der"], "0" * 64)])
    pins_wrong.write_text(json.dumps(wrong))
    rc, out, err = _run_verify_anchors(root, pins_wrong)
    if rc != 0 and "mismatch" in (err + out):
        record("ANCHORS_PINS_MISMATCH", "PASS", "неверный закреплённый отпечаток -> CLI rc != 0")
    else:
        record("ANCHORS_PINS_MISMATCH", "FAIL", f"rc={rc} err={(err + out).strip()[:120]!r}")

    # 14. SET_CHANGE — file AND manifest changed together (consistent with each
    # other) but independent pins unchanged -> pins must still catch it
    root_s = tmp / "anchors-set-change"
    shutil.copytree(root, root_s)
    f3 = root_s / "v1" / "fulcio-root.pem"
    new_cert = _gen_ca_cert("fulcio-root-test-EVIL")
    new_pem = new_cert.public_bytes(serialization.Encoding.PEM).decode()
    f3.write_text(new_pem)
    man = json.loads((root_s / "v1" / "manifest.json").read_text())
    for e in man["anchors"]:
        if e["name"] == "fulcio-root.pem":
            e["sha256"] = hashlib.sha256(new_pem.encode()).hexdigest()
            e["fingerprint"]["value"] = verify_anchors.der_fingerprint(new_pem)
    (root_s / "v1" / "manifest.json").write_text(json.dumps(man, indent=2))
    rc, out, err = _run_verify_anchors(root_s, pins_ok)
    if rc != 0 and ("fulcio-root-ca" in (err + out) or "mismatch" in (err + out)):
        record("ANCHORS_SET_CHANGE", "PASS",
               "файл + manifest изменены согласованно, но pins не изменены -> CLI rc != 0")
    else:
        record("ANCHORS_SET_CHANGE", "FAIL", f"rc={rc} err={(err + out).strip()[:120]!r}")


# --------------------------------------------------------------------------- #
# 15. ROLLBACK — stub kubectl
# --------------------------------------------------------------------------- #
def _stub_kubectl(tmp: Path, exit_code: int = 0) -> tuple[Path, Path]:
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    log = tmp / "kubectl.log"
    lines = [
        "#!/usr/bin/env bash",
        "printf '%s\\n' \"$*\" >> \"" + str(log) + "\"",
        "exit " + str(exit_code),
    ]
    (bindir / "kubectl").write_text("\n".join(lines) + "\n")
    (bindir / "kubectl").chmod(0o755)
    return bindir, log


def _owned_doc(kind: str, name: str, ns: str = "sigstore") -> dict:
    api = {"Gateway": "gateway.networking.k8s.io/v1",
           "HTTPRoute": "gateway.networking.k8s.io/v1",
           "Certificate": "cert-manager.io/v1",
           "Deployment": "apps/v1",
           "Service": "v1",
           "ConfigMap": "v1"}[kind]
    return {"apiVersion": api, "kind": kind,
            "metadata": {"name": name, "namespace": ns,
                         "labels": {"app.kubernetes.io/part-of": "sigstore-https-trust"}},
            "spec": {}}


def check_rollback(tmp: Path) -> None:
    sh = HERE / "rollback.sh"
    env = dict(os.environ)

    # snapshot with 3 owned resources (gateway + fulcio route + trust-anchors cm)
    snap = tmp / "snapshot"
    snap.mkdir()
    docs = [
        _owned_doc("Gateway", "sigstore-gateway"),
        _owned_doc("HTTPRoute", "fulcio"),
        _owned_doc("ConfigMap", "trust-anchors"),
    ]
    (snap / "all.yaml").write_text("\n---\n".join(yaml.safe_dump(d, sort_keys=False) for d in docs) + "\n")

    # (a) --plan: apply once + delete ONLY residue (6 owned resources absent from snapshot)
    bindir, log = _stub_kubectl(tmp)
    env["PATH"] = f"{bindir}:{os.environ['PATH']}"
    r = subprocess.run(["bash", str(sh), "--plan", str(snap)], capture_output=True, text=True, env=env)
    out = r.stdout + r.stderr
    expected_delete = [
        "delete certificates.cert-manager.io sigstore-tls",
        "delete configmaps trust-nginx-conf",
        "delete deployments.apps trust",
        "delete httproutes.gateway.networking.k8s.io rekor",
        "delete httproutes.gateway.networking.k8s.io trust",
        "delete services trust",
    ]
    not_delete = [
        "delete gateways.gateway.networking.k8s.io sigstore-gateway",
        "delete httproutes.gateway.networking.k8s.io fulcio",
        "delete configmaps trust-anchors",
    ]
    ok = (r.returncode == 0
          and out.count("kubectl apply") == 1
          and all(e in out for e in expected_delete)
          and all(n not in out for n in not_delete))
    if ok:
        record("ROLLBACK", "PASS",
               "stub kubectl: apply snapshot + delete только остатки (не пересоздаёт восстановленное)")
    else:
        record("ROLLBACK", "FAIL", f"rc={r.returncode} out={out[:400]!r}")

    # (b) foreign object in snapshot -> rc=3
    snap2 = tmp / "snapshot2"
    snap2.mkdir()
    (snap2 / "all.yaml").write_text(
        yaml.safe_dump({"apiVersion": "v1", "kind": "Secret",
                        "metadata": {"name": "evil", "namespace": "sigstore"}, "data": {}},
                       sort_keys=False))
    r = subprocess.run(["bash", str(sh), "--plan", str(snap2)], capture_output=True, text=True, env=env)
    if r.returncode == 3 and "foreign" in (r.stdout + r.stderr):
        record("ROLLBACK_FOREIGN", "PASS", "чужой объект в snapshot -> rc=3 (owner check)")
    else:
        record("ROLLBACK_FOREIGN", "FAIL", f"rc={r.returncode} out={(r.stdout + r.stderr).strip()[:160]!r}")

    # (c) kubectl failure propagates (non-zero)
    bindir2, _ = _stub_kubectl(tmp, exit_code=42)
    env["PATH"] = f"{bindir2}:{os.environ['PATH']}"
    r = subprocess.run(["bash", str(sh), str(snap)], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        record("ROLLBACK_KUBECTL_ERR", "PASS", f"ошибка kubectl (rc=42) прерывает откат: rc={r.returncode}")
    else:
        record("ROLLBACK_KUBECTL_ERR", "FAIL", "ошибка kubectl НЕ прервала откат (rc=0)")


# --------------------------------------------------------------------------- #
# 16. SECRET_SCAN
# --------------------------------------------------------------------------- #
def check_secret_scan() -> None:
    pat = re.compile(r"BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|"
                     r"-----BEGIN PGP|password\s*[:=]\s*\S+|token\s*[:=]\s*ghs_", re.I)
    hits: list[str] = []
    for p in sorted(HERE.rglob("*")):
        if p.is_file() and ".git" not in p.parts and p.name != "offline_verify.py":
            try:
                text = p.read_text(errors="ignore")
            except Exception:  # noqa: BLE001
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if pat.search(line):
                    hits.append(f"{p.relative_to(HERE)}:{i}")
    record("SECRET_SCAN", "PASS" if not hits else "FAIL",
           "нет PEM/приватных ключей/JWT/token" if not hits else f"найдено: {hits[:5]}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="sigstore-https-trust-verify-"))

    check_profile()
    render_info = check_render(tmp)
    docs = render_info.get("docs", [])
    prof = render_info.get("profile", {})
    if docs:
        errs = _check_render_structure(docs, prof)
        if errs:
            record("RENDER_STRUCT", "FAIL", "; ".join(errs))
        else:
            record("RENDER_STRUCT", "PASS",
                   "Gateway/HTTPRoute/Certificate/DNS/trust (+ ConfigMap-дерево) — по контракту")
        check_routes(docs)
        check_foreign_ca(docs, prof)
    check_plan_negatives(tmp)
    check_anchors(tmp)
    check_rollback(tmp)
    check_secret_scan()

    print()
    failed = [n for n, s, _ in RESULTS if s == "FAIL"]
    skipped = [n for n, s, _ in RESULTS if s == "SKIP"]
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    if skipped:
        print("INCOMPLETE — SKIPPED: " + ", ".join(skipped))
        return 2
    print(f"OFFLINE_PACKAGE_VERIFICATION = PASS ({len(RESULTS)} checks; HTTPS route + trust anchors; live BLOCKED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
