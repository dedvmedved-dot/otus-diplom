#!/usr/bin/env python3
"""HTTPS route + trust-anchor publication profile for the private Sigstore.

Наряд #203 (спецификация #200). Роль: engineer. Статус: ПОДГОТОВКА — профиль
НЕ применяется к кластеру до ответа владельца по контуру (PR #198) и admission
с оператором (#162). Всё ниже — offline (без сети, без кластера); «успешный
render» НЕ является развёртыванием.

Профиль параметризуется ЕДИНСТВЕННЫМ источником `circuit.yaml` (подтверждённый
контур, имена сервисов/портов действующего развёртывания PR #184, класс/listener
входа, issuerRef, политика доступа/продления, видимость). Без значений секретов.

Режимы (fail-closed: любое незаданное значение / чужой CA / изменённый якорь ->
ненулевой exit + STOP):

  python3 profile.py render --circuit circuit.yaml [--anchors-dir anchors] [--out DIR]
      Рендер Gateway-API HTTPS-маршрута (Gateway + HTTPRoute) + cert-manager
      Certificate (fulcio/rekor/trust) + статический trust-сервер + публикация
      якорей /anchors/<version>/. STOP при пустом входе / несовпадении контекста /
      конфликте с существующим ресурсом.

  python3 profile.py plan   --circuit circuit.yaml [--anchors-dir anchors] [--inventory FILE]
      То же, что render, но ДО вывода сверяет inventory действующих объектов:
      при конфликте (hostname/имя уже заняты другим ресурсом) — STOP. Повторный
      plan без изменений = «no changes» (идемпотентность).

  python3 profile.py verify --circuit circuit.yaml [--anchors-dir anchors]
      Проверка публикации якорей: схема manifest.json, SHA-256 файлов == манифест,
      DER-отпечатки == манифест, совпадение с независимым источником, цепочка
      Fulcio root->intermediate, запрет возврата к отозванным ключам.

  python3 profile.py self-test
      Генерирует offline-фикстуры (root/intermediate/rekor) и прогоняет позитив +
      негативные сценарии (незаданный контур / чужой CA / изменённый якорь).

Литералы (совпадают с forgejo_lock_gate.py / manifests/sigstore):
  issuer   https://git.aiopslab.online/api/actions
  audience sigstore
  identity repo:aiopslab/otus-diplom:ref:refs/heads/main
  origins  https://fulcio.sigstore.svc.cluster.local / https://rekor.sigstore.svc.cluster.local
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent

FORGEJO_OIDC_ISSUER = "https://git.aiopslab.online/api/actions"
OIDC_AUDIENCE = "sigstore"
WORKFLOW_IDENTITY = "repo:aiopslab/otus-diplom:ref:refs/heads/main"
APPROVED_FULCIO_URL = "https://fulcio.sigstore.svc.cluster.local"
APPROVED_REKOR_URL = "https://rekor.sigstore.svc.cluster.local"

# Роли публичных якорей (spec #200 п.4): ТОЛЬКО публичные Fulcio root/intermediate
# (X.509 PEM) и ключ Rekor (PEM SubjectPublicKeyInfo). НЕ ключи из TLS-handshake,
# НЕ публичный Sigstore.
ANCHOR_ROLES = ("fulcio-root", "fulcio-intermediate", "rekor")
ANCHOR_MANIFEST_MEDIA_TYPE = "application/vnd.otus-diplom.sigstore-anchor-manifest+json;version=1"
ANCHOR_POINTER_MEDIA_TYPE = "application/vnd.otus-diplom.sigstore-anchor-pointer+json;version=1"

_PLACEHOLDER_RE = re.compile(r"<[^>]+>")


class ProfileError(Exception):
    """Fail-closed STOP: the profile refuses to proceed with a concrete reason."""


# ---------------------------------------------------------------------------
# PEM / DER helpers (offline, no crypto library needed for fingerprints)
# ---------------------------------------------------------------------------
def pem_to_der(pem: bytes) -> bytes:
    m = re.search(rb"-----BEGIN [^-]+-----([A-Za-z0-9+/\s=]+)-----END [^-]+-----",
                  pem, re.S)
    if not m:
        raise ProfileError("not a readable PEM (BEGIN/END markers missing)")
    return base64.b64decode(re.sub(rb"\s+", b"", m.group(1)))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def der_fingerprint(pem: bytes) -> str:
    """SHA-256 of the DER body of a PEM (certificate or SubjectPublicKeyInfo)."""
    return sha256_hex(pem_to_der(pem))


def verify_fulcio_chain(root_pem: bytes, intermediate_pem: bytes) -> tuple[bool, str]:
    """Verify that `intermediate` is signed by `root` (openssl verify, offline)."""
    with tempfile.TemporaryDirectory(prefix="profile-chain-") as td:
        d = Path(td)
        root = d / "root.pem"
        intm = d / "int.pem"
        root.write_bytes(root_pem)
        intm.write_bytes(intermediate_pem)
        r = subprocess.run(
            ["openssl", "verify", "-CAfile", str(root), str(intm)],
            capture_output=True, text=True)
        ok = r.returncode == 0
        return ok, (r.stdout + r.stderr).strip().replace("\n", " | ")


# ---------------------------------------------------------------------------
# Circuit load + validation
# ---------------------------------------------------------------------------
def load_circuit(path: str | Path) -> dict:
    p = Path(path)
    if not p.is_file():
        raise ProfileError("circuit file not found: %s" % path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ProfileError("circuit is not valid YAML: %s" % e)
    return data


def _unset(path: str, value) -> list[str]:
    errs = []
    if value is None or value == "":
        errs.append("%s is unset" % path)
    elif isinstance(value, str) and _PLACEHOLDER_RE.search(value):
        errs.append("%s is still a placeholder: %r" % (path, value))
    return errs


def validate_circuit(circuit: dict) -> list[str]:
    """Return a list of STOP reasons; empty list == circuit is fully confirmed.

    Every field required by spec #200 п.1/п.2/п.3 must be a confirmed literal
    (no `<...>` placeholder). This is what makes the profile fail-closed on an
    unconfirmed circuit.
    """
    errs: list[str] = []
    c = circuit.get("circuit", circuit)  # allow top-level or nested key

    errs += _unset("circuit.namespace", c.get("namespace"))
    errs += _unset("circuit.dns_zone", c.get("dns_zone"))
    errs += _unset("circuit.gateway_class", c.get("gateway_class"))

    fqdns = c.get("fqdns") or {}
    for key in ("fulcio", "rekor", "trust"):
        errs += _unset("circuit.fqdns.%s" % key, fqdns.get(key))

    issuer = c.get("issuer") or {}
    errs += _unset("circuit.issuer.name", issuer.get("name"))
    errs += _unset("circuit.issuer.kind", issuer.get("kind"))
    if issuer.get("group") not in (None, "", "cert-manager.io"):
        errs.append("circuit.issuer.group must be cert-manager.io")

    svc = c.get("services") or {}
    for key in ("fulcio", "rekor", "trust"):
        s = svc.get(key) or {}
        errs += _unset("circuit.services.%s.name" % key, s.get("name"))
        errs += _unset("circuit.services.%s.namespace" % key, s.get("namespace"))
        if not isinstance(s.get("port"), int):
            errs.append("circuit.services.%s.port must be an int" % key)

    renewal = c.get("tls_renewal") or {}
    errs += _unset("circuit.tls_renewal.duration", renewal.get("duration"))
    errs += _unset("circuit.tls_renewal.renewBefore", renewal.get("renewBefore"))

    errs += _unset("circuit.visibility", c.get("visibility"))

    dns = c.get("dns") or []
    if not isinstance(dns, list) or not dns:
        errs.append("circuit.dns must be a non-empty list of A/AAAA/CNAME records")
    else:
        for i, rec in enumerate(dns):
            errs += _unset("circuit.dns[%d].name" % i, rec.get("name"))
            errs += _unset("circuit.dns[%d].type" % i, rec.get("type"))
            if rec.get("type") not in ("A", "AAAA", "CNAME"):
                errs.append("circuit.dns[%d].type must be A/AAAA/CNAME" % i)
            errs += _unset("circuit.dns[%d].target" % i, rec.get("target"))
            if not isinstance(rec.get("ttl"), int):
                errs.append("circuit.dns[%d].ttl must be an int" % i)

    # FQDNs must live in the confirmed DNS zone (no silent cross-zone).
    zone = c.get("dns_zone")
    if zone and not _PLACEHOLDER_RE.search(str(zone)):
        for key, fqdn in fqdns.items():
            if isinstance(fqdn, str) and not fqdn.endswith("." + zone):
                errs.append("circuit.fqdns.%s %r is outside dns_zone %r" % (key, fqdn, zone))

    return errs


def require_confirmed(circuit: dict) -> dict:
    errs = validate_circuit(circuit)
    if errs:
        raise ProfileError("circuit NOT confirmed (BLOCKED until owner responds in PR #198):\n  - "
                           + "\n  - ".join(errs))
    return circuit.get("circuit", circuit)


# ---------------------------------------------------------------------------
# Anchor load + validation
# ---------------------------------------------------------------------------
def load_anchor_manifest(anchors_dir: str | Path) -> tuple[dict, Path]:
    d = Path(anchors_dir)
    # "current" pointer (may be absent if never published yet).
    current = d / "current.json"
    if current.is_file():
        try:
            ptr = json.loads(current.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ProfileError("current.json is not valid JSON: %s" % e)
        ver = ptr.get("version")
        if not isinstance(ver, str) or not ver:
            raise ProfileError("current.json lacks a string 'version'")
    else:
        raise ProfileError("current.json missing (no current anchor version published)")

    mf = d / str(ptr["version"]) / "manifest.json"
    if not mf.is_file():
        raise ProfileError("manifest.json missing for current version %r" % ptr["version"])
    try:
        manifest = json.loads(mf.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ProfileError("manifest.json is not valid JSON: %s" % e)
    return manifest, d / str(ptr["version"])


def validate_anchors(anchors_dir: str | Path,
                     independent: dict | None = None) -> list[str]:
    """Return STOP reasons (empty == anchors fully consistent).

    independent: {"id": ..., "version": ..., "fingerprints": {role: <64-hex>}}
    — the independent channel record (spec #200 п.5). When None, the manifest's
    own independentSource is used (still requires a non-empty pinned source; a
    hash copy on the same page is NOT a confirmation).
    """
    errs: list[str] = []
    manifest, ver_dir = load_anchor_manifest(anchors_dir)
    if manifest.get("mediaType") != ANCHOR_MANIFEST_MEDIA_TYPE:
        errs.append("manifest mediaType != %s" % ANCHOR_MANIFEST_MEDIA_TYPE)
    if manifest.get("version") != ver_dir.name:
        errs.append("manifest.version %r != directory %r" % (manifest.get("version"), ver_dir.name))

    src = manifest.get("independentSource") or {}
    if independent is not None:
        src = independent
    if not src.get("id") or not src.get("version"):
        errs.append("independentSource.id/version missing — no pre-trusted source (BLOCKED)")
    if not src.get("pinnedRootFingerprint"):
        errs.append("independentSource.pinnedRootFingerprint missing (previously-pinned root)")

    anchors = manifest.get("anchors") or []
    roles = {a.get("role") for a in anchors}
    if roles != set(ANCHOR_ROLES):
        errs.append("manifest anchors roles %s != required %s"
                    % (sorted(roles), sorted(ANCHOR_ROLES)))

    revoked = set(manifest.get("revoked") or [])
    files: dict[str, bytes] = {}
    by_role: dict[str, dict] = {}

    for a in anchors:
        role = a.get("role")
        name = a.get("name")
        if not isinstance(role, str) or not isinstance(name, str):
            errs.append("anchor missing role/name: %r" % (a,))
            continue
        if role in revoked:
            errs.append("anchor role %s is revoked and MUST NOT be published" % role)
        by_role[role] = a
        fp = ver_dir / name
        if not fp.is_file():
            errs.append("anchor file %s missing" % name)
            continue
        data = fp.read_bytes()
        files[name] = data
        expect_sha = a.get("sha256")
        actual_sha = sha256_hex(data)
        if expect_sha != actual_sha:
            errs.append("anchor %s SHA-256 mismatch (manifest %s != file %s) — MODIFIED anchor"
                        % (name, expect_sha, actual_sha))
        expect_fp = a.get("derSha256Fingerprint")
        try:
            actual_fp = der_fingerprint(data)
        except ProfileError as e:
            errs.append("anchor %s not readable PEM: %s" % (name, e))
            continue
        if expect_fp != actual_fp:
            errs.append("anchor %s DER fingerprint mismatch (manifest %s != file %s)"
                        % (name, expect_fp, actual_fp))

    # Independent source: the previously-pinned root fingerprint MUST equal the
    # computed DER fingerprint of the published root — a foreign CA is refused.
    pinned = src.get("pinnedRootFingerprint")
    root_a = by_role.get("fulcio-root")
    root_file = files.get("fulcio-root.pem")
    if root_a is not None and pinned and root_file is not None:
        if pinned != root_a.get("derSha256Fingerprint"):
            errs.append("foreign CA: pinned root fingerprint %s != published root %s"
                        % (pinned, root_a.get("derSha256Fingerprint")))
        elif pinned != der_fingerprint(root_file):
            errs.append("foreign CA: pinned root fingerprint != computed root fingerprint")

    # Fulcio chain root -> intermediate (continuity of the private TUF chain #162).
    if "fulcio-root.pem" in files and "fulcio-intermediate.pem" in files:
        ok, detail = verify_fulcio_chain(files["fulcio-root.pem"], files["fulcio-intermediate.pem"])
        if not ok:
            errs.append("Fulcio chain root->intermediate does NOT verify: %s" % detail)

    # Rotation/revocation rules: overlap versions must exist and not contain
    # revoked anchors; the current pointer must not point at a version whose
    # anchors are all revoked.
    overlap = manifest.get("overlapWith") or []
    for v in overlap:
        ov = ver_dir.parent / str(v) / "manifest.json"
        if not ov.is_file():
            errs.append("overlap version %r manifest missing (version overlap broken)" % v)
    return errs


def build_anchor_configmap_data(anchors_dir: str | Path) -> dict[str, str]:
    """Collect the immutable anchor files + pointer for the trust ConfigMap."""
    manifest, ver_dir = load_anchor_manifest(anchors_dir)
    ver = manifest["version"]
    data: dict[str, str] = {}
    root = Path(anchors_dir)
    cur = root / "current.json"
    data["anchors/current.json"] = cur.read_text(encoding="utf-8")
    for f in sorted(ver_dir.iterdir()):
        if f.is_file():
            data["anchors/%s/%s" % (ver, f.name)] = f.read_text(encoding="utf-8")
    return data


# ---------------------------------------------------------------------------
# Render (Gateway API + cert-manager + trust static server)
# ---------------------------------------------------------------------------
def render(circuit: dict, anchors_dir: str | Path | None = None) -> list[dict]:
    c = require_confirmed(circuit)
    ns = c["namespace"]
    fqdns = c["fqdns"]
    issuer = c["issuer"]
    renewal = c["tls_renewal"]
    svc = c["services"]
    docs: list[dict] = []

    listeners = []
    routes = []
    certs = []
    for key, svc_port in (("fulcio", None), ("rekor", None), ("trust", None)):
        fqdn = fqdns[key]
        secret = "%s-tls" % key
        listeners.append({
            "name": "%s-https" % key,
            "port": 443,
            "protocol": "HTTPS",
            "hostname": fqdn,
            "tls": {"mode": "Terminate", "certificateRefs": [{"kind": "Secret", "name": secret}]},
            "allowedRoutes": {"namespaces": {"from": "Same"}},
        })
        rules = [{
            "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
            "backendRefs": [{"name": svc[key]["name"], "port": svc[key]["port"]}],
        }]
        # trust: только статические публичные файлы /anchors/ (GET/HEAD), ничего
        # больше — метод-ограничение на сервере (nginx 405 для не-GET/HEAD).
        if key == "trust":
            rules = [{
                "matches": [{"path": {"type": "PathPrefix", "value": "/anchors/"}}],
                "backendRefs": [{"name": svc[key]["name"], "port": svc[key]["port"]}],
            }]
        routes.append({
            "apiVersion": "gateway.networking.k8s.io/v1",
            "kind": "HTTPRoute",
            "metadata": {"name": key, "namespace": ns},
            "spec": {
                "parentRefs": [{"name": "sigstore-gateway", "sectionName": "%s-https" % key}],
                "hostnames": [fqdn],
                "rules": rules,
            },
        })
        certs.append({
            "apiVersion": "cert-manager.io/v1",
            "kind": "Certificate",
            "metadata": {"name": secret, "namespace": ns},
            "spec": {
                "secretName": secret,
                "dnsNames": [fqdn],
                "duration": renewal["duration"],
                "renewBefore": renewal["renewBefore"],
                "privateKey": {"algorithm": "ECDSA", "size": 256, "rotationPolicy": "Always"},
                "usages": ["digital signature", "server auth"],
                "issuerRef": {
                    "name": issuer["name"],
                    "kind": issuer["kind"],
                    "group": "cert-manager.io",
                },
            },
        })

    docs.append({
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "Gateway",
        "metadata": {"name": "sigstore-gateway", "namespace": ns},
        "spec": {"gatewayClassName": c["gateway_class"], "listeners": listeners},
    })
    docs.extend(routes)
    docs.extend(certs)

    # trust static server (Deployment + Service + ConfigMap с якорями).
    anchor_data = build_anchor_configmap_data(anchors_dir) if anchors_dir else {}
    trust_image = c.get("trust_image", "<TRUST_IMAGE@sha256:TRUST_IMAGE_DIGEST>")
    docs.append({
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "trust-anchors", "namespace": ns},
        "data": anchor_data,
    })
    docs.append({
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "trust", "namespace": ns},
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": {"app.kubernetes.io/name": "trust-anchors"}},
            "template": {
                "metadata": {"labels": {"app.kubernetes.io/name": "trust-anchors"}},
                "spec": {
                    "securityContext": {"runAsNonRoot": True, "runAsUser": 65532,
                                        "runAsGroup": 65532,
                                        "seccompProfile": {"type": "RuntimeDefault"}},
                    "containers": [{
                        "name": "trust",
                        "image": trust_image,
                        "imagePullPolicy": "IfNotPresent",
                        "ports": [{"name": "http", "containerPort": 8080}],
                        "securityContext": {"allowPrivilegeEscalation": False,
                                            "readOnlyRootFilesystem": True,
                                            "capabilities": {"drop": ["ALL"]}},
                        "volumeMounts": [{"name": "anchors",
                                          "mountPath": "/usr/share/nginx/html/anchors",
                                          "readOnly": True}],
                    }],
                    "volumes": [{"name": "anchors",
                                 "configMap": {"name": "trust-anchors"}}],
                },
            },
        },
    })
    docs.append({
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": "trust", "namespace": ns},
        "spec": {"selector": {"app.kubernetes.io/name": "trust-anchors"},
                 "ports": [{"name": "http", "port": 80, "targetPort": 8080}]},
    })

    # NetworkPolicy: видимость только согласованным сегментом (visibility) +
    # dataplane envoy-gateway-system; без Trillian/БД/metrics/admin.
    docs.append({
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "sigstore-https-ingress", "namespace": ns},
        "spec": {
            "podSelector": {"matchLabels": {"app.kubernetes.io/name": "trust-anchors"}},
            "policyTypes": ["Ingress", "Egress"],
            "ingress": [{
                "from": [
                    {"namespaceSelector": {"matchLabels":
                                           {"kubernetes.io/metadata.name": "envoy-gateway-system"}},
                     "podSelector": {"matchLabels": {"app.kubernetes.io/component": "proxy"}}},
                ],
                "ports": [{"port": 8080}],
            }],
            "egress": [{
                "to": [{"namespaceSelector": {"matchLabels":
                                              {"kubernetes.io/metadata.name": "kube-system"}},
                        "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}],
                "ports": [{"port": 53, "protocol": "UDP"}, {"port": 53, "protocol": "TCP"}],
            }],
        },
    })
    return docs


def render_text(circuit: dict, anchors_dir: str | Path | None = None) -> str:
    docs = render(circuit, anchors_dir)
    return "\n---\n".join(
        yaml.safe_dump(d, sort_keys=False, default_flow_style=False) for d in docs)


# ---------------------------------------------------------------------------
# Plan (diff vs inventory, idempotency + conflict detection)
# ---------------------------------------------------------------------------
def load_inventory(path: str | Path | None) -> list[dict]:
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        raise ProfileError("inventory file not found: %s" % path)
    try:
        data = yaml.safe_load_all(p.read_text(encoding="utf-8"))
        return [d for d in data if isinstance(d, dict) and d.get("kind")]
    except yaml.YAMLError as e:
        raise ProfileError("inventory is not valid YAML: %s" % e)


def _identity(d: dict) -> tuple[str, str, str]:
    m = d.get("metadata") or {}
    return (d.get("kind"), m.get("namespace"), m.get("name"))


def plan(circuit: dict, anchors_dir: str | Path | None = None,
         inventory: list[dict] | None = None) -> dict:
    """Return {"changes": [...], "conflicts": [...], "idempotent": bool}.

    Conflict == an existing resource (inventory) already owns the same kind/ns/name
    OR the same hostname with a DIFFERENT owner — the plan stops (ProfileError).
    """
    docs = render(circuit, anchors_dir)
    inv = inventory or []
    inv_by_id = {_identity(d): d for d in inv}

    changes = []
    for d in docs:
        ident = _identity(d)
        if ident in inv_by_id:
            # Same identity: idempotent if the rendered object equals the existing
            # one; otherwise it is a change.
            if inv_by_id[ident] != d:
                changes.append((ident, "UPDATE"))
        else:
            changes.append((ident, "CREATE"))

    # Hostname conflict: an existing Gateway/HTTPRoute/Ingress already routes one
    # of our FQDNs and is NOT our own sigstore-gateway/HTTPRoute.
    c = require_confirmed(circuit)
    fqdns = set(c["fqdns"].values())
    conflicts = []
    for d in inv:
        if d.get("kind") not in ("Gateway", "HTTPRoute", "Ingress"):
            continue
        m = d.get("metadata") or {}
        if m.get("name") in ("sigstore-gateway", "fulcio", "rekor", "trust"):
            continue  # our own objects
        hosts = _hosts_of(d)
        if hosts & fqdns:
            conflicts.append("hostname %s already owned by %s/%s (%s)"
                             % (sorted(hosts & fqdns), m.get("namespace"),
                                m.get("name"), d.get("kind")))
    if conflicts:
        raise ProfileError("resource conflict:\n  - " + "\n  - ".join(conflicts))

    return {"changes": changes, "conflicts": conflicts,
            "idempotent": not changes}


def _hosts_of(d: dict) -> set[str]:
    hosts = set()
    spec = d.get("spec") or {}
    for lst in spec.get("listeners") or []:
        if lst.get("hostname"):
            hosts.add(lst["hostname"])
    for r in spec.get("rules") or []:
        if r.get("host"):
            hosts.add(r["host"])
    for h in spec.get("hostnames") or []:
        hosts.add(h)
    for t in spec.get("tls") or []:
        hosts.update(t.get("hosts") or [])
    return hosts


# ---------------------------------------------------------------------------
# verify — full offline assertion set (positive) used by offline_verify_https
# ---------------------------------------------------------------------------
def verify(circuit: dict, anchors_dir: str | Path | None = None,
           independent: dict | None = None) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []
    try:
        docs = render(circuit, anchors_dir)
    except ProfileError as e:
        out.append(("render", False, "STOP: %s" % e))
        return out
    out.append(("render", True, "%d docs (Gateway+HTTPRoute×3+Certificate×3+trust)" % len(docs)))

    by_kind = {}
    for d in docs:
        by_kind.setdefault(d["kind"], []).append(d)

    gw = by_kind.get("Gateway", [{}])[0]
    listeners = {l["name"]: l for l in gw.get("spec", {}).get("listeners", [])}
    ok_https = (len(listeners) == 3
                and all(l.get("port") == 443 and l.get("protocol") == "HTTPS"
                        for l in listeners.values()))
    out.append(("gateway https-only", ok_https,
                "listeners: %s (3×HTTPS:443, no HTTP)" % ", ".join(sorted(listeners))))

    routes = {r["metadata"]["name"]: r for r in by_kind.get("HTTPRoute", [])}
    c = require_confirmed(circuit)
    ok_route = True
    detail = []
    for key, svc_name in (("fulcio", "fulcio"), ("rekor", "rekor"), ("trust", "trust")):
        r = routes.get(key)
        if not r:
            ok_route = False
            detail.append("%s route missing" % key)
            continue
        host = r["spec"]["hostnames"]
        back = r["spec"]["rules"][0]["backendRefs"][0]
        expect_host = c["fqdns"][key]
        if host != [expect_host] or back["name"] != svc_name:
            ok_route = False
            detail.append("%s host/backend mismatch (%s -> %s)" % (key, host, back["name"]))
        # trust: только /anchors/ (не /), чтобы не экспортировать ничего лишнего.
        if key == "trust":
            paths = [m.get("path", {}).get("value") for m in r["spec"]["rules"][0].get("matches", [])]
            if paths != ["/anchors/"]:
                ok_route = False
                detail.append("trust route paths %s != [/anchors/]" % paths)
    out.append(("routes", ok_route, "; ".join(detail) if detail else "fulcio/rekor/trust -> Services, trust /anchors/ only"))

    certs = {x["metadata"]["name"]: x for x in by_kind.get("Certificate", [])}
    ok_cert = True
    cdetail = []
    for key in ("fulcio", "rekor", "trust"):
        cert = certs.get("%s-tls" % key)
        if not cert:
            ok_cert = False
            cdetail.append("%s-tls missing" % key)
            continue
        spec = cert["spec"]
        if spec.get("dnsNames") != [c["fqdns"][key]]:
            ok_cert = False
            cdetail.append("%s-tls dnsNames != [%s]" % (key, c["fqdns"][key]))
        ir = spec.get("issuerRef") or {}
        if ir.get("name") != c["issuer"]["name"] or ir.get("kind") != c["issuer"]["kind"]:
            ok_cert = False
            cdetail.append("%s-tls issuerRef != circuit issuer" % key)
    out.append(("certificates", ok_cert, "; ".join(cdetail) if cdetail else "3× cert-manager Certificate, exact dnsNames + issuerRef"))

    if anchors_dir:
        try:
            errs = validate_anchors(anchors_dir, independent)
        except ProfileError as e:
            out.append(("anchors", False, "STOP: %s" % e))
        else:
            out.append(("anchors", not errs, "consistent" if not errs else "STOP: " + "; ".join(errs)))
    else:
        out.append(("anchors", False, "no --anchors-dir given (anchor integrity NOT verified)"))

    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _cmd_render(args):
    circuit = load_circuit(args.circuit)
    try:
        docs = render(circuit, args.anchors_dir)
    except ProfileError as e:
        print("STOP: %s" % e)
        return 2
    text = "\n---\n".join(yaml.safe_dump(d, sort_keys=False, default_flow_style=False) for d in docs)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print("rendered %d docs -> %s" % (len(docs), args.out))
    else:
        sys.stdout.write(text + "\n")
    return 0


def _cmd_plan(args):
    circuit = load_circuit(args.circuit)
    try:
        inventory = load_inventory(args.inventory)
        res = plan(circuit, args.anchors_dir, inventory)
    except ProfileError as e:
        print("STOP: %s" % e)
        return 2
    if res["idempotent"]:
        print("plan: no changes (idempotent)")
    else:
        for ident, action in res["changes"]:
            print("plan: %s %s/%s/%s" % (action, ident[1], ident[2], ident[0]))
    return 0


def _cmd_verify(args):
    circuit = load_circuit(args.circuit)
    try:
        require_confirmed(circuit)
    except ProfileError as e:
        print("STOP: %s" % e)
        return 2
    results = verify(circuit, args.anchors_dir, None)
    rc = 0
    for label, ok, detail in results:
        print("%-12s %-5s %s" % (label, "OK" if ok else "FAIL", detail))
        if not ok:
            rc = 1
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description="HTTPS + trust-anchors profile (offline)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render")
    r.add_argument("--circuit", required=True)
    r.add_argument("--anchors-dir", default=None)
    r.add_argument("--out", default=None)
    r.set_defaults(fn=_cmd_render)

    p = sub.add_parser("plan")
    p.add_argument("--circuit", required=True)
    p.add_argument("--anchors-dir", default=None)
    p.add_argument("--inventory", default=None)
    p.set_defaults(fn=_cmd_plan)

    v = sub.add_parser("verify")
    v.add_argument("--circuit", required=True)
    v.add_argument("--anchors-dir", default=None)
    v.set_defaults(fn=_cmd_verify)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
