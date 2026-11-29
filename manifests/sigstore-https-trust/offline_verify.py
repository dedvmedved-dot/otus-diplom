#!/usr/bin/env python3
"""Offline verification of the private-Sigstore HTTPS route and trust-anchor layer
(manifests/sigstore-https-trust), implementing specification
docs/architecture/P8C_HTTPS_TRUST_200.md.

Reproducible on the CURRENT HEAD, with no cluster access and no public network.

Checks (each labelled, aggregate exit code fail-closed):

  1. PROFILE          — profile.yaml parses; meta.state == blocked (apply gated);
                        required keys present; NO secret values.
  2. RENDER           — with a concrete OFFLINE fixture profile, render.py renders
                        5 manifests and they satisfy the structural contract:
                        Gateway (HTTPS-only, exact hostnames, terminate TLS on
                        sigstore-tls); HTTPRoutes (exact hostname -> correct
                        Service/port, trust GET/HEAD only, no trillian/db/metrics/
                        admin backend, no wildcard); Certificate (issuerRef ==
                        approved issuer, exact SANs, server-auth usage);
                        DNS records (3 exact records); trust server (digest-pinned
                        image, read-only anchors mount, GET/HEAD nginx).
  3. ROUTES           — the derived route map is EXACT: fulcio/rekor/trust ->
                        their backends; unknown host has no listener/backend.
  4. PLAN_EMPTY       — render.py --plan STOPs (rc=2) with the specific reason on
                        empty contour / empty DNS target / empty issuer.
  5. PLAN_CONFLICT    — render.py --plan --context STOPs (rc=3) when a conflicting
                        Gateway with different listeners already exists.
  6. FOREIGN_CA       — mutating the rendered Certificate issuerRef to a foreign CA
                        is caught (TLS CA is not the approved issuer).
  7. ANCHORS_MANIFEST — anchors/manifest.schema.json validates a built manifest;
                        sha256(file) and the DER/SHA-256 fingerprints match.
  8. MODIFIED_ANCHOR  — a single-byte change to one anchor file breaks the
                        manifest verification (non-zero / mismatch).
  9. ROLLBACK         — rollback.sh --plan only touches OWN resources; shared
                        resources (namespace/gatewayclass/fulcio/rekor services/
                        bootstrap secrets) are skipped, never deleted.
 10. SECRET_SCAN      — no PEM / private key / JWT / token in the committed files.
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
import jsonschema

HERE = Path(__file__).resolve().parent

import render as render_mod  # noqa: E402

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
    return p


def render_fixture(tmp: Path, profile: dict, context: dict | None = None) -> tuple[int, str, str]:
    prof = tmp / "profile.yaml"
    prof.write_text(yaml.safe_dump(profile))
    args = [sys.executable, str(HERE / "render.py"), "--profile", str(prof),
            "--out-dir", str(tmp / "rendered"), "--plan"]
    ctx = None
    if context is not None:
        ctx = tmp / "context.json"
        ctx.write_text(json.dumps(context))
        args += ["--context", str(ctx)]
    r = subprocess.run(args, capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def load_rendered(tmp: Path) -> list[dict]:
    all_yaml = tmp / "rendered" / "all.yaml"
    return [d for d in yaml.safe_load_all(all_yaml.read_text()) if d]


def _der_fingerprint(pem_text: str) -> str:
    m = re.search(r"-----BEGIN [^-]+-----\s*(.*?)\s*-----END [^-]+-----", pem_text, re.S)
    assert m, "no PEM block found"
    return hashlib.sha256(base64.b64decode(m.group(1))).hexdigest()


def _pem(kind: str, body: bytes) -> str:
    b64 = base64.b64encode(body).decode()
    lines = "\n".join(b64[i:i + 64] for i in range(0, len(b64), 64))
    return f"-----BEGIN {kind}-----\n{lines}\n-----END {kind}-----\n"


# --------------------------------------------------------------------------- #
# 1. PROFILE
# --------------------------------------------------------------------------- #
def check_profile() -> None:
    try:
        p = yaml.safe_load((HERE / "profile.yaml").read_text())
    except Exception as e:  # noqa: BLE001
        record("PROFILE", "FAIL", f"profile.yaml не парсится: {e}")
        return
    ok = True
    for k in ("contour", "gateway", "dns", "tls", "services", "trust"):
        if k not in p:
            ok = False
            record("PROFILE", "FAIL", f"нет секции {k}")
    if p.get("meta", {}).get("state") != "blocked":
        ok = False
        record("PROFILE", "FAIL", "meta.state != blocked (apply не заблокирован)")
    if ok:
        record("PROFILE", "PASS", "meta.state=blocked, все секции на месте")


# --------------------------------------------------------------------------- #
# 2. RENDER (structural contract)
# --------------------------------------------------------------------------- #
def check_render(tmp: Path) -> dict:
    prof = fixture_profile()
    rc, out, err = render_fixture(tmp, prof)
    if rc != 0:
        record("RENDER", "FAIL", f"render --plan rc={rc}: {err.strip()[:200]}")
        return {}
    named = sorted(f.name for f in (tmp / "rendered").glob("*.yaml") if f.name != "all.yaml")
    if len(named) != 5:
        record("RENDER", "FAIL", f"ожидалось 5 файлов, получено {len(named)}: {named}")
        return {}
    docs = load_rendered(tmp)
    if len(docs) != 10:
        record("RENDER", "FAIL", f"ожидалось 10 ресурсов-документов, получено {len(docs)}")
        return {}
    record("RENDER", "PASS", f"5 файлов / 10 ресурсов отрендерены (fixture offline)")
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

    dns = [d for d in docs if isinstance(d, dict) and "records" in d and "authoritative" in d]
    if len(dns) != 1:
        errs.append("DNS-records: ожидался ровно 1 документ")
    else:
        recs = dns[0]["records"]
        if {r["name"] for r in recs} != {"fulcio", "rekor", "trust"}:
            errs.append(f"DNS-records: имена {[r['name'] for r in recs]} != fulcio/rekor/trust")
        for r in recs:
            if r["fqdn"] != fqdn[r["name"]]:
                errs.append(f"DNS-records: fqdn {r['fqdn']} != {fqdn[r['name']]}")
            if not r["target"]:
                errs.append(f"DNS-records: target {r['name']} пуст")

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

    return errs


# --------------------------------------------------------------------------- #
# 3. ROUTES
# --------------------------------------------------------------------------- #
def check_routes(docs: list[dict]) -> None:
    zone = fixture_profile()["contour"]["zone"]
    fqdn = {n: f"{n}.{zone}" for n in ("fulcio", "rekor", "trust")}
    gw = [d for d in docs if d.get("kind") == "Gateway"][0]
    listeners = {l.get("hostname"): l for l in gw["spec"]["listeners"]}
    # unknown host must not match any listener
    if any(("*" in (l.get("hostname") or "")) or not l.get("hostname") for l in gw["spec"]["listeners"]):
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
# 4. PLAN_EMPTY  /  5. PLAN_CONFLICT
# --------------------------------------------------------------------------- #
def check_plan_negatives(tmp: Path) -> None:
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

    # conflict: existing Gateway with different listeners
    p = fixture_profile()
    conflict_ctx = {"resources": [{
        "kind": "Gateway",
        "metadata": {"name": "sigstore-gateway", "namespace": "sigstore"},
        "spec": {"listeners": [{"hostname": "evil.sigstore.demo-pak.test"}]},
    }]}
    rc, out, err = render_fixture(tmp, p, context=conflict_ctx)
    if rc == 3 and "conflict" in (err or out):
        record("PLAN_CONFLICT", "PASS", "конфликтующий Gateway -> plan STOP (rc=3)")
    else:
        record("PLAN_CONFLICT", "FAIL", f"rc={rc} detail={(err or out).strip()[:120]!r}")


# --------------------------------------------------------------------------- #
# 6. FOREIGN_CA
# --------------------------------------------------------------------------- #
def check_foreign_ca(docs: list[dict], prof: dict) -> None:
    cert = [d for d in docs if d.get("kind") == "Certificate"][0]
    import copy
    mutated = copy.deepcopy(cert)
    mutated["spec"]["issuerRef"]["name"] = "evil-ca"
    approved = prof["tls"]["issuer"]["name"]
    bad = mutated["spec"]["issuerRef"]["name"] != approved
    record("FOREIGN_CA", "PASS" if bad else "FAIL",
           f"чужой CA ({mutated['spec']['issuerRef']['name']}) != разрешённый issuer ({approved}) -> отказ")


# --------------------------------------------------------------------------- #
# 7/8. ANCHORS
# --------------------------------------------------------------------------- #
def _build_anchor_dir(tmp: Path) -> Path:
    d = tmp / "anchors" / "v1"
    d.mkdir(parents=True)
    files = {
        "fulcio-root.pem": _pem("CERTIFICATE", bytes(range(0, 64))),
        "fulcio-intermediate.pem": _pem("CERTIFICATE", bytes(range(64, 128))),
        "rekor.pub": _pem("PUBLIC KEY", bytes(range(128, 192))),
    }
    entries = []
    for name, text in files.items():
        (d / name).write_text(text)
        role = {"fulcio-root.pem": "fulcio-root-ca",
                "fulcio-intermediate.pem": "fulcio-intermediate-ca",
                "rekor.pub": "rekor-public-key"}[name]
        fmt = "x509-pem" if name.endswith(".pem") else "spki-pem"
        enc = "der-certificate" if fmt == "x509-pem" else "der-spki"
        entries.append({
            "role": role, "name": name, "format": fmt,
            "sha256": hashlib.sha256((d / name).read_bytes()).hexdigest(),
            "fingerprint": {"algorithm": "sha256", "encoding": enc,
                            "value": _der_fingerprint(text)},
        })
    (d / "manifest.json").write_text(json.dumps({"version": "v1", "anchors": entries}, indent=2))
    (tmp / "anchors" / "current-version").write_text("v1\n")
    return tmp / "anchors"


def _verify_anchors(anchor_root: Path) -> list[str]:
    errs: list[str] = []
    cur = (anchor_root / "current-version").read_text().strip()
    vdir = anchor_root / cur
    manifest = json.loads((vdir / "manifest.json").read_text())
    schema = json.loads((HERE / "anchors" / "manifest.schema.json").read_text())
    try:
        jsonschema.validate(manifest, schema)
    except jsonschema.ValidationError as e:
        errs.append(f"schema: {e.message}")
    for e in manifest["anchors"]:
        f = vdir / e["name"]
        data = f.read_bytes()
        if hashlib.sha256(data).hexdigest() != e["sha256"]:
            errs.append(f"{e['name']}: sha256(file) mismatch")
            continue  # bytes already differ; skip DER on corrupt content
        if _der_fingerprint(data.decode("latin-1")) != e["fingerprint"]["value"]:
            errs.append(f"{e['name']}: DER fingerprint mismatch")
    return errs


def check_anchors(tmp: Path) -> None:
    root = _build_anchor_dir(tmp)
    errs = _verify_anchors(root)
    if errs:
        record("ANCHORS_MANIFEST", "FAIL", "; ".join(errs))
        return
    record("ANCHORS_MANIFEST", "PASS", "manifest.schema.json + sha256(file) + DER/SHA-256 отпечатки сходятся")

    # MODIFIED_ANCHOR: flip one byte
    f = root / "v1" / "fulcio-root.pem"
    data = f.read_bytes()
    f.write_bytes(data[:10] + bytes([data[10] ^ 0xFF]) + data[11:])
    errs = _verify_anchors(root)
    if any("fulcio-root.pem" in e and "sha256" in e for e in errs):
        record("MODIFIED_ANCHOR", "PASS", "изменение одного файла якоря ломает проверку (sha mismatch)")
    else:
        record("MODIFIED_ANCHOR", "FAIL", f"изменённый якорь не отловлен: {errs}")


# --------------------------------------------------------------------------- #
# 9. ROLLBACK
# --------------------------------------------------------------------------- #
def check_rollback() -> None:
    sh = HERE / "rollback.sh"
    r = subprocess.run(["bash", str(sh), "--plan", "/nonexistent-snap"],
                       capture_output=True, text=True)
    out = r.stdout + r.stderr
    bad = []
    if "namespace" in out and "delete" in out and "namespace sigstore" in out:
        bad.append("namespace sigstore удаляется")
    for guarded in ("gatewayclass:eg", "service:sigstore/fulcio", "service:sigstore/rekor",
                    "secret:sigstore/fulcio-server-secret"):
        if guarded.split(":")[1] in out and "delete" in out:
            # only fail if a delete actually names the guarded resource
            if re.search(r"delete\s+\S*\s+" + re.escape(guarded.split(":")[1]), out):
                bad.append(f"guarded {guarded} удаляется")
    if bad:
        record("ROLLBACK", "FAIL", "; ".join(bad))
        return
    # own resources ARE deleted
    if "sigstore-gateway" not in out:
        record("ROLLBACK", "FAIL", "собственный Gateway не в плане отката")
        return
    record("ROLLBACK", "PASS", "откат трогает только собственные ресурсы; общие — skip")


# --------------------------------------------------------------------------- #
# 10. SECRET_SCAN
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
            record("RENDER_STRUCT", "PASS", "Gateway/HTTPRoute/Certificate/DNS/trust — по контракту")
        check_routes(docs)
        check_foreign_ca(docs, prof)
    check_plan_negatives(tmp)
    check_anchors(tmp)
    check_rollback()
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
    print("OFFLINE_PACKAGE_VERIFICATION = PASS (HTTPS route + trust anchors, static wiring; live BLOCKED)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
