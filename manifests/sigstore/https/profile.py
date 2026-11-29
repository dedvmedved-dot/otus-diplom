#!/usr/bin/env python3
"""HTTPS route + trust-anchor publication profile for the private Sigstore.

Наряд #203 (спецификация #200). Роль: engineer. Статус: ПОДГОТОВКА — профиль
НЕ применяется к кластеру до ответа владельца по контуру (PR #198) и admission
с оператором (#162). Всё ниже — offline (без сети, без кластера); «успешный
render» НЕ является развёртыванием.

Профиль параметризуется ЕДИНСТВЕННЫМ источником `circuit.yaml` (подтверждённый
контур, имена сервисов/портов действующего развёртывания PR #184, класс/listener
входа, issuerRef, политика доступа/продления, видимость). Без значений секретов.

Доверие к якорям (#207 п.1): эталон НЕ берётся из проверяемого манифеста. Есть
отдельный заранее доверенный реестр/проверенные TUF-метаданные — запись
`trusted record` (`--independent`), которая привязывает ВСЕ роли (fulcio-root /
fulcio-intermediate / rekor), версии и DER-отпечатки. Манифест якорей несёт
только id/version независимого источника (документация), а не отпечатки.

Режимы (fail-closed: любое незаданное значение / чужой CA / изменённый якорь ->
ненулевой exit + STOP):

  python3 profile.py render --circuit circuit.yaml [--anchors-dir anchors] \
      [--independent trusted.json] [--out DIR]
  python3 profile.py plan   --circuit circuit.yaml [--anchors-dir anchors] \
      [--independent trusted.json] [--inventory FILE]
  python3 profile.py verify --circuit circuit.yaml --anchors-dir anchors \
      --independent trusted.json
  python3 profile.py self-test

`render`/`plan` вызывают validate_anchors (несоответствие якорей -> STOP).
`verify` ТРЕБУЕТ отдельный доверенный реестр `--independent`; без него якоря
не считаются проверенными (BLOCKED — доверие при первом обращении не
устанавливается).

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
import ipaddress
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

# Допустимые имена файлов (allowlist) и формат по роли (#207 п.2): строгая
# привязка «роль -> имя -> формат -> тип PEM-блока»; произвольные имена
# отклоняются.
ANCHOR_NAME_ALLOWLIST = {
    "fulcio-root": "fulcio-root.pem",
    "fulcio-intermediate": "fulcio-intermediate.pem",
    "rekor": "rekor.pem",
}
ANCHOR_FORMAT = {
    "fulcio-root": "x509-pem",
    "fulcio-intermediate": "x509-pem",
    "rekor": "spki-pem",
}
EXPECTED_PEM_BLOCK = {
    "x509-pem": "CERTIFICATE",
    "spki-pem": "PUBLIC KEY",
}
PRIVATE_KEY_BLOCKS = (
    "PRIVATE KEY", "ENCRYPTED PRIVATE KEY", "RSA PRIVATE KEY",
    "EC PRIVATE KEY", "DSA PRIVATE KEY", "OPENSSH PRIVATE KEY",
)

ANCHOR_MANIFEST_MEDIA_TYPE = "application/vnd.otus-diplom.sigstore-anchor-manifest+json;version=1"
ANCHOR_POINTER_MEDIA_TYPE = "application/vnd.otus-diplom.sigstore-anchor-pointer+json;version=1"
TRUSTED_RECORD_MEDIA_TYPE = "application/vnd.otus-diplom.sigstore-trusted-record+json;version=1"

MANAGED_BY_LABEL = "app.kubernetes.io/managed-by"
MANAGED_BY_VALUE = "sigstore-https-profile"

_PLACEHOLDER_RE = re.compile(r"<[^>]+>")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PEM_BEGIN_RE = re.compile(rb"-----BEGIN ([^-]+)-----")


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
    try:
        return base64.b64decode(re.sub(rb"\s+", b"", m.group(1)))
    except Exception as e:  # noqa: BLE001
        raise ProfileError("PEM body is not valid base64: %s" % e) from e


def pem_block_type(pem: bytes) -> str:
    """Return the PEM block label (e.g. CERTIFICATE / PUBLIC KEY / PRIVATE KEY)."""
    m = _PEM_BEGIN_RE.search(pem)
    if not m:
        raise ProfileError("not a readable PEM (BEGIN marker missing)")
    return m.group(1).decode("ascii", "replace").strip()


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


def cert_subject(pem: bytes) -> str:
    """Subject DN of an X.509 cert (openssl x509 -noout -subject), offline."""
    with tempfile.TemporaryDirectory(prefix="profile-subj-") as td:
        f = Path(td) / "cert.pem"
        f.write_bytes(pem)
        r = subprocess.run(["openssl", "x509", "-noout", "-subject", "-in", str(f)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise ProfileError("cert is not parseable by openssl x509: %s"
                               % (r.stderr.strip()))
        return r.stdout.strip()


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
    # #207 п.4: TLS issuer должен быть cert-manager ClusterIssuer/Issuer (TLS CA),
    # НЕ Fulcio CA. Неподдерживаемые kind отклоняются.
    if issuer.get("kind") not in (None, "ClusterIssuer", "Issuer"):
        errs.append("circuit.issuer.kind must be ClusterIssuer or Issuer (TLS CA, "
                    "not the Fulcio CA)")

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

    # #207 п.4: ограничение сегмента видимости — строго валидный CIDR.
    vis = c.get("visibility")
    errs += _unset("circuit.visibility", vis)
    if isinstance(vis, str) and vis and not _PLACEHOLDER_RE.search(vis):
        try:
            ipaddress.ip_network(vis, strict=False)
        except ValueError:
            errs.append("circuit.visibility must be a valid IPv4/IPv6 CIDR (segment)")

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
    current = d / "current.json"
    if current.is_file():
        try:
            ptr = json.loads(current.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ProfileError("current.json is not valid JSON: %s" % e)
        ver = ptr.get("version")
        if not isinstance(ver, str) or not ver:
            raise ProfileError("current.json lacks a string 'version'")
        if not _SAFE_VERSION_RE.match(ver):
            raise ProfileError("current.json version %r is not a safe path segment" % ver)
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


def _validate_manifest_schema(manifest: dict, ver_name: str) -> list[str]:
    """Strict schema for manifest.json (#207 п.1/п.2)."""
    errs: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest is not a JSON object"]
    if manifest.get("mediaType") != ANCHOR_MANIFEST_MEDIA_TYPE:
        errs.append("manifest mediaType != %s" % ANCHOR_MANIFEST_MEDIA_TYPE)
    version = manifest.get("version")
    if not isinstance(version, str) or not version:
        errs.append("manifest.version must be a non-empty string")
    elif version != ver_name:
        errs.append("manifest.version %r != directory %r" % (version, ver_name))

    anchors = manifest.get("anchors")
    if not isinstance(anchors, list) or not anchors:
        errs.append("manifest.anchors must be a non-empty list")
    else:
        seen: set[str] = set()
        for a in anchors:
            if not isinstance(a, dict):
                errs.append("anchor entry is not an object: %r" % (a,))
                continue
            role = a.get("role")
            name = a.get("name")
            fmt = a.get("format")
            sha = a.get("sha256")
            fp = a.get("derSha256Fingerprint")
            if role not in ANCHOR_ROLES:
                errs.append("anchor role %r not in %s" % (role, sorted(ANCHOR_ROLES)))
            if name != ANCHOR_NAME_ALLOWLIST.get(role):
                errs.append("anchor %s: name %r != allowlist %r (unsupported file name)"
                            % (role, name, ANCHOR_NAME_ALLOWLIST.get(role)))
            if fmt != ANCHOR_FORMAT.get(role):
                errs.append("anchor %s: format %r != %r" % (role, fmt, ANCHOR_FORMAT.get(role)))
            if not (isinstance(sha, str) and _HEX64_RE.match(sha)):
                errs.append("anchor %s: sha256 must be 64 hex" % role)
            if not (isinstance(fp, str) and _HEX64_RE.match(fp)):
                errs.append("anchor %s: derSha256Fingerprint must be 64 hex" % role)
            if role in seen:
                errs.append("duplicate role %s in manifest.anchors" % role)
            seen.add(role)
        if seen != set(ANCHOR_ROLES):
            errs.append("manifest anchors roles %s != required %s"
                        % (sorted(seen), sorted(ANCHOR_ROLES)))

    revoked = manifest.get("revoked")
    if revoked is not None and not isinstance(revoked, list):
        errs.append("manifest.revoked must be a list of roles/fingerprints")
    overlap = manifest.get("overlapWith")
    if overlap is not None and not isinstance(overlap, list):
        errs.append("manifest.overlapWith must be a list of version strings")

    src = manifest.get("independentSource")
    if not isinstance(src, dict) or not isinstance(src.get("id"), str) or not src.get("id") \
            or not isinstance(src.get("version"), str) or not src.get("version"):
        errs.append("manifest.independentSource must carry id+version (documentation only; "
                    "fingerprints come from the separate trusted record)")
    return errs


def validate_trusted_record(record: dict) -> list[str]:
    """Strict schema for the separate pre-trusted record (#207 п.1)."""
    errs: list[str] = []
    if not isinstance(record, dict):
        return ["trusted record is not a JSON object"]
    if record.get("mediaType") != TRUSTED_RECORD_MEDIA_TYPE:
        errs.append("trusted record mediaType != %s" % TRUSTED_RECORD_MEDIA_TYPE)
    if not isinstance(record.get("id"), str) or not record.get("id"):
        errs.append("trusted record id missing")
    if not isinstance(record.get("version"), str) or not record.get("version"):
        errs.append("trusted record version missing")
    fps = record.get("pinnedFingerprints")
    if not isinstance(fps, dict):
        errs.append("trusted record pinnedFingerprints missing (must bind ALL roles)")
    else:
        for role in ANCHOR_ROLES:
            fp = fps.get(role)
            if not (isinstance(fp, str) and _HEX64_RE.match(fp)):
                errs.append("trusted record pinnedFingerprints.%s must be 64 hex" % role)
    return errs


def _all_version_manifests(anchors_dir: str | Path) -> dict[str, dict]:
    """Map version -> manifest.json for every published version dir on disk."""
    root = Path(anchors_dir)
    out: dict[str, dict] = {}
    for d in root.iterdir():
        if not d.is_dir() or not _SAFE_VERSION_RE.match(d.name):
            continue
        mf = d / "manifest.json"
        if mf.is_file():
            try:
                out[d.name] = json.loads(mf.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                out[d.name] = {}  # caller reports it via schema/load errors
    return out


def validate_anchors(anchors_dir: str | Path,
                     independent: dict | None = None) -> list[str]:
    """Return STOP reasons (empty == anchors fully consistent).

    independent: the SEPARATE pre-trusted record (verified TUF metadata / key
    registry), schema `validate_trusted_record`. It is the ONLY authority for the
    expected fingerprints — the manifest's own `independentSource` carries only
    id/version documentation and is NOT trusted for fingerprints (#207 п.1).
    When None, the self-consistency checks still run but the independent binding
    is NOT performed (callers that publish must pass a record).
    """
    errs: list[str] = []
    manifest, ver_dir = load_anchor_manifest(anchors_dir)
    errs += _validate_manifest_schema(manifest, ver_dir.name)

    anchors = manifest.get("anchors") or []
    revoked = set(manifest.get("revoked") or [])
    files: dict[str, bytes] = {}
    by_role: dict[str, dict] = {}

    for a in anchors:
        if not isinstance(a, dict):
            continue
        role = a.get("role")
        name = a.get("name")
        if not isinstance(role, str) or not isinstance(name, str):
            errs.append("anchor missing role/name: %r" % (a,))
            continue
        if role in revoked or a.get("derSha256Fingerprint") in revoked:
            errs.append("anchor role/fingerprint %s is revoked and MUST NOT be published" % role)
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
            block = pem_block_type(data)
        except ProfileError as e:
            errs.append("anchor %s not readable PEM: %s" % (name, e))
            continue
        if expect_fp != actual_fp:
            errs.append("anchor %s DER fingerprint mismatch (manifest %s != file %s)"
                        % (name, expect_fp, actual_fp))
        # Strict PEM type + private-key rejection (#207 п.1).
        if block in PRIVATE_KEY_BLOCKS:
            errs.append("anchor %s is a PRIVATE KEY block (%s) — never publish" % (name, block))
        if role in ANCHOR_FORMAT:
            expect_block = EXPECTED_PEM_BLOCK[ANCHOR_FORMAT[role]]
            if block != expect_block:
                errs.append("anchor %s PEM block %r != expected %r for format %s"
                            % (name, block, expect_block, ANCHOR_FORMAT[role]))

    # Fulcio chain root -> intermediate by ROLE (not literal filename, #207 п.1).
    root_a = by_role.get("fulcio-root")
    intm_a = by_role.get("fulcio-intermediate")
    if root_a and intm_a:
        root_f = files.get(root_a.get("name"))
        intm_f = files.get(intm_a.get("name"))
        if root_f is not None and intm_f is not None:
            ok, detail = verify_fulcio_chain(root_f, intm_f)
            if not ok:
                errs.append("Fulcio chain root->intermediate does NOT verify: %s" % detail)

    # Overlap versions must exist and be self-consistent (#207 п.2).
    overlap = manifest.get("overlapWith") or []
    for v in overlap:
        if not isinstance(v, str) or not _SAFE_VERSION_RE.match(v):
            errs.append("overlap version %r is not a safe version" % v)
            continue
        ov = ver_dir.parent / v / "manifest.json"
        if not ov.is_file():
            errs.append("overlap version %r manifest missing (version overlap broken)" % v)
            continue
        try:
            ov_manifest = json.loads(ov.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            errs.append("overlap version %r manifest invalid JSON: %s" % (v, e))
            continue
        errs += ["overlap %s: %s" % (v, e) for e in _validate_manifest_schema(ov_manifest, v)]
        # a revoked anchor in the CURRENT manifest must not overlap a version that
        # re-publishes it.
        for oa in ov_manifest.get("anchors") or []:
            if oa.get("role") in revoked or oa.get("derSha256Fingerprint") in revoked:
                errs.append("overlap version %r re-publishes a revoked anchor %s"
                            % (v, oa.get("role")))

    # Rollback prohibition: no current anchor may reuse a fingerprint revoked in
    # the trusted history of ANY published version (#207 п.2).
    hist_revoked: set[str] = set()
    for v, m in _all_version_manifests(anchors_dir).items():
        for r in m.get("revoked") or []:
            if isinstance(r, str) and _HEX64_RE.match(r):
                hist_revoked.add(r)
    for a in anchors:
        if isinstance(a, dict) and a.get("derSha256Fingerprint") in hist_revoked:
            errs.append("anchor %s rolls back to a revoked key fingerprint (history)"
                        % a.get("role"))

    # Independent binding (#207 п.1): compare against the SEPARATE trusted record.
    if independent is not None:
        errs += validate_trusted_record(independent)
        if not validate_trusted_record(independent):
            src = manifest.get("independentSource") or {}
            if src.get("id") != independent.get("id"):
                errs.append("independentSource.id %r != trusted record id %r"
                            % (src.get("id"), independent.get("id")))
            if src.get("version") != independent.get("version"):
                errs.append("independentSource.version %r != trusted record version %r"
                            % (src.get("version"), independent.get("version")))
            fps = independent.get("pinnedFingerprints") or {}
            for role in ANCHOR_ROLES:
                a = by_role.get(role)
                pinned = fps.get(role)
                fname = ANCHOR_NAME_ALLOWLIST.get(role)
                if a is None:
                    errs.append("role %s missing in manifest anchors" % role)
                    continue
                if a.get("derSha256Fingerprint") != pinned:
                    errs.append("foreign CA: pinned %s fingerprint %s != published %s"
                                % (role, pinned, a.get("derSha256Fingerprint")))
                if fname in files and pinned != der_fingerprint(files[fname]):
                    errs.append("foreign CA: pinned %s fingerprint != computed fingerprint of %s"
                                % (role, fname))

    return errs


# ---------------------------------------------------------------------------
# ConfigMap packaging (verified public set only, flat keys + projection items)
# ---------------------------------------------------------------------------
def build_anchor_configmap(anchors_dir: str | Path) -> tuple[dict[str, str], list[dict]]:
    """Package ONLY the verified public anchor set into a ConfigMap.

    Returns (data, projection_items) where `data` uses FLAT Kubernetes-safe keys
    (no `/`) and `projection_items` maps them to `/anchors/<version>/<file>` paths
    via a volume `items` projection (#207 п.2). Only files named in the manifest's
    `anchors` + `manifest.json` + `current.json` (current AND overlap versions)
    are read — never arbitrary files in the directory.
    """
    manifest, ver_dir = load_anchor_manifest(anchors_dir)
    root = Path(anchors_dir)
    ver = manifest["version"]
    data: dict[str, str] = {}
    items: list[dict] = []

    cur = root / "current.json"
    data["current.json"] = cur.read_text(encoding="utf-8")
    items.append({"key": "current.json", "path": "current.json"})

    versions = [ver] + [v for v in (manifest.get("overlapWith") or []) if isinstance(v, str)]
    for v in versions:
        vmanifest = manifest if v == ver else json.loads(
            (root / v / "manifest.json").read_text(encoding="utf-8"))
        # manifest.json of the version
        mkey = "%s.manifest.json" % v
        data[mkey] = json.dumps(vmanifest, indent=2) + "\n"
        items.append({"key": mkey, "path": "%s/manifest.json" % v})
        # ONLY the allowlisted anchor files listed in that version's manifest.
        for a in vmanifest.get("anchors") or []:
            name = a.get("name")
            if name != ANCHOR_NAME_ALLOWLIST.get(a.get("role")):
                continue  # schema validation above rejects these; skip defensively
            key = "%s.%s" % (v, name)
            data[key] = (root / v / name).read_text(encoding="utf-8")
            items.append({"key": key, "path": "%s/%s" % (v, name)})
    return data, items


# ---------------------------------------------------------------------------
# Render (Gateway API + cert-manager + trust static server)
# ---------------------------------------------------------------------------
def _labels(extra: dict | None = None) -> dict:
    l = {MANAGED_BY_LABEL: MANAGED_BY_VALUE}
    if extra:
        l.update(extra)
    return l


def _backend_ref(svc: dict, route_ns: str) -> dict:
    """BackendRef honouring the service namespace (#207 п.4)."""
    ref = {"name": svc["name"], "port": svc["port"]}
    if svc.get("namespace") and svc["namespace"] != route_ns:
        ref["namespace"] = svc["namespace"]
    return ref


def render(circuit: dict, anchors_dir: str | Path | None = None,
           independent: dict | None = None) -> list[dict]:
    c = require_confirmed(circuit)
    ns = c["namespace"]
    fqdns = c["fqdns"]
    issuer = c["issuer"]
    renewal = c["tls_renewal"]
    svc = c["services"]
    docs: list[dict] = []

    # render/plan MUST validate anchors before packaging (#207 п.2).
    if anchors_dir:
        errs = validate_anchors(anchors_dir, independent)
        if errs:
            raise ProfileError("anchors inconsistent:\n  - " + "\n  - ".join(errs))

    listeners = []
    routes = []
    certs = []
    for key in ("fulcio", "rekor", "trust"):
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
        # fulcio/rekor: whole-path route to their Service.
        rules = [{
            "matches": [{"path": {"type": "PathPrefix", "value": "/"}}],
            "backendRefs": [_backend_ref(svc[key], ns)],
        }]
        # trust: ONLY static public files /anchors/ via GET/HEAD (#207 п.4); any
        # other method or path does not match -> 404 (no admin/DB/metrics export).
        if key == "trust":
            rules = [{
                "matches": [
                    {"path": {"type": "PathPrefix", "value": "/anchors/"}, "method": "GET"},
                    {"path": {"type": "PathPrefix", "value": "/anchors/"}, "method": "HEAD"},
                ],
                "backendRefs": [_backend_ref(svc[key], ns)],
            }]
        routes.append({
            "apiVersion": "gateway.networking.k8s.io/v1",
            "kind": "HTTPRoute",
            "metadata": {"name": key, "namespace": ns, "labels": _labels()},
            "spec": {
                "parentRefs": [{"name": "sigstore-gateway", "sectionName": "%s-https" % key}],
                "hostnames": [fqdn],
                "rules": rules,
            },
        })
        certs.append({
            "apiVersion": "cert-manager.io/v1",
            "kind": "Certificate",
            "metadata": {"name": secret, "namespace": ns, "labels": _labels()},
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
        "metadata": {"name": "sigstore-gateway", "namespace": ns, "labels": _labels()},
        "spec": {"gatewayClassName": c["gateway_class"], "listeners": listeners},
    })
    docs.extend(routes)
    docs.extend(certs)

    # ReferenceGrant for any cross-namespace backend (#207 п.4).
    grants: set[tuple[str, str]] = set()
    for key in ("fulcio", "rekor", "trust"):
        bns = svc[key].get("namespace")
        if bns and bns != ns:
            grants.add((bns, svc[key]["name"]))
    for bns, bname in sorted(grants):
        docs.append({
            "apiVersion": "gateway.networking.k8s.io/v1beta1",
            "kind": "ReferenceGrant",
            "metadata": {"name": "sigstore-allow-%s" % bname, "namespace": bns,
                         "labels": _labels()},
            "spec": {
                "from": [{"group": "gateway.networking.k8s.io", "kind": "HTTPRoute",
                          "namespace": ns}],
                "to": [{"group": "", "kind": "Service", "name": bname}],
            },
        })

    # trust static server (Deployment + Service + ConfigMap с якорями).
    if anchors_dir:
        cm_data, cm_items = build_anchor_configmap(anchors_dir)
    else:
        cm_data, cm_items = {}, []
    trust_image = c.get("trust_image", "<TRUST_IMAGE@sha256:TRUST_IMAGE_DIGEST>")
    docs.append({
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "trust-anchors", "namespace": ns, "labels": _labels()},
        "data": cm_data,
    })
    trust_volume = {"name": "anchors", "configMap": {"name": "trust-anchors"}}
    if cm_items:
        trust_volume["configMap"]["items"] = cm_items
    docs.append({
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "trust", "namespace": ns, "labels": _labels()},
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": {"app.kubernetes.io/name": "trust-anchors"}},
            "template": {
                "metadata": {"labels": _labels({"app.kubernetes.io/name": "trust-anchors"})},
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
                    "volumes": [trust_volume],
                },
            },
        },
    })
    # Service port derived from the circuit (NOT hardcoded trust:80, #207 п.4).
    docs.append({
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": svc["trust"]["name"], "namespace": ns, "labels": _labels()},
        "spec": {"selector": {"app.kubernetes.io/name": "trust-anchors"},
                 "ports": [{"name": "http", "port": svc["trust"]["port"],
                            "targetPort": 8080}]},
    })

    # NetworkPolicy: pod-level visibility of the trust pod — only the Envoy data
    # plane (proxy) may reach it; egress only to cluster DNS. The CLIENT segment
    # is enforced at the Gateway L7 by the SecurityPolicy below (#207 п.4).
    docs.append({
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": {"name": "sigstore-https-ingress", "namespace": ns, "labels": _labels()},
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

    # Client visibility segment (spec #200 п.2): restrict clients to the agreed
    # CIDR at the Gateway L7 (client IP preserved via externalTrafficPolicy Local).
    docs.append({
        "apiVersion": "gateway.envoyproxy.io/v1alpha1",
        "kind": "SecurityPolicy",
        "metadata": {"name": "sigstore-client-visibility", "namespace": ns, "labels": _labels()},
        "spec": {
            "targetRefs": [{"group": "gateway.networking.k8s.io", "kind": "Gateway",
                            "name": "sigstore-gateway"}],
            "ipBlock": {"cidr": c["visibility"]},
        },
    })
    return docs


def render_text(circuit: dict, anchors_dir: str | Path | None = None,
                independent: dict | None = None) -> str:
    docs = render(circuit, anchors_dir, independent)
    return "\n---\n".join(
        yaml.safe_dump(d, sort_keys=False, default_flow_style=False) for d in docs)


# ---------------------------------------------------------------------------
# Plan (diff vs inventory, idempotency + conflict/ownership detection)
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


def _is_owned(d: dict) -> bool:
    labels = (d.get("metadata") or {}).get("labels") or {}
    return labels.get(MANAGED_BY_LABEL) == MANAGED_BY_VALUE


def plan(circuit: dict, anchors_dir: str | Path | None = None,
         inventory: list[dict] | None = None,
         independent: dict | None = None) -> dict:
    """Return {"changes": [...], "conflicts": [...], "idempotent": bool}.

    Ownership (#207 п.3): a pre-existing object with the SAME kind/ns/name is an
    UPDATE only when it carries our managed-by label; otherwise it is a FOREIGN
    owner and the plan stops. Hostname conflict check excludes our own objects by
    namespace+kind+name, not by bare name.
    """
    docs = render(circuit, anchors_dir, independent)
    c = require_confirmed(circuit)
    ns = c["namespace"]
    inv = inventory or []
    inv_by_id = {_identity(d): d for d in inv}

    changes = []
    conflicts = []
    for d in docs:
        ident = _identity(d)
        existing = inv_by_id.get(ident)
        if existing is not None:
            if not _is_owned(existing):
                conflicts.append("identity %s/%s/%s already owned by a FOREIGN object "
                                 "(no %s=%s label) — not ours, STOP"
                                 % (ident[1], ident[2], ident[0],
                                    MANAGED_BY_LABEL, MANAGED_BY_VALUE))
                continue
            if existing != d:
                changes.append((ident, "UPDATE"))
        else:
            changes.append((ident, "CREATE"))

    # Contour mismatch (#207 п.3): our own managed-by objects must live in the
    # circuit namespace; a same-kind/same-name object in a DIFFERENT namespace is
    # a foreign contour.
    own_names = {d.get("metadata", {}).get("name") for d in docs}
    for d in inv:
        m = d.get("metadata") or {}
        if _is_owned(d) and m.get("namespace") not in (None, ns):
            conflicts.append("our managed object %s/%s/%s lives in foreign namespace %r "
                             "(contour mismatch)"
                             % (d.get("kind"), m.get("name"), ns, m.get("namespace")))
        elif (d.get("kind") in ("Gateway", "HTTPRoute") and m.get("namespace") != ns
              and m.get("name") in own_names and not _is_owned(d)):
            conflicts.append("object %s/%s in namespace %r shadows our own %s/%s (foreign contour)"
                             % (d.get("kind"), m.get("name"), m.get("namespace"),
                                d.get("kind"), m.get("name")))

    # Hostname conflict: a foreign Gateway/HTTPRoute/Ingress already routes one of
    # our FQDNs. Exclude ONLY our own objects (namespace+kind+name+ownership).
    fqdns = set(c["fqdns"].values())
    for d in inv:
        if d.get("kind") not in ("Gateway", "HTTPRoute", "Ingress"):
            continue
        m = d.get("metadata") or {}
        if m.get("namespace") == ns and m.get("name") in ("sigstore-gateway", "fulcio",
                                                          "rekor", "trust") and _is_owned(d):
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
def _route_methods(r: dict) -> list[str]:
    ms = []
    for m in (r.get("spec", {}).get("rules") or [{}])[0].get("matches", []):
        if m.get("method"):
            ms.append(m["method"])
    return ms


def _route_paths(r: dict) -> list[str]:
    return [m.get("path", {}).get("value")
            for m in (r.get("spec", {}).get("rules") or [{}])[0].get("matches", [])
            if m.get("path", {}).get("value")]


def verify(circuit: dict, anchors_dir: str | Path | None = None,
           independent: dict | None = None) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []
    try:
        docs = render(circuit, anchors_dir, independent)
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
    ok_host = all(isinstance(l.get("hostname"), str) and l.get("hostname")
                  for l in listeners.values())
    out.append(("gateway https-only", ok_https and ok_host,
                "listeners: %s (3×HTTPS:443 exact hostname, no HTTP, no catch-all)"
                % ", ".join(sorted(listeners))))

    routes = {r["metadata"]["name"]: r for r in by_kind.get("HTTPRoute", [])}
    c = require_confirmed(circuit)
    svc = c["services"]
    ok_route = True
    detail = []
    for key in ("fulcio", "rekor", "trust"):
        r = routes.get(key)
        svc_name = svc[key]["name"]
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
        if svc[key].get("namespace") != c["namespace"] and back.get("namespace") != svc[key]["namespace"]:
            ok_route = False
            detail.append("%s backend namespace %r not honoured" % (key, svc[key]["namespace"]))
        if key == "trust":
            paths = _route_paths(r)
            methods = _route_methods(r)
            if paths != ["/anchors/", "/anchors/"]:
                ok_route = False
                detail.append("trust route paths %s != [/anchors/, /anchors/]" % paths)
            if sorted(methods) != ["GET", "HEAD"]:
                ok_route = False
                detail.append("trust route methods %s != [GET, HEAD]" % methods)
    out.append(("routes", ok_route, "; ".join(detail) if detail
                else "fulcio/rekor/trust -> Services; trust GET/HEAD /anchors/ only"))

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
        if ir.get("group") != "cert-manager.io":
            ok_cert = False
            cdetail.append("%s-tls issuerRef group != cert-manager.io (TLS CA)" % key)
    out.append(("certificates", ok_cert, "; ".join(cdetail) if cdetail
                else "3× cert-manager Certificate, exact dnsNames + issuerRef (TLS CA)"))

    # TLS vs Fulcio CA separation (#207 п.4): the TLS issuer is a cert-manager
    # ClusterIssuer/Issuer and must NOT collide with the Fulcio CA identity.
    sep_ok, sep_detail = _tls_fulcio_separated(certs, c, anchors_dir)
    out.append(("tls-vs-fulcio-ca", sep_ok, sep_detail))

    # trust Service port must come from the circuit (#207 п.4).
    svcs = {s["metadata"]["name"]: s for s in by_kind.get("Service", [])}
    trust_svc = svcs.get(svc["trust"]["name"])
    ok_tsvc = bool(trust_svc and trust_svc.get("spec", {}).get("ports", [{}])[0].get("port")
                   == svc["trust"]["port"])
    out.append(("trust-service-port", ok_tsvc,
                "Service %s port == circuit %s" % (svc["trust"]["name"], svc["trust"]["port"])
                if ok_tsvc else "trust Service port != circuit services.trust.port"))

    # ConfigMap keys must be flat (no '/') + volume must project items (#207 п.2).
    cm = next((x for x in by_kind.get("ConfigMap", []) if x["metadata"]["name"] == "trust-anchors"), None)
    ok_cmkeys = True
    cm_detail = []
    if cm is not None:
        bad = [k for k in (cm.get("data") or {}).keys() if "/" in k]
        if bad:
            ok_cmkeys = False
            cm_detail.append("ConfigMap keys contain '/': %s" % bad)
    dep = next((x for x in by_kind.get("Deployment", []) if x["metadata"]["name"] == "trust"), None)
    if dep is not None:
        vol = (dep.get("spec", {}).get("template", {}).get("spec", {}).get("volumes") or [None])[0]
        items = (vol or {}).get("configMap", {}).get("items")
        if anchors_dir and not items:
            ok_cmkeys = False
            cm_detail.append("anchors volume has no projection items")
    out.append(("configmap-keys", ok_cmkeys,
                "flat keys + projection items" if ok_cmkeys else "; ".join(cm_detail)))

    if anchors_dir:
        if independent is None:
            out.append(("anchors", False,
                        "BLOCKED: no --independent trusted record (trust-on-first-use forbidden)"))
        else:
            try:
                errs = validate_anchors(anchors_dir, independent)
            except ProfileError as e:
                out.append(("anchors", False, "STOP: %s" % e))
            else:
                out.append(("anchors", not errs,
                            "consistent + independent record bound"
                            if not errs else "STOP: " + "; ".join(errs)))
    else:
        out.append(("anchors", False, "no --anchors-dir given (anchor integrity NOT verified)"))

    return out


def _tls_fulcio_separated(certs: dict, c: dict, anchors_dir: str | Path | None):
    """TLS issuer must be cert-manager and NOT the Fulcio CA (#207 п.4)."""
    issuer_name = c["issuer"]["name"]
    ok = True
    detail = []
    for key in ("fulcio", "rekor", "trust"):
        cert = certs.get("%s-tls" % key)
        if not cert:
            continue
        ir = cert.get("spec", {}).get("issuerRef") or {}
        if ir.get("group") != "cert-manager.io":
            ok = False
            detail.append("%s-tls issuer group != cert-manager.io" % key)
        if ir.get("kind") not in ("ClusterIssuer", "Issuer"):
            ok = False
            detail.append("%s-tls issuer kind not ClusterIssuer/Issuer" % key)
    # Compare against the Fulcio CA identity in the anchors (if present).
    root_cn = None
    if anchors_dir:
        try:
            manifest, ver_dir = load_anchor_manifest(anchors_dir)
            root_a = next((a for a in manifest.get("anchors") or []
                           if a.get("role") == "fulcio-root"), None)
            if root_a:
                root_pem = (ver_dir / root_a["name"]).read_bytes()
                try:
                    root_cn = cert_subject(root_pem)
                except ProfileError:
                    root_cn = None
        except ProfileError:
            root_cn = None
    if root_cn and issuer_name in (root_cn, "fulcio-ca", "fulcio-root", "fulcio-intermediate"):
        ok = False
        detail.append("TLS issuer %r collides with Fulcio CA identity" % issuer_name)
    if not ok:
        return False, "; ".join(detail)
    return True, ("TLS issuer cert-manager %s distinct from Fulcio CA%s"
                  % (issuer_name, (" (%s)" % root_cn) if root_cn else ""))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def load_trusted_record(path: str | Path | None) -> dict | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        raise ProfileError("trusted record file not found: %s" % path)
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ProfileError("trusted record is not valid JSON: %s" % e)
    errs = validate_trusted_record(rec)
    if errs:
        raise ProfileError("trusted record invalid:\n  - " + "\n  - ".join(errs))
    return rec


def _cmd_render(args):
    circuit = load_circuit(args.circuit)
    independent = load_trusted_record(args.independent)
    try:
        docs = render(circuit, args.anchors_dir, independent)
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
        independent = load_trusted_record(args.independent)
        inventory = load_inventory(args.inventory)
        res = plan(circuit, args.anchors_dir, inventory, independent)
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
        independent = load_trusted_record(args.independent)
    except ProfileError as e:
        print("STOP: %s" % e)
        return 2
    results = verify(circuit, args.anchors_dir, independent)
    rc = 0
    for label, ok, detail in results:
        print("%-20s %-5s %s" % (label, "OK" if ok else "FAIL", detail))
        if not ok:
            rc = 1
    return rc


def main() -> int:
    ap = argparse.ArgumentParser(description="HTTPS + trust-anchors profile (offline)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render")
    r.add_argument("--circuit", required=True)
    r.add_argument("--anchors-dir", default=None)
    r.add_argument("--independent", default=None)
    r.add_argument("--out", default=None)
    r.set_defaults(fn=_cmd_render)

    p = sub.add_parser("plan")
    p.add_argument("--circuit", required=True)
    p.add_argument("--anchors-dir", default=None)
    p.add_argument("--independent", default=None)
    p.add_argument("--inventory", default=None)
    p.set_defaults(fn=_cmd_plan)

    v = sub.add_parser("verify")
    v.add_argument("--circuit", required=True)
    v.add_argument("--anchors-dir", default=None)
    v.add_argument("--independent", default=None)
    v.set_defaults(fn=_cmd_verify)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
