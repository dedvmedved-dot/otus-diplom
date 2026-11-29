#!/usr/bin/env python3
"""HTTPS route + trust-anchor publication profile for the private Sigstore.

Наряд #203 (спецификация #200), rework #207 (#209), #210 (#211), #215 (#216) и
#219 (reopen #216). Роль: engineer.
Статус: ПОДГОТОВКА — профиль НЕ применяется к кластеру до ответа владельца по
контуру (PR #198) и admission с оператором (#162). Всё ниже — offline (без сети,
без кластера); «успешный render» НЕ является развёртыванием.

Профиль параметризуется ЕДИНСТВЕННЫМ источником `circuit.yaml` (подтверждённый
контур, имена сервисов/портов действующего развёртывания PR #184, класс/listener
входа, issuerRef, политика доступа/продления, видимость). Без значений секретов.

Доверие к якорям (#207 п.1, #210, #215 п.2): эталон НЕ берётся из проверяемого
манифеста. Есть отдельный заранее доверенный реестр — запись `trusted record`
(`--independent`), которая привязывает ВСЕ роли (fulcio-root /
fulcio-intermediate / rekor) ДЛЯ КАЖДОЙ публикуемой версии (текущей и
overlap), DER-отпечатки и (опционально) независимый список отозванных
отпечатков/ролей `revoked`. Отсутствие записи для версии — STOP до выдачи
ConfigMap. Манифест якорей несёт только id/version независимого источника
(документация), а не отпечатки.

Публикация (#210 п.1/п.2): проверяются ФАКТИЧЕСКИЕ байты каждого публикуемого
набора (текущая версия И все overlap-версии) по независимому реестру, истории
отзыва и отпечаткам; строгий разбор РОВНО одного публичного PEM-объекта
требуемого типа (лишнее содержимое / приватный ключ / несколько блоков ->
STOP); ConfigMap формируется ТОЛЬКО из уже проверенных канонических публичных
байтов. `render`/`plan` при наличии `--anchors-dir` ТРЕБУЮТ `--independent`.

Видимость клиента (#210 п.4): Envoy Gateway `SecurityPolicy` с политикой
авторизации `defaultAction: Deny` + разрешение согласованного CIDR
(`principal.clientCIDRs`), а НЕ устаревший `spec.ipBlock`; `ClientTrafficPolicy`
с `clientIPDetection` для сохранения адреса клиента. Оба объекта валидируются
offline по закреплённой схеме CRD целевой версии Envoy Gateway v1.9.1
(`crd/*.json`). Предпосылки сохранения адреса клиента — отдельно (live BLOCKED).

Режимы (fail-closed: любое незаданное значение / чужой CA / изменённый якорь ->
ненулевой exit + STOP):

  python3 profile.py render --circuit circuit.yaml [--anchors-dir anchors] \
      [--independent trusted.json] [--out DIR]
  python3 profile.py plan   --circuit circuit.yaml [--anchors-dir anchors] \
      [--independent trusted.json] [--inventory FILE]
  python3 profile.py verify --circuit circuit.yaml --anchors-dir anchors \
      --independent trusted.json
  python3 profile.py self-test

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

# Закреплённые схемы CRD целевой версии Envoy Gateway (#210 п.4).
ENVOY_GATEWAY_RELEASE = "v1.9.1"
CRD_DIR = HERE / "crd"
CRD_SCHEMA_FILE = {
    "SecurityPolicy": "securitypolicy-v1alpha1-v1.9.1.json",
    "ClientTrafficPolicy": "clienttrafficpolicy-v1alpha1-v1.9.1.json",
}
CLIENT_IP_DETECTION_MODES = ("directSourceIP", "xForwardedFor", "customHeader")

_PLACEHOLDER_RE = re.compile(r"<[^>]+>")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_PEM_BLOCK_LABEL_RE = re.compile(rb"-----BEGIN ([A-Za-z0-9 ]+)-----")


class ProfileError(Exception):
    """Fail-closed STOP: the profile refuses to proceed with a concrete reason."""


# ---------------------------------------------------------------------------
# Strict PEM helpers (offline, no crypto library needed for fingerprints)
# ---------------------------------------------------------------------------
def _parse_single_pem(pem: bytes) -> tuple[str, bytes, bytes]:
    """Strictly parse EXACTLY ONE PEM object. Returns (label, der, canonical_pem).

    Rejects (#210 п.2 «только публичные данные»):
      * zero or multiple PEM blocks (any extra block — incl. a private key
        appended after a certificate — is extra content);
      * any PRIVATE KEY block;
      * any non-whitespace content outside the single block (trailing junk,
        comments, concatenated objects);
      * non-canonical / non-base64 body.
    `canonical_pem` is the re-encoded single-block public object (64-column
    wrap, one trailing newline) — this is the ONLY form that gets published.
    """
    labels = _PEM_BLOCK_LABEL_RE.findall(pem)
    if len(labels) != 1:
        if len(labels) == 0:
            raise ProfileError("no PEM block found")
        joined = ", ".join(l.decode("ascii", "replace") for l in labels)
        if any(l.decode("ascii", "replace") in PRIVATE_KEY_BLOCKS for l in labels):
            raise ProfileError("PEM contains a PRIVATE KEY block (%s) — never publish" % joined)
        raise ProfileError("expected exactly one PEM object, found %d blocks: %s"
                           % (len(labels), joined))
    label_bytes = labels[0]
    label = label_bytes.decode("ascii", "replace")
    if label in PRIVATE_KEY_BLOCKS:
        raise ProfileError("PEM block %r is a PRIVATE KEY — never publish" % label)

    begin = b"-----BEGIN " + label_bytes + b"-----"
    end = b"-----END " + label_bytes + b"-----"
    stripped = pem.strip(b" \t\r\n\f\v")
    if not (stripped.startswith(begin) and stripped.endswith(end)):
        raise ProfileError("file is not exactly one %r object (extra content "
                           "outside the block)" % label)
    inner = stripped[len(begin):-len(end)]
    body = inner.strip(b" \t\r\n\f\v")
    if not body:
        raise ProfileError("PEM body is empty")
    if not re.fullmatch(rb"[A-Za-z0-9+/=\r\n \t]*", body):
        raise ProfileError("PEM body contains non-base64 content")
    b64 = re.sub(rb"\s+", b"", body)
    try:
        der = base64.b64decode(b64, validate=True)
    except Exception as e:  # noqa: BLE001
        raise ProfileError("PEM body is not valid base64: %s" % e) from e
    if base64.b64encode(der) != b64:
        raise ProfileError("PEM body is not canonical base64 (re-encoding differs)")

    b64enc = base64.b64encode(der)
    canonical = (b"-----BEGIN " + label_bytes + b"-----\n"
                 + b"\n".join(b64enc[i:i + 64] for i in range(0, len(b64enc), 64))
                 + b"\n-----END " + label_bytes + b"-----\n")
    return label, der, canonical


def strict_pem_object(pem: bytes, expected_label: str) -> tuple[bytes, bytes]:
    """Strictly parse exactly one object of `expected_label`; return (der, canonical).

    Besides the PEM-level checks, the DER is verified to be EXACTLY ONE object of
    the needed type with no trailing bytes (#215 п.3): canonical base64, a single
    DER SEQUENCE, and an openssl type confirmation (X.509 for CERTIFICATE,
    SubjectPublicKeyInfo for PUBLIC KEY). Only this VERIFIED object is published.
    """
    label, der, canonical = _parse_single_pem(pem)
    if label != expected_label:
        raise ProfileError("PEM block %r != expected %r for role format"
                           % (label, expected_label))
    _verify_der_type(der, expected_label)
    return der, canonical


def _parse_der_tlv(der: bytes) -> tuple[int, bytes, bytes]:
    """Parse ONE DER TLV. Returns (tag, content, remainder).

    Strict: rejects indefinite length, non-minimal length, truncation and the
    high-tag-number form (never used by X.509 / SubjectPublicKeyInfo).
    """
    if not der:
        raise ProfileError("DER is empty")
    tag = der[0]
    if tag & 0x1F == 0x1F:
        raise ProfileError("DER high-tag-number form is not supported")
    pos = 1
    if pos >= len(der):
        raise ProfileError("DER truncated (missing length)")
    first = der[pos]
    pos += 1
    if first < 0x80:
        length = first
    elif first == 0x80:
        raise ProfileError("DER indefinite length is not allowed")
    else:
        nbytes = first & 0x7F
        if nbytes == 0 or nbytes > 8 or pos + nbytes > len(der):
            raise ProfileError("DER invalid/truncated length")
        length = int.from_bytes(der[pos:pos + nbytes], "big")
        pos += nbytes
        if length < 0x80:
            raise ProfileError("DER non-minimal length encoding")
        if length < (1 << (8 * (nbytes - 1))):
            raise ProfileError("DER non-minimal length octets (leading zero octet)")
    if pos + length > len(der):
        raise ProfileError("DER truncated value")
    return tag, der[pos:pos + length], der[pos + length:]


def _verify_der_canonical(der: bytes) -> None:
    """Strict DER canonicality for the WHOLE object (#219 п.2).

    The top level must be EXACTLY ONE SEQUENCE with no remainder; every nested TLV
    (the full tree, not just the top level) must use minimal length encoding — short
    form when the value is < 128 and the minimal number of long-form octets
    otherwise — with no indefinite lengths, and INTEGERs must use minimal
    two's-complement encoding. A label + a successful base64 decode + a lenient
    openssl ``-noout`` does NOT prove any of this.
    """
    tag, content, remainder = _parse_der_tlv(der)
    if remainder:
        raise ProfileError("DER has %d trailing byte(s) after the object "
                           "(exactly one object required)" % len(remainder))
    if tag != 0x30:  # SEQUENCE
        raise ProfileError("DER top-level is not a SEQUENCE (tag 0x%02x)" % tag)
    _walk_der_tlvs(content, depth=1)


def _walk_der_tlvs(der: bytes, depth: int) -> None:
    """Recursively verify every nested TLV of a constructed value is canonical."""
    if depth > 64:
        raise ProfileError("DER nesting too deep (possible overflow)")
    pos = 0
    while pos < len(der):
        tag, content, remainder = _parse_der_tlv(der[pos:])
        consumed = (len(der) - pos) - len(remainder)
        if tag == 0x02:  # INTEGER
            _verify_minimal_integer(content)
        if tag & 0x20:  # constructed (SEQUENCE/SET/context-constructed) -> recurse
            _walk_der_tlvs(content, depth + 1)
        pos += consumed


def _verify_minimal_integer(content: bytes) -> None:
    """DER INTEGER must use the minimal two's-complement encoding."""
    if not content:
        raise ProfileError("DER INTEGER is empty")
    if len(content) >= 2:
        if content[0] == 0x00 and (content[1] & 0x80) == 0:
            raise ProfileError("DER INTEGER has a redundant leading 0x00")
        if content[0] == 0xFF and (content[1] & 0x80) != 0:
            raise ProfileError("DER INTEGER has a redundant leading 0xFF")


def _verify_der_type(der: bytes, expected_label: str) -> None:
    """Verify EXACTLY ONE canonical DER object of the needed type (#215 п.3, #219 п.2).

    Confirms the top level is a single DER SEQUENCE with no remainder, that the WHOLE
    object is canonically encoded (minimal lengths/INTEGERs throughout), and that
    openssl accepts it as the claimed type: X.509 certificate for CERTIFICATE,
    SubjectPublicKeyInfo for PUBLIC KEY (Rekor SPKI). Only this VERIFIED
    representation is published.
    """
    _verify_der_canonical(der)
    with tempfile.TemporaryDirectory(prefix="profile-der-") as td:
        f = Path(td) / "obj.der"
        f.write_bytes(der)
        if expected_label == "CERTIFICATE":
            r = subprocess.run(["openssl", "x509", "-inform", "DER", "-in", str(f),
                                "-noout"], capture_output=True, text=True)
            what = "X.509 certificate"
        elif expected_label == "PUBLIC KEY":
            r = subprocess.run(["openssl", "pkey", "-pubin", "-inform", "DER",
                                "-in", str(f), "-noout"], capture_output=True, text=True)
            what = "SubjectPublicKeyInfo"
        else:
            raise ProfileError("cannot verify DER type for label %r" % expected_label)
    if r.returncode != 0:
        raise ProfileError("DER is not a valid %s: %s"
                           % (what, (r.stderr or "").strip() or "openssl rejected"))


def pem_der_only(pem: bytes) -> bytes:
    """Strictly extract the DER of EXACTLY ONE PEM object (any public label)."""
    return _parse_single_pem(pem)[1]


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def der_fingerprint(pem: bytes) -> str:
    """SHA-256 of the DER body of a single PEM (certificate or SubjectPublicKeyInfo)."""
    return sha256_hex(pem_der_only(pem))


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


def _validate_cidr_list(path: str, value) -> list[str]:
    errs = []
    if not isinstance(value, list) or not value:
        return ["%s must be a non-empty list of CIDRs" % path]
    for i, cidr in enumerate(value):
        try:
            ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            errs.append("%s[%d] must be a valid IPv4/IPv6 CIDR" % (path, i))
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

    # #210 п.4: способ определения адреса клиента (предпосылка работы CIDR-политики).
    cip = c.get("client_ip_detection") or {}
    errs += _unset("circuit.client_ip_detection.mode", cip.get("mode"))
    mode = cip.get("mode")
    if isinstance(mode, str) and mode and not _PLACEHOLDER_RE.search(mode):
        if mode not in CLIENT_IP_DETECTION_MODES:
            errs.append("circuit.client_ip_detection.mode must be one of %s"
                        % "/".join(CLIENT_IP_DETECTION_MODES))
        elif mode == "xForwardedFor":
            hops = cip.get("numTrustedHops")
            cidrs = cip.get("trustedCIDRs")
            if (hops is not None) == (cidrs is not None):
                errs.append("circuit.client_ip_detection: exactly one of numTrustedHops "
                            "or trustedCIDRs must be set for xForwardedFor")
            elif hops is not None and (not isinstance(hops, int) or isinstance(hops, bool)):
                errs.append("circuit.client_ip_detection.numTrustedHops must be an int")
            elif cidrs is not None:
                errs += _validate_cidr_list("circuit.client_ip_detection.trustedCIDRs", cidrs)
        elif mode == "customHeader":
            errs += _unset("circuit.client_ip_detection.header", cip.get("header"))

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
    elif revoked is not None:
        for r in revoked:
            if not isinstance(r, str) or not (r in ANCHOR_ROLES or _HEX64_RE.match(r)):
                errs.append("manifest.revoked entry %r is not a role or 64-hex "
                            "fingerprint" % (r,))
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
    """Strict schema for the separate pre-trusted record (#207 п.1, #210)."""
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
    if not isinstance(fps, dict) or not fps:
        errs.append("trusted record pinnedFingerprints missing (must bind ALL roles "
                    "for EVERY published version, keyed by version)")
    else:
        for ver, roles in fps.items():
            if not isinstance(ver, str) or not _SAFE_VERSION_RE.match(ver):
                errs.append("trusted record pinnedFingerprints key %r is not a safe version" % ver)
                continue
            if not isinstance(roles, dict):
                errs.append("trusted record pinnedFingerprints.%s must be a dict of roles" % ver)
                continue
            for role in ANCHOR_ROLES:
                fp = roles.get(role)
                if not (isinstance(fp, str) and _HEX64_RE.match(fp)):
                    errs.append("trusted record pinnedFingerprints.%s.%s must be 64 hex" % (ver, role))
    revoked = record.get("revoked")
    if revoked is not None:
        if not isinstance(revoked, list):
            errs.append("trusted record revoked must be a list of roles/fingerprints")
        else:
            for r in revoked:
                if not isinstance(r, str) or not (r in ANCHOR_ROLES or _HEX64_RE.match(r)):
                    errs.append("trusted record revoked entry %r must be a role or 64-hex "
                                "fingerprint" % (r,))
    return errs


def _all_version_manifests(anchors_dir: str | Path) -> dict[str, dict]:
    """Map version -> manifest.json for every published version dir on disk.

    A corrupted historical manifest is a STOP, never a silent empty dict: the
    revocation history is read from these records, so dropping one would drop a
    revocation (#215 п.1). Beyond JSON syntax, each record's STRUCTURE and the
    type/content of its `revoked` list are validated BEFORE aggregation (#219 п.1):
    a syntactically-valid but corrupted record (empty object, `revoked` of the
    wrong type) is a diagnostic STOP, not a silent "no revocations".
    """
    root = Path(anchors_dir)
    out: dict[str, dict] = {}
    for d in root.iterdir():
        if not d.is_dir() or not _SAFE_VERSION_RE.match(d.name):
            continue
        mf = d / "manifest.json"
        if mf.is_file():
            try:
                parsed = json.loads(mf.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                raise ProfileError(
                    "historical manifest %s is not valid JSON (revocation history "
                    "unreadable): %s" % (mf, e))
            serr = _validate_manifest_schema(parsed, d.name)
            if serr:
                raise ProfileError(
                    "historical manifest %s has an invalid structure (revocation "
                    "history unreadable): %s" % (mf, "; ".join(serr)))
            out[d.name] = parsed
    return out


def _verify_version_files(ver_dir: Path, manifest: dict,
                          trusted_fps: dict | None,
                          hist_revoked: set[str]) -> tuple[list[str], dict[str, bytes]]:
    """Verify the ACTUAL bytes of one published version (#210 п.1).

    Returns (errs, canonical_by_name). Every anchor file is strictly parsed as
    EXACTLY ONE public object, its canonical bytes are SHA-256/DER-fingerprint
    checked against the manifest, checked against the independent pinned
    fingerprints FOR THIS VERSION (per version + role, #215 п.2) and against the
    revocation history (role AND fingerprint, every published version).
    """
    errs: list[str] = []
    canonical: dict[str, bytes] = {}
    by_role: dict[str, dict] = {}
    revoked = set(manifest.get("revoked") or [])
    for a in manifest.get("anchors") or []:
        if not isinstance(a, dict):
            errs.append("anchor entry is not an object: %r" % (a,))
            continue
        role = a.get("role")
        name = a.get("name")
        fmt = a.get("format")
        if not isinstance(role, str) or not isinstance(name, str):
            errs.append("anchor missing role/name: %r" % (a,))
            continue
        expected_block = EXPECTED_PEM_BLOCK.get(fmt)
        fp_path = ver_dir / name
        if not fp_path.is_file():
            errs.append("anchor file %s missing" % name)
            continue
        raw = fp_path.read_bytes()
        try:
            der, can = strict_pem_object(raw, expected_block)
        except ProfileError as e:
            errs.append("anchor %s: %s" % (name, e))
            continue
        canonical[name] = can
        actual_fp = sha256_hex(der)
        actual_sha = sha256_hex(can)
        if a.get("sha256") != actual_sha:
            errs.append("anchor %s SHA-256 mismatch (manifest %s != canonical file %s) "
                        "— MODIFIED anchor" % (name, a.get("sha256"), actual_sha))
        if a.get("derSha256Fingerprint") != actual_fp:
            errs.append("anchor %s DER fingerprint mismatch (manifest %s != file %s)"
                        % (name, a.get("derSha256Fingerprint"), actual_fp))
        if role in revoked or actual_fp in revoked or a.get("derSha256Fingerprint") in revoked:
            errs.append("anchor role/fingerprint %s is revoked and MUST NOT be published" % role)
        if role in hist_revoked or actual_fp in hist_revoked or a.get("derSha256Fingerprint") in hist_revoked:
            errs.append("anchor %s rolls back to a revoked key fingerprint/role (history)" % role)
        if trusted_fps is not None:
            pinned = trusted_fps.get(role)
            if pinned is None:
                errs.append("foreign CA: no independently pinned fingerprint for role %s "
                            "(unconfirmed origin)" % role)
            elif pinned != actual_fp:
                errs.append("foreign CA: pinned %s fingerprint %s != published %s"
                            % (role, pinned, actual_fp))
        by_role[role] = a

    # Fulcio chain root -> intermediate by ROLE (not literal filename, #207 п.1).
    root_a = by_role.get("fulcio-root")
    intm_a = by_role.get("fulcio-intermediate")
    if root_a and intm_a:
        root_c = canonical.get(root_a.get("name"))
        intm_c = canonical.get(intm_a.get("name"))
        if root_c is not None and intm_c is not None:
            ok, detail = verify_fulcio_chain(root_c, intm_c)
            if not ok:
                errs.append("Fulcio chain root->intermediate does NOT verify: %s" % detail)
    return errs, canonical


def _analyze_anchors(anchors_dir: str | Path, independent: dict | None) -> tuple[list[str], dict[str, dict[str, bytes]]]:
    """Validate ALL published versions (current + overlap) against the independent
    trusted record, the revocation history and the ACTUAL file bytes (#210 п.1).

    Returns (errs, verified) where verified = {version: {name: canonical_bytes}}.
    Does NOT raise on missing independent — callers that publish must enforce it.
    """
    errs: list[str] = []
    verified: dict[str, dict[str, bytes]] = {}
    manifest, ver_dir = load_anchor_manifest(anchors_dir)
    root = Path(anchors_dir)
    errs += _validate_manifest_schema(manifest, ver_dir.name)

    trusted_fps: dict | None = None  # {version: {role: fingerprint}} (#215 п.2)
    if independent is not None:
        trec_errs = validate_trusted_record(independent)
        errs += trec_errs
        if not trec_errs:
            src = manifest.get("independentSource") or {}
            if src.get("id") != independent.get("id"):
                errs.append("independentSource.id %r != trusted record id %r"
                            % (src.get("id"), independent.get("id")))
            if src.get("version") != independent.get("version"):
                errs.append("independentSource.version %r != trusted record version %r"
                            % (src.get("version"), independent.get("version")))
            trusted_fps = independent.get("pinnedFingerprints") or {}

    # Revocation history: independent record (authoritative) UNION the on-disk
    # history of every published version. A compromised anchors tree can drop its
    # own `revoked` entry, so the independent list is the binding authority (#210).
    hist_revoked: set[str] = set()
    if independent is not None:
        for r in independent.get("revoked") or []:
            if isinstance(r, str) and r:
                hist_revoked.add(r)
    try:
        all_manifests = _all_version_manifests(anchors_dir)
    except ProfileError as e:
        errs.append(str(e))
        all_manifests = {}
    for v, m in all_manifests.items():
        for r in m.get("revoked") or []:
            if isinstance(r, str) and r:
                hist_revoked.add(r)

    current_name = ver_dir.name
    versions = [current_name] + [v for v in (manifest.get("overlapWith") or [])
                                 if isinstance(v, str)]
    manifests: dict[str, dict] = {current_name: manifest}
    for v in versions[1:]:
        if not isinstance(v, str) or not _SAFE_VERSION_RE.match(v):
            errs.append("overlap version %r is not a safe version" % v)
            continue
        ov_mf = root / v / "manifest.json"
        if not ov_mf.is_file():
            errs.append("overlap version %r manifest missing (version overlap broken)" % v)
            continue
        try:
            manifests[v] = json.loads(ov_mf.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            errs.append("overlap version %r manifest invalid JSON: %s" % (v, e))
            continue
        errs += ["overlap %s: %s" % (v, e) for e in _validate_manifest_schema(manifests[v], v)]

    for v in versions:
        if v not in manifests:
            continue
        vpins = trusted_fps.get(v) if trusted_fps is not None else None
        if trusted_fps is not None and vpins is None:
            errs.append("version %r has no independently pinned fingerprints "
                        "(unconfirmed anchor origin — STOP before ConfigMap)" % v)
        vdir = ver_dir if v == current_name else root / v
        verr, vcanon = _verify_version_files(vdir, manifests[v], vpins, hist_revoked)
        if v == current_name:
            errs += verr
        else:
            errs += ["overlap %s: %s" % (v, e) for e in verr]
        if vcanon:
            verified[v] = vcanon
    return errs, verified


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
    errs, _ = _analyze_anchors(anchors_dir, independent)
    return errs


# ---------------------------------------------------------------------------
# ConfigMap packaging (verified canonical public set only, flat keys + projection)
# ---------------------------------------------------------------------------
def build_anchor_configmap(anchors_dir: str | Path,
                           independent: dict | None = None) -> tuple[dict[str, str], list[dict]]:
    """Package ONLY the verified canonical public anchor set into a ConfigMap.

    Returns (data, projection_items) where `data` uses FLAT Kubernetes-safe keys
    (no `/`) and `projection_items` maps them to `/anchors/<version>/<file>` paths
    via a volume `items` projection (#207 п.2). The bytes published are the
    CANONICAL single-block public objects produced by `_parse_single_pem` — never
    the raw on-disk bytes — and are only taken from the verified set returned by
    `_analyze_anchors` (#210 п.1/п.2).
    """
    errs, verified = _analyze_anchors(anchors_dir, independent)
    if errs:
        raise ProfileError("anchors inconsistent:\n  - " + "\n  - ".join(errs))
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
        mkey = "%s.manifest.json" % v
        data[mkey] = json.dumps(vmanifest, indent=2) + "\n"
        items.append({"key": mkey, "path": "%s/manifest.json" % v})
        canon_by_name = verified.get(v, {})
        for a in vmanifest.get("anchors") or []:
            name = a.get("name")
            if name not in canon_by_name:
                continue  # not verified -> never published (analysis above would error)
            key = "%s.%s" % (v, name)
            data[key] = canon_by_name[name].decode("utf-8")
            items.append({"key": key, "path": "%s/%s" % (v, name)})
    return data, items


# ---------------------------------------------------------------------------
# Render (Gateway API + cert-manager + trust static server + visibility policy)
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


def _gateway_target_refs(name: str) -> list[dict]:
    return [{"group": "gateway.networking.k8s.io", "kind": "Gateway", "name": name}]


def _security_policy(c: dict, ns: str) -> dict:
    """Envoy Gateway SecurityPolicy: default-deny authorization + allow the agreed
    client CIDR (#210 п.4). NOT the former (invalid) `spec.ipBlock.cidr`."""
    return {
        "apiVersion": "gateway.envoyproxy.io/v1alpha1",
        "kind": "SecurityPolicy",
        "metadata": {"name": "sigstore-client-visibility", "namespace": ns,
                     "labels": _labels()},
        "spec": {
            "targetRefs": _gateway_target_refs("sigstore-gateway"),
            "authorization": {
                "defaultAction": "Deny",
                "rules": [{
                    "name": "allow-agreed-client-cidr",
                    "action": "Allow",
                    "principal": {"clientCIDRs": [c["visibility"]]},
                }],
            },
        },
    }


def _client_traffic_policy(c: dict, ns: str) -> dict:
    """Envoy Gateway ClientTrafficPolicy: preserve the original client IP so the
    SecurityPolicy authorization rule sees the real source address (#210 п.4)."""
    cip = c.get("client_ip_detection") or {}
    mode = cip.get("mode")
    if mode == "directSourceIP":
        detection = {"directSourceIP": {}}
    elif mode == "xForwardedFor":
        xff: dict = {}
        if cip.get("numTrustedHops") is not None:
            xff["numTrustedHops"] = cip["numTrustedHops"]
        elif cip.get("trustedCIDRs"):
            xff["trustedCIDRs"] = cip["trustedCIDRs"]
        detection = {"xForwardedFor": xff}
    elif mode == "customHeader":
        detection = {"customHeader": {"name": cip["header"]}}
    else:
        raise ProfileError("client_ip_detection.mode %r is not supported" % mode)
    return {
        "apiVersion": "gateway.envoyproxy.io/v1alpha1",
        "kind": "ClientTrafficPolicy",
        "metadata": {"name": "sigstore-client-ip", "namespace": ns, "labels": _labels()},
        "spec": {
            "targetRefs": _gateway_target_refs("sigstore-gateway"),
            "clientIPDetection": detection,
        },
    }


def render(circuit: dict, anchors_dir: str | Path | None = None,
           independent: dict | None = None) -> list[dict]:
    c = require_confirmed(circuit)
    ns = c["namespace"]
    fqdns = c["fqdns"]
    issuer = c["issuer"]
    renewal = c["tls_renewal"]
    svc = c["services"]
    docs: list[dict] = []

    # render/plan MUST validate anchors before packaging (#207 п.2) AND must have
    # a separate trusted record when anchors are being published (#210 п.1).
    if anchors_dir:
        if independent is None:
            raise ProfileError("anchors publication requires a separate --independent "
                               "trusted record (BLOCKED: trust-on-first-use forbidden)")
        errs, _ = _analyze_anchors(anchors_dir, independent)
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
        # trust: ONLY static public files via GET/HEAD (#207 п.4); any
        # other method or path does not match -> 404 (no admin/DB/metrics export).
        # #220: вторичная публикация — тот же набор публичных байтов по
        # /.well-known/trust-anchors/ (без расширения видимости: те же GET/HEAD).
        if key == "trust":
            rules = [{
                "matches": [
                    {"path": {"type": "PathPrefix", "value": "/anchors/"}, "method": "GET"},
                    {"path": {"type": "PathPrefix", "value": "/anchors/"}, "method": "HEAD"},
                    {"path": {"type": "PathPrefix", "value": "/.well-known/trust-anchors/"},
                     "method": "GET"},
                    {"path": {"type": "PathPrefix", "value": "/.well-known/trust-anchors/"},
                     "method": "HEAD"},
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
        cm_data, cm_items = build_anchor_configmap(anchors_dir, independent)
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
                                        "runAsGroup": 65532, "fsGroup": 65532,
                                        "seccompProfile": {"type": "RuntimeDefault"}},
                    "containers": [{
                        "name": "trust",
                        "image": trust_image,
                        "imagePullPolicy": "IfNotPresent",
                        "ports": [{"name": "http", "containerPort": 8080}],
                        "securityContext": {"allowPrivilegeEscalation": False,
                                            "readOnlyRootFilesystem": True,
                                            "capabilities": {"drop": ["ALL"]}},
                        "volumeMounts": [
                            {"name": "anchors",
                             "mountPath": "/usr/share/nginx/html/anchors",
                             "readOnly": True},
                            # #220: вторичная публикация — те же байты по
                            # /.well-known/trust-anchors/ (тот же ConfigMap).
                            {"name": "anchors",
                             "mountPath": "/usr/share/nginx/html/.well-known/trust-anchors",
                             "readOnly": True},
                            # nginx (unprivileged) пишет pid/temp в /tmp; при
                            # readOnlyRootFilesystem нужен writable emptyDir.
                            {"name": "nginx-tmp", "mountPath": "/tmp"},
                        ],
                    }],
                    "volumes": [trust_volume, {"name": "nginx-tmp", "emptyDir": {}}],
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

    # Client visibility segment (spec #200 п.2, #210 п.4): default-deny
    # authorization with the agreed CIDR allowed, plus client-IP detection. The
    # generated specs are validated offline against the pinned v1.9.1 CRD schema.
    docs.append(_security_policy(c, ns))
    docs.append(_client_traffic_policy(c, ns))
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


_SERVER_METADATA_KEYS = (
    "resourceVersion", "uid", "creationTimestamp", "generation",
    "managedFields", "selfLink",
)
_SERVER_SERVICE_SPEC_KEYS = (
    "clusterIP", "clusterIPs", "ipFamilies", "ipFamilyPolicy",
    "sessionAffinity", "internalTrafficPolicy", "externalTrafficPolicy",
)
# NOTE: "type" is handled separately in `_comparable` — the server default
# (ClusterIP) is normalized to absent, but a NON-default type (LoadBalancer/
# NodePort/ExternalName) is a real change of exposure and MUST be preserved as
# drift (#215 п.4).
_SERVICE_DEFAULT_TYPE = "ClusterIP"


def _comparable(d: dict) -> dict:
    """Strip server-populated fields so a re-plan over live inventory (which
    carries status/resourceVersion/uid/generation/clusterIP) still compares
    equal to the desired object (#210 п.3)."""
    out = json.loads(json.dumps(d))
    meta = out.get("metadata")
    if isinstance(meta, dict):
        for k in _SERVER_METADATA_KEYS:
            meta.pop(k, None)
        ann = meta.get("annotations")
        if isinstance(ann, dict):
            ann.pop("kubectl.kubernetes.io/last-applied-configuration", None)
            if not ann:
                meta.pop("annotations", None)
    out.pop("status", None)
    if out.get("kind") == "Service":
        spec = out.get("spec") or {}
        for k in _SERVER_SERVICE_SPEC_KEYS:
            spec.pop(k, None)
        for port in spec.get("ports") or []:
            port.pop("nodePort", None)
        # Server-default type (ClusterIP) is normalized away so a server-defaulted
        # Service still compares equal to the desired object; a NON-default type
        # (LoadBalancer/NodePort/ExternalName) is a real change of exposure and is
        # KEPT so the plan reports the drift instead of "no changes" (#215 п.4).
        if spec.get("type") in (None, "", _SERVICE_DEFAULT_TYPE):
            spec.pop("type", None)
    return out


def plan(circuit: dict, anchors_dir: str | Path | None = None,
         inventory: list[dict] | None = None,
         independent: dict | None = None) -> dict:
    """Return {"changes": [...], "conflicts": [...], "idempotent": bool}.

    Ownership (#207 п.3, #210 п.3): a pre-existing object with the SAME
    kind/ns/name is an UPDATE only when it carries our managed-by label; otherwise
    it is a FOREIGN owner and the plan stops. Contour/hostname checks use the FULL
    identity (kind+namespace+name), and objects we ourselves render in a backend
    namespace (ReferenceGrant) are recognised as ours, not foreign.
    """
    docs = render(circuit, anchors_dir, independent)
    c = require_confirmed(circuit)
    ns = c["namespace"]
    inv = inventory or []
    inv_by_id = {_identity(d): d for d in inv}
    own_ids = {_identity(d) for d in docs}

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
            if _comparable(existing) != _comparable(d):
                changes.append((ident, "UPDATE"))
        else:
            changes.append((ident, "CREATE"))

    # Contour mismatch (#207 п.3, #210 п.3): a managed-by object whose full
    # identity is NOT part of what we render (e.g. a leftover in a foreign
    # namespace) is a contour mismatch. Our own ReferenceGrant in a backend
    # namespace IS in `docs`, so it is NOT flagged.
    own_names = {dd.get("metadata", {}).get("name") for dd in docs}
    for d in inv:
        m = d.get("metadata") or {}
        ident = _identity(d)
        if _is_owned(d) and ident not in own_ids:
            conflicts.append("our managed object %s/%s/%s is not part of this circuit "
                             "(contour mismatch)"
                             % (d.get("kind"), m.get("namespace") or "<none>", m.get("name")))
        elif (d.get("kind") in ("Gateway", "HTTPRoute") and ident not in own_ids
              and m.get("name") in own_names and not _is_owned(d)):
            conflicts.append("object %s/%s in namespace %r shadows our own (foreign contour)"
                             % (d.get("kind"), m.get("name"), m.get("namespace")))

    # Hostname conflict: a foreign Gateway/HTTPRoute/Ingress already routes one of
    # our FQDNs. Exclude ONLY our own objects by FULL identity (#210 п.3).
    fqdns = set(c["fqdns"].values())
    for d in inv:
        if d.get("kind") not in ("Gateway", "HTTPRoute", "Ingress"):
            continue
        m = d.get("metadata") or {}
        if _identity(d) in own_ids and _is_owned(d):
            continue  # our own object (full identity)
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
# Offline CRD schema validation (pinned Envoy Gateway target version, #210 п.4)
# ---------------------------------------------------------------------------
def _load_pinned_schema(kind: str) -> dict:
    fname = CRD_SCHEMA_FILE.get(kind)
    if not fname:
        raise ProfileError("no pinned CRD schema for kind %r" % kind)
    p = CRD_DIR / fname
    if not p.is_file():
        raise ProfileError("pinned CRD schema missing: %s" % p)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ProfileError("pinned CRD schema %s is not valid JSON: %s" % (fname, e))


def _schema_check(instance, schema, path: str, errs: list[str]) -> list[str]:
    """Focused JSON-Schema subset validator (type/const/enum/format/required/
    additionalProperties/minItems/minLength) — enough to validate the emitted
    SecurityPolicy/ClientTrafficPolicy against the pinned CRD subset."""
    if "const" in schema and instance != schema["const"]:
        errs.append("%s: must equal %r" % (path, schema["const"]))
    t = schema.get("type")
    type_ok = True
    if t == "object":
        type_ok = isinstance(instance, dict)
    elif t == "array":
        type_ok = isinstance(instance, list)
    elif t == "string":
        type_ok = isinstance(instance, str)
    elif t == "integer":
        type_ok = isinstance(instance, int) and not isinstance(instance, bool)
    elif t == "boolean":
        type_ok = isinstance(instance, bool)
    if not type_ok:
        errs.append("%s: must be %s" % (path, t))
        return errs
    if "enum" in schema and instance not in schema["enum"]:
        errs.append("%s: must be one of %s" % (path, schema["enum"]))
    if schema.get("format") == "cidr":
        if not isinstance(instance, str):
            errs.append("%s: CIDR must be a string" % path)
        else:
            try:
                ipaddress.ip_network(instance, strict=False)
            except ValueError:
                errs.append("%s: invalid CIDR %r" % (path, instance))
    if "minLength" in schema and isinstance(instance, str) and len(instance) < schema["minLength"]:
        errs.append("%s: shorter than minLength %d" % (path, schema["minLength"]))
    if isinstance(instance, dict):
        if schema.get("additionalProperties") is False:
            for k in instance:
                if k not in (schema.get("properties") or {}):
                    errs.append("%s: unknown field %r (not in pinned CRD subset)" % (path, k))
        for k, subschema in (schema.get("properties") or {}).items():
            if k in instance:
                _schema_check(instance[k], subschema, "%s.%s" % (path, k), errs)
        for req in schema.get("required") or []:
            if req not in instance:
                errs.append("%s: missing required field %r" % (path, req))
    elif isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errs.append("%s: needs at least %d items" % (path, schema["minItems"]))
        item_schema = schema.get("items")
        if item_schema:
            for i, it in enumerate(instance):
                _schema_check(it, item_schema, "%s[%d]" % (path, i), errs)
    return errs


def validate_crd_schema(doc: dict) -> list[str]:
    """Validate a rendered Gateway-API-extension doc against its pinned CRD schema."""
    schema = _load_pinned_schema(doc.get("kind"))
    errs: list[str] = []
    if doc.get("apiVersion") != schema.get("apiVersion"):
        errs.append("apiVersion %r != %r" % (doc.get("apiVersion"), schema.get("apiVersion")))
    spec = doc.get("spec")
    if not isinstance(spec, dict):
        errs.append("spec missing or not an object")
        return errs
    _schema_check(spec, schema.get("schema"), "$.spec", errs)
    return errs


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
    out.append(("render", True, "%d docs (Gateway+HTTPRoute×3+Certificate×3+trust+policies)"
                % len(docs)))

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
            expect_paths = ["/anchors/", "/.well-known/trust-anchors/"]
            if sorted(set(paths)) != sorted(expect_paths):
                ok_route = False
                detail.append("trust route paths %s != %s" % (paths, expect_paths))
            if sorted(set(methods)) != ["GET", "HEAD"]:
                ok_route = False
                detail.append("trust route methods %s != [GET, HEAD]" % methods)
    out.append(("routes", ok_route, "; ".join(detail) if detail
                else "fulcio/rekor/trust -> Services; trust GET/HEAD /anchors/ + /.well-known/trust-anchors/ only"))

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

    # Client visibility (#210 п.4): SecurityPolicy default-deny + allow CIDR.
    sp = next((x for x in by_kind.get("SecurityPolicy", [])
               if x["metadata"]["name"] == "sigstore-client-visibility"), None)
    ok_vis = False
    vis_detail = []
    if sp is None:
        vis_detail.append("SecurityPolicy sigstore-client-visibility missing")
    else:
        authz = (sp.get("spec") or {}).get("authorization") or {}
        rules = authz.get("rules") or []
        cidrs = rules[0].get("principal", {}).get("clientCIDRs") if rules else None
        if authz.get("defaultAction") != "Deny":
            vis_detail.append("authorization.defaultAction != Deny")
        if cidrs != [c["visibility"]]:
            vis_detail.append("allow CIDR %r != circuit.visibility %r"
                              % (cidrs, c["visibility"]))
        ok_vis = not vis_detail
    out.append(("client-visibility", ok_vis,
                "SecurityPolicy default-deny + allow %s" % c["visibility"]
                if ok_vis else "; ".join(vis_detail)))

    # Client IP detection (#210 п.4): ClientTrafficPolicy present with clientIPDetection.
    ctp = next((x for x in by_kind.get("ClientTrafficPolicy", [])
                if x["metadata"]["name"] == "sigstore-client-ip"), None)
    ok_cip = bool(ctp and (ctp.get("spec") or {}).get("clientIPDetection"))
    out.append(("client-ip-detection", ok_cip,
                "ClientTrafficPolicy clientIPDetection present"
                if ok_cip else "ClientTrafficPolicy clientIPDetection missing"))

    # Offline CRD schema validation (#210 п.4).
    crd_errs = []
    if sp is not None:
        crd_errs += validate_crd_schema(sp)
    if ctp is not None:
        crd_errs += validate_crd_schema(ctp)
    out.append(("crd-schema", not crd_errs,
                "SecurityPolicy + ClientTrafficPolicy valid per pinned %s schema"
                % ENVOY_GATEWAY_RELEASE if not crd_errs else "; ".join(crd_errs)))

    if anchors_dir:
        if independent is None:
            out.append(("anchors", False,
                        "BLOCKED: no --independent trusted record (trust-on-first-use forbidden)"))
        else:
            errs = validate_anchors(anchors_dir, independent)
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
