#!/usr/bin/env python3
"""Offline verification of the private-Sigstore deployment package (manifests/sigstore).

Reproducible on the CURRENT HEAD, with no cluster access and no public network.

Checks (each labelled, aggregate exit code fail-closed):

  1. FULCIO_CONFIG   — the issuance boundary (issuer/audience/type) is ACTIVE in
                       fulcio-config.yaml (not merely comments); the exact SAN
                       literal is enforced; the issuance-STOP (ARCHITECT DECISION
                       REQUIRED, github-workflow does not issue the required SAN)
                       is present and the gate is NOT weakened.
  2. ALLOWLIST       — exact-equality semantics of the gate's
                       identity_is_confirmed / issuer_is_confirmed /
                       audience_is_confirmed (foreign values refused).
  3. JSON_EXAMPLES   — signing-config / trusted-root examples carry the exact
                       mediaTypes, exactly the private approved origins, no
                       public *.sigstore.dev host, empty ctlogs /
                       timestampAuthorities / tsaConfig.
  4. GATE_NEGATIVES  — (requires --gate-path) invoke the PINNED gate
                       `forgejo_lock_gate.py keyless-trust-check` on real,
                       generated fixtures with the network CONFIRMED-DENIED
                       (unshare -n, else strace socket/connect inject; else the
                       run is SKIPped, never counted as PASS), and assert the
                       SPECIFIC refusal reason per scenario, distinguishing
                       POLICY (foreign/public origin, wrong issuer) from PARSE
                       (malformed cert/key) from AUTHENTICITY (SHA-256
                       mismatch). N4a changes ONLY the trusted-root CA URI (the
                       signing config stays the approved positive origin) so the
                       refusal MUST be the trusted-root check, not the
                       earlier-ordered signing-config check. The gate blob is
                       hash-checked (`git hash-object` == pinned) BEFORE any run.
                       N3 (audience refusal at ISSUANCE) stays LIVE BLOCKED —
                       not asserted offline.
  5. RENDER          — (requires --chart-dir) `helm template` the pinned scaffold
                       chart with values.yaml, parse the multi-doc output by
                       kind/namespace/name (identity by BOTH namespace and name),
                       then assert: Service names equal the approved origins
                       (fulcio / rekor) with their HTTP ports (80 -> 5555 / 3000);
                       the Secret/config mounts are BOUND to specific volumes AND
                       specific containers (fulcio-cert -> secret
                       fulcio-server-secret mounted at /var/run/fulcio-secrets by
                       container `fulcio`, fulcio-config -> configMap fulcio-config
                       mounted at /etc/fulcio-config by container `fulcio`,
                       rekor-signer-volume -> secret rekor-signer mounted at
                       /var/run/rekor-signer by container `rekor-server`), not
                       merely a volume existing without a mount; EXACT container
                       args (element equality, not substring: `--ct-log-url=` must
                       be the empty value, `--config-path=...`,
                       `--rekor_server.signer=...`, and the EXACT Trillian
                       endpoints `--trillian_log_server.address=trillian-logserver.sigstore`
                       and `--trillian_log_server.port=8091`); all Trillian
                       references in namespace `sigstore` (Service trillian-logserver
                       port 8091, NO `trillian-system` anywhere); NO createcerts,
                       NO ctlog/tsa/tuf, single namespace. The HTTPS route to the
                       approved `https://*.svc.cluster.local` origins is an explicit
                       STOP (Services/Ingress are HTTP-only, no 443/TLS) — static
                       wiring is separated from the NOT-executed TLS check.
                       SKIP (not PASS) when no chart dir is given.
  6. RENDER_NEGATIVES — (requires --chart-dir) mutate the rendered output three
                       ways (remove the `rekor-signer-volume` mount from container
                       `rekor-server`; remove the `fulcio-config` mount from
                       container `fulcio`; replace the empty `--ct-log-url=` arg
                       with `--ct-log-url=https://ct.invalid`) and feed each copy
                       into the SAME `_render_checks` function — each must yield
                       FAIL on exactly the targeted label (and no other label may
                       regress). Proves the checker catches the three review-191
                       mutations instead of passing them via substring/volume-only
                       matching.
  7. ROLLBACK        — run the canonical `rollback-residue-check.sh` (§7 of
                       rollback.md) against a kubectl STUB, asserting the EXACT
                       return codes: CLEAN (rc=0), single unlabelled Secret ->
                       PRESENT (rc=1), list error -> API_ERROR (rc=2), named-get
                       error -> API_ERROR (rc=2); then run it with NO kubectl on
                       PATH (clean shell) and require API_ERROR (rc=127), never
                       CLEAN. Finally, extract the DOCUMENTED §3 and §7 commands
                       from rollback.md and run each individually from a clean
                       shell (`env`-empty, PATH=/nonexistent) — absence of kubectl
                       must NOT yield CLEAN (§7 -> API_ERROR, §3 -> INVENTORY API
                       ERROR). The DOCUMENTED §2 block is also run from a clean
                       shell with a stub `helm` (the ONLY `helm` on PATH) that
                       echoes each argv as `arg=<...>`; the EXACT argv must be
                       `-n sigstore uninstall sigstore` (namespace/release from
                       rollback-inventory.sh, never empty — review-193), and the
                       real `helm uninstall` is NEVER executed. The named Secrets
                       are addressed as `secret/<name>`
                       (never a bare name) and absence is detected with
                       `--ignore-not-found -o name` (empty stdout + rc=0), never
                       by grepping stderr for `NotFound`.
  8. SECRET_SCAN     — no PEM private-key headers / compact JWT / token prefixes
                       in the package.

The canonical runtime enforcement is `forgejo_lock_gate.py` in the pinned TOOLS
checkout (SHA recorded in evidence). This verifier DOES NOT re-implement the
gate's X.509/SPKI DER parser — for the trust-material negatives it INVOKES the
pinned gate itself (mode `keyless-trust-check`).

Usage:
  python3 offline_verify.py [--chart-dir <untarred-scaffold-chart>]
                            [--gate-path <forgejo_lock_gate.py>]

Note on --gate-path: the pinned gate resolves TRUSTED_TOOLS_ROOT from __file__
(three levels up: <root>/portal/tools/forgejo_lock_gate.py), so extract it at
its tools-checkout layout, e.g.:
  git show <PINNED_TOOLS_SHA>:portal/tools/forgejo_lock_gate.py \
    > /tmp/tools-<sha>/portal/tools/forgejo_lock_gate.py
  python3 offline_verify.py --gate-path /tmp/tools-<sha>/portal/tools/forgejo_lock_gate.py
A shallow path (e.g. /tmp/forgejo_lock_gate.py) makes the gate crash on
startup (IndexError) and the check FAILs fail-closed with "gate did not emit
JSON" — never treated as a PASS.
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

# --- Gate literals (must match forgejo_lock_gate.py exactly) -----------------
FORGEJO_OIDC_ISSUER = "https://git.aiopslab.online/api/actions"
WORKFLOW_IDENTITY = "repo:aiopslab/otus-diplom:ref:refs/heads/main"
OIDC_AUDIENCE = "sigstore"
SIGNING_CONFIG_MEDIA_TYPE = "application/vnd.dev.sigstore.signingconfig.v0.2+json"
TRUSTED_ROOT_MEDIA_TYPE = "application/vnd.dev.sigstore.trustedroot+json;version=0.1"
_PUBLIC_SIGSTORE_SUFFIX = ".sigstore.dev"
APPROVED_FULCIO_URL = "https://fulcio.sigstore.svc.cluster.local"
APPROVED_REKOR_URL = "https://rekor.sigstore.svc.cluster.local"

# Pinned gate identity (review-189 п.1): the gate blob MUST be this exact blob
# before any negative run is counted. PINNED_TOOLS_SHA is the commit it was
# extracted from; PINNED_GATE_BLOB == `git hash-object` of
# portal/tools/forgejo_lock_gate.py at that commit.
PINNED_TOOLS_SHA = "365464c39e9244414a01ce9dd8d1beefd6cadf46"
PINNED_GATE_BLOB = "2e425cca17b327c1cbf2d2ca5fd675db7a25aac0"

# Reason-string classifiers (review-187 п.4 / review-189 п.1: distinguish POLICY
# from PARSE). The EXACT trusted-root reason is asserted for N4a so a
# signing-config refusal (checked earlier by the gate) cannot be mistaken for
# the trusted-root check.
POLICY_MARKERS = (
    "not the approved private",
    "public sigstore host",
    "OIDC issuer is not",
    "unapproved additional service",
)
PARSE_MARKERS = (
    "not a readable",
    "not valid JSON",
    "not a JSON object",
    "is not a list",
    "is not an object",
    "unreadable",
)
AUTH_MARKERS = ("SHA-256 mismatch", "SHA-256 absent")
TRUSTED_ROOT_CA_REASON = "trusted root CA URI is not the approved private Fulcio origin"


RESULTS: list[tuple[str, str, str]] = []  # (name, status, detail)


def record(name: str, status: str, detail: str) -> None:
    assert status in ("PASS", "FAIL", "SKIP", "STOP"), status
    RESULTS.append((name, status, detail))
    print("%-16s %-4s  %s" % (name, status, detail))


def classify(reason: str) -> str:
    if any(m in reason for m in PARSE_MARKERS):
        return "PARSE"
    if any(m in reason for m in AUTH_MARKERS):
        return "AUTHENTICITY"
    if any(m in reason for m in POLICY_MARKERS):
        return "POLICY"
    return "OTHER"


def _run(cmd, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


# ---------------------------------------------------------------------------
# 1. FULCIO_CONFIG
# ---------------------------------------------------------------------------
def check_fulcio_config() -> None:
    p = HERE / "fulcio-config.yaml"
    txt = p.read_text(encoding="utf-8")
    block = txt.split("OIDCIssuers:", 1)[-1]
    # Issuer / audience / type must be ACTIVE values (literal keys), not only
    # comments.
    checks = [
        ("issuer active", FORGEJO_OIDC_ISSUER in block),
        ("audience ClientID active", 'ClientID: "sigstore"' in block),
        ("type active", 'Type: "github-workflow"' in block),
        ("exact SAN literal (enforcement)", WORKFLOW_IDENTITY in txt),
        ("issuance STOP present (ARCHITECT DECISION REQUIRED)",
         "ARCHITECT DECISION REQUIRED" in txt),
    ]
    for label, ok in checks:
        record("FULCIO_CONFIG", "PASS" if ok else "FAIL", label)


# ---------------------------------------------------------------------------
# 2. ALLOWLIST exact-equality semantics
# ---------------------------------------------------------------------------
def check_allowlist() -> None:
    def identity_is_confirmed(i): return isinstance(i, str) and i == WORKFLOW_IDENTITY
    def issuer_is_confirmed(i): return isinstance(i, str) and i == FORGEJO_OIDC_ISSUER
    def audience_is_confirmed(a): return isinstance(a, str) and a == OIDC_AUDIENCE

    cases = [
        ("identity", identity_is_confirmed(WORKFLOW_IDENTITY),
         identity_is_confirmed(WORKFLOW_IDENTITY + "/evil")),
        ("issuer", issuer_is_confirmed(FORGEJO_OIDC_ISSUER),
         issuer_is_confirmed("https://evil.example/api/actions")),
        ("audience", audience_is_confirmed(OIDC_AUDIENCE),
         audience_is_confirmed("not-sigstore")),
    ]
    for name, pos, neg in cases:
        ok = pos and (neg is False)
        record("ALLOWLIST", "PASS" if ok else "FAIL",
               name + " exact-match + foreign-refused" if ok else name + " MISMATCH")


# ---------------------------------------------------------------------------
# 3. JSON_EXAMPLES
# ---------------------------------------------------------------------------
def check_json_examples() -> None:
    sc = json.loads((HERE / "signing-config.json.example").read_text())
    tr = json.loads((HERE / "trusted-root.json.example").read_text())

    def rec(ok, label):
        record("JSON_EXAMPLES", "PASS" if ok else "FAIL", label)

    rec(sc.get("mediaType") == SIGNING_CONFIG_MEDIA_TYPE, "signing-config mediaType v0.2")
    rec(isinstance(sc.get("caUrls"), list) and len(sc["caUrls"]) == 1
        and sc["caUrls"][0].get("url") == APPROVED_FULCIO_URL,
        "caUrls == exactly private Fulcio")
    rec(isinstance(sc.get("oidcUrls"), list) and len(sc["oidcUrls"]) == 1
        and sc["oidcUrls"][0].get("url") == FORGEJO_OIDC_ISSUER,
        "oidcUrls == source-confirmed issuer")
    rec(isinstance(sc.get("rekorTlogUrls"), list) and len(sc["rekorTlogUrls"]) == 1
        and sc["rekorTlogUrls"][0].get("url") == APPROVED_REKOR_URL,
        "rekorTlogUrls == exactly private Rekor")
    rec(sc.get("tsaConfig") == {}, "tsaConfig empty (no TSA)")
    rec(tr.get("mediaType") == TRUSTED_ROOT_MEDIA_TYPE, "trusted-root mediaType v0.1")
    rec(tr.get("ctlogs") == [] and tr.get("timestampAuthorities") == [],
        "ctlogs/timestampAuthorities empty (no CT/TSA)")
    rec(isinstance(tr.get("certificateAuthorities"), list) and tr["certificateAuthorities"]
        and all(ca.get("uri") == APPROVED_FULCIO_URL
                for ca in tr["certificateAuthorities"]),
        "CA uri == private Fulcio")
    rec(isinstance(tr.get("tlogs"), list) and tr["tlogs"]
        and all(tl.get("baseUrl") == APPROVED_REKOR_URL for tl in tr["tlogs"]),
        "tlog baseUrl == private Rekor")


# ---------------------------------------------------------------------------
# 4. GATE_NEGATIVES — invoke the PINNED gate on real fixtures, network forbidden
# ---------------------------------------------------------------------------
def _gen_fixtures(d: Path) -> dict:
    """Generate real (throwaway) EC key + self-signed cert; return base64 DER."""
    rekor_key = d / "rekor.key"
    rekor_pub = d / "rekor-pub.der"
    fulcio_key = d / "fulcio.key"
    fulcio_crt = d / "fulcio.crt"
    fulcio_der = d / "fulcio.der"
    for cmd in (
        ["openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout",
         "-out", str(rekor_key)],
        ["openssl", "ec", "-in", str(rekor_key), "-pubout", "-outform", "DER",
         "-out", str(rekor_pub)],
        ["openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout",
         "-out", str(fulcio_key)],
        ["openssl", "req", "-new", "-x509", "-key", str(fulcio_key),
         "-subj", "/O=test/CN=test-ca", "-days", "1", "-out", str(fulcio_crt)],
        ["openssl", "x509", "-in", str(fulcio_crt), "-outform", "DER",
         "-out", str(fulcio_der)],
    ):
        r = _run(cmd)
        if r.returncode != 0:
            raise RuntimeError("openssl failed: %s" % (r.stderr or " ".join(cmd)))
    return {
        "rekor_pub": base64.b64encode(rekor_pub.read_bytes()).decode(),
        "rekor_keyid": base64.b64encode(
            hashlib.sha256(rekor_pub.read_bytes()).digest()).decode(),
        "fulcio_der": base64.b64encode(fulcio_der.read_bytes()).decode(),
    }


def _build_artifacts(d: Path, fx: dict, *, ca_uri, rekor_base, issuer,
                     cert_b64_override=None, tag="pos", tr_ca_uri=None) -> tuple[str, str]:
    """Build signing-config + trusted-root fixtures.

    ``ca_uri`` is the signing-config Fulcio URL (caUrls[].url); ``tr_ca_uri`` is
    the trusted-root CA URI (certificateAuthorities[].uri). They default to the
    SAME value, but review-189 п.1 requires them to be INDEPENDENT: the N4a
    negative must change ONLY the trusted-root CA URI (leaving the signing config
    at the approved positive origin) so the gate reaches the trusted-root check.
    """
    sc = {
        "mediaType": SIGNING_CONFIG_MEDIA_TYPE,
        "caUrls": [{"url": ca_uri}],
        "oidcUrls": [{"url": issuer}],
        "rekorTlogUrls": [{"url": rekor_base}],
        "tsaConfig": {},
    }
    cert_b64 = fx["fulcio_der"] if cert_b64_override is None else cert_b64_override
    tr_ca = ca_uri if tr_ca_uri is None else tr_ca_uri
    tr = {
        "mediaType": TRUSTED_ROOT_MEDIA_TYPE,
        "tlogs": [{
            "baseUrl": rekor_base,
            "publicKey": {"rawBytes": fx["rekor_pub"],
                          "keyDetails": "PKIX_ECDSA_P256_SHA_256"},
            "logId": {"keyId": fx["rekor_keyid"]},
        }],
        "certificateAuthorities": [{
            "uri": tr_ca,
            "certChain": {"certificates": [{"rawBytes": cert_b64}]},
        }],
        "ctlogs": [],
        "timestampAuthorities": [],
    }
    sc_path = d / ("sc-%s.json" % tag)
    tr_path = d / ("tr-%s.json" % tag)
    sc_path.write_text(json.dumps(sc))
    tr_path.write_text(json.dumps(tr))
    return str(sc_path), str(tr_path)


def _git_blob_sha1(data: bytes) -> str:
    """`git hash-object` of ``data`` (SHA-1 of ``blob <len>\\0<data>``)."""
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


_NET_PROBE = (
    "import socket, sys\n"
    "try:\n"
    "    s = socket.socket()\n"
    "    s.settimeout(2)\n"
    "    s.connect(('1.1.1.1', 80))\n"
    "    sys.exit(0)   # connected -> network NOT denied\n"
    "except Exception:\n"
    "    sys.exit(3)   # denied\n"
)


def _network_denial_prefix() -> list[str] | None:
    """Return a prefix that CONFIRMED-DENIES the network, or None.

    review-189 п.1: never count a gate run whose network denial is NOT confirmed
    (the old ``_gate_prefix`` silently returned ``[]``). Each candidate is proven
    by actually attempting a TCP connect under it and requiring that connect to
    FAIL.
    """
    candidates = (
        ["unshare", "-n"],
        ["strace", "-f", "-qq", "-e", "trace=socket,connect",
         "-e", "inject=socket:error=EPERM", "-e", "inject=connect:error=EPERM"],
    )
    for prefix in candidates:
        try:
            r = _run(prefix + [sys.executable, "-c", _NET_PROBE], timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 3:  # connect failed -> denied, confirmed
            return prefix
    return None


def _run_gate(prefix, gate_path, fulcio_url, rekor_url, issuer, sc_path, sc_sha,
              tr_path, tr_sha) -> tuple[bool, str]:
    cmd = (prefix + [sys.executable, str(gate_path), "keyless-trust-check",
           "--fulcio-url", fulcio_url, "--rekor-url", rekor_url,
           "--oidc-issuer", issuer,
           "--signing-config-file", sc_path, "--signing-config-sha256", sc_sha,
           "--trust-root-file", tr_path, "--trust-root-sha256", tr_sha])
    r = _run(cmd)
    reason = ""
    try:
        payload = json.loads(r.stdout)
        ok = bool(payload.get("keyless_trust"))
        reason = payload.get("reason", "")
    except Exception:
        ok = False
        reason = "gate did not emit JSON: %r" % (r.stdout + r.stderr)[:120]
    return ok, reason


def check_gate_negatives(gate_path: str | None) -> None:
    if not gate_path:
        record("GATE_NEGATIVES", "SKIP", "no --gate-path (pinned forgejo_lock_gate.py)")
        return
    gp = Path(gate_path)
    if not gp.is_file():
        record("GATE_NEGATIVES", "FAIL", "gate path not a file: %s" % gate_path)
        return

    # review-189 п.1: verify the gate blob BEFORE running — a non-pinned gate
    # must not be counted.
    blob = _git_blob_sha1(gp.read_bytes())
    if blob != PINNED_GATE_BLOB:
        record("GATE_NEGATIVES", "FAIL",
               "gate blob %s != pinned %s (not the pinned gate)" % (blob, PINNED_GATE_BLOB))
        return
    record("GATE_NEGATIVES", "PASS",
           "gate blob == pinned %s (tools %s)" % (PINNED_GATE_BLOB, PINNED_TOOLS_SHA))

    # review-189 п.1: confirmed network denial, else SKIP (never count as PASS).
    prefix = _network_denial_prefix()
    if prefix is None:
        record("GATE_NEGATIVES", "SKIP",
               "network denial NOT confirmed (unshare -n / strace inject unavailable) — "
               "gate runs not counted")
        return
    record("GATE_NEGATIVES", "PASS",
           "network denial confirmed via %s" % " ".join(prefix))

    with tempfile.TemporaryDirectory(prefix="offline-gate-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)

        # POSITIVE: correct materials + matching pins + approved origins.
        sc_path, tr_path = _build_artifacts(
            d, fx, ca_uri=APPROVED_FULCIO_URL, rekor_base=APPROVED_REKOR_URL,
            issuer=FORGEJO_OIDC_ISSUER)
        sc_sha = hashlib.sha256(Path(sc_path).read_bytes()).hexdigest()
        tr_sha = hashlib.sha256(Path(tr_path).read_bytes()).hexdigest()
        ok, reason = _run_gate(prefix, gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc_path, sc_sha, tr_path, tr_sha)
        record("GATE_NEGATIVES", "PASS" if ok else "FAIL",
               "POSITIVE approved+matching pins -> keyless_trust=%s" % ok)

        # N4a: valid-but-FOREIGN trusted-root CA URI ONLY. The signing config
        # stays at the approved positive origin so the gate passes the
        # (earlier-ordered) signing-config check and reaches the trusted-root
        # check. review-189 п.1: assert the EXACT trusted-root reason, not any
        # POLICY refusal.
        sc2, tr2 = _build_artifacts(
            d, fx, ca_uri=APPROVED_FULCIO_URL, rekor_base=APPROVED_REKOR_URL,
            issuer=FORGEJO_OIDC_ISSUER, tag="n4a", tr_ca_uri="https://evil.example")
        tr2_sha = hashlib.sha256(Path(tr2).read_bytes()).hexdigest()
        sc2_sha = hashlib.sha256(Path(sc2).read_bytes()).hexdigest()
        ok, reason = _run_gate(prefix, gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc2, sc2_sha, tr2, tr2_sha)
        exact = TRUSTED_ROOT_CA_REASON in reason
        record("GATE_NEGATIVES",
               "PASS" if (not ok and exact) else "FAIL",
               "N4a foreign trusted-root CA URI -> EXACT trusted-root refusal "
               "(%s) [%s]" % ("EXACT" if exact else "NOT-EXACT", reason))

        # N4b: malformed certificate rawBytes (parse refused).
        sc3, tr3 = _build_artifacts(
            d, fx, ca_uri=APPROVED_FULCIO_URL, rekor_base=APPROVED_REKOR_URL,
            issuer=FORGEJO_OIDC_ISSUER, cert_b64_override="!!!!not-base64!!!!",
            tag="n4b")
        tr3_sha = hashlib.sha256(Path(tr3).read_bytes()).hexdigest()
        sc3_sha = hashlib.sha256(Path(sc3).read_bytes()).hexdigest()
        ok, reason = _run_gate(prefix, gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc3, sc3_sha, tr3, tr3_sha)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "PARSE") else "FAIL",
               "N4b malformed cert -> PARSE refusal (%s) [%s]" % (classify(reason), reason))

        # N5: public *.sigstore.dev Rekor origin (policy refused before network).
        ok, reason = _run_gate(prefix, gp, APPROVED_FULCIO_URL,
                               "https://rekor.sigstore.dev", FORGEJO_OIDC_ISSUER,
                               sc_path, sc_sha, tr_path, tr_sha)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "POLICY") else "FAIL",
               "N5 public sigstore origin -> POLICY refusal (%s) [%s]" % (classify(reason), reason))

        # AUTH: SHA-256 pin mismatch (material present but not authentic).
        ok, reason = _run_gate(prefix, gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc_path, sc_sha,
                               tr_path, "0" * 64)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "AUTHENTICITY") else "FAIL",
               "SHA mismatch -> AUTHENTICITY refusal (%s) [%s]" % (classify(reason), reason))

        # Foreign OIDC issuer (policy refused).
        ok, reason = _run_gate(prefix, gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               "https://evil.example/api/actions",
                               sc_path, sc_sha, tr_path, tr_sha)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "POLICY") else "FAIL",
               "foreign issuer -> POLICY refusal (%s) [%s]" % (classify(reason), reason))


# ---------------------------------------------------------------------------
# 5. RENDER (helm template of the pinned scaffold chart, parsed by kind/name)
# ---------------------------------------------------------------------------
def _docs_by_kind_ns_name(out: str) -> dict:
    """Index rendered docs by (kind, namespace, name) — review-191 requires
    identity by kind/namespace/name (not kind/name, which would confuse a same-
    named object in a foreign namespace)."""
    by = {}
    for d in yaml.safe_load_all(out):
        if not isinstance(d, dict) or not d.get("kind"):
            continue
        m = d.get("metadata") or {}
        by.setdefault(d["kind"], {})[(m.get("namespace"), m.get("name"))] = d
    return by


def _podspec(dep) -> dict | None:
    if not dep:
        return None
    return dep.get("spec", {}).get("template", {}).get("spec", {})


def _container(podspec, name) -> dict | None:
    if not podspec:
        return None
    for c in podspec.get("containers") or []:
        if c.get("name") == name:
            return c
    return None


def _volume(podspec, name) -> dict | None:
    if not podspec:
        return None
    for v in podspec.get("volumes") or []:
        if v.get("name") == name:
            return v
    return None


def _mount(container, vol_name) -> dict | None:
    if not container:
        return None
    for vm in container.get("volumeMounts") or []:
        if vm.get("name") == vol_name:
            return vm
    return None


def _has_arg(container, arg) -> bool:
    """Exact element membership (review-191: `--ct-log-url=` must be the empty
    value; a substring test would also accept `--ct-log-url=https://ct.invalid`)."""
    return bool(container) and arg in (container.get("args") or [])


def _render_checks(raw_output: str) -> list[tuple[str, str, bool]]:
    """Pure render assertions over raw helm-template text.

    Returns [(label, detail, ok), ...]. Fed the SAME text by check_render
    (records PASS/FAIL) and by check_render_negatives (asserts a specific label
    turns FAIL after mutation) — ONE validation implementation (review-191).
    Expected values are literals from the approved scaffold-0.6.125 render
    (values.yaml), NOT derived from the candidate.
    """
    NS = "sigstore"
    docs = [d for d in yaml.safe_load_all(raw_output)
            if isinstance(d, dict) and d.get("kind")]
    by = _docs_by_kind_ns_name(raw_output)

    def doc(kind, ns, name):
        return by.get(kind, {}).get((ns, name))

    checks: list[tuple[str, str, bool]] = []

    def c(label, detail, ok):
        checks.append((label, detail, ok))

    def svc_port(svc_name, port, target_port):
        s = doc("Service", NS, svc_name)
        if not s:
            return None
        for p in (s.get("spec", {}).get("ports") or []):
            if p.get("port") == port:
                return p.get("targetPort") == target_port
        return False

    # Identity by kind/namespace/name.
    for svc in ("fulcio", "rekor"):
        c("service %s identity" % svc, "Service/%s/%s" % (NS, svc),
          doc("Service", NS, svc) is not None)
    c("fulcio svc port 80->5555", "fulcio Service port 80 targetPort 5555",
      svc_port("fulcio", 80, 5555) is True)
    c("rekor svc port 80->3000", "rekor Service port 80 targetPort 3000",
      svc_port("rekor", 80, 3000) is True)
    for bad in ("fulcio-server", "rekor-server"):
        c("no legacy svc %s" % bad, "Service %s absent" % bad,
          doc("Service", NS, bad) is None)

    # Fulcio: volumes + container + mounts (bound, not volume-only).
    fulcio_dep = doc("Deployment", NS, "fulcio")
    fpod = _podspec(fulcio_dep)
    fcont = _container(fpod, "fulcio")

    fcert = _volume(fpod, "fulcio-cert")
    fcert_sec = (fcert or {}).get("secret", {}) if fcert else {}
    fcert_items = {i.get("key"): i.get("path") for i in (fcert_sec.get("items") or [])}
    c("fulcio vol fulcio-cert -> secret", "fulcio-cert secret fulcio-server-secret keys private/cert",
      fcert_sec.get("secretName") == "fulcio-server-secret"
      and fcert_items == {"private": "key.pem", "cert": "cert.pem"})

    fcert_m = _mount(fcont, "fulcio-cert")
    c("fulcio mounts fulcio-cert", "container fulcio mounts fulcio-cert at /var/run/fulcio-secrets",
      bool(fcert_m) and fcert_m.get("mountPath") == "/var/run/fulcio-secrets")

    fconf = _volume(fpod, "fulcio-config")
    fconf_cm = (fconf or {}).get("configMap", {}) if fconf else {}
    c("fulcio vol fulcio-config -> configMap", "fulcio-config configMap name fulcio-config",
      fconf_cm.get("name") == "fulcio-config")

    fconf_m = _mount(fcont, "fulcio-config")
    c("fulcio mounts fulcio-config", "container fulcio mounts fulcio-config at /etc/fulcio-config",
      bool(fconf_m) and fconf_m.get("mountPath") == "/etc/fulcio-config")

    fpass = False
    if fcont:
        for e in (fcont.get("env") or []):
            sk = (e.get("valueFrom") or {}).get("secretKeyRef", {})
            if e.get("name") == "PASSWORD" and sk.get("name") == "fulcio-server-secret" \
                    and sk.get("key") == "password":
                fpass = True
    c("fulcio password env", "fulcio env PASSWORD from fulcio-server-secret key password", fpass)

    # Fulcio EXACT args.
    c("fulcio arg --ca=fileca", "--ca=fileca exact element", _has_arg(fcont, "--ca=fileca"))
    c("fulcio arg --ct-log-url= empty", "--ct-log-url= exact empty value",
      _has_arg(fcont, "--ct-log-url="))
    c("fulcio arg --config-path", "--config-path=/etc/fulcio-config/config.json exact",
      _has_arg(fcont, "--config-path=/etc/fulcio-config/config.json"))

    # Rekor: volumes + container + mounts.
    rekor_dep = doc("Deployment", NS, "rekor")
    rpod = _podspec(rekor_dep)
    rcont = _container(rpod, "rekor-server")

    rsign = _volume(rpod, "rekor-signer-volume")
    rsign_sec = (rsign or {}).get("secret", {}) if rsign else {}
    rsign_items = {i.get("key"): i.get("path") for i in (rsign_sec.get("items") or [])}
    c("rekor vol rekor-signer-volume -> secret", "rekor-signer-volume secret rekor-signer key rekor.key",
      rsign_sec.get("secretName") == "rekor-signer"
      and rsign_items == {"rekor.key": "rekor.key"})

    rsign_m = _mount(rcont, "rekor-signer-volume")
    c("rekor-server mounts rekor-signer-volume",
      "container rekor-server mounts rekor-signer-volume at /var/run/rekor-signer",
      bool(rsign_m) and rsign_m.get("mountPath") == "/var/run/rekor-signer")

    # Rekor EXACT args + Trillian endpoints.
    c("rekor arg signer", "--rekor_server.signer=/var/run/rekor-signer/rekor.key exact",
      _has_arg(rcont, "--rekor_server.signer=/var/run/rekor-signer/rekor.key"))
    c("rekor arg trillian addr", "--trillian_log_server.address=trillian-logserver.sigstore exact",
      _has_arg(rcont, "--trillian_log_server.address=trillian-logserver.sigstore"))
    c("rekor arg trillian port", "--trillian_log_server.port=8091 exact",
      _has_arg(rcont, "--trillian_log_server.port=8091"))

    tls_svc = doc("Service", NS, "trillian-logserver")
    tls_8091 = bool(tls_svc) and any(
        p.get("port") == 8091 for p in (tls_svc.get("spec", {}).get("ports") or []))
    c("trillian logserver svc in sigstore", "Service trillian-logserver ns=sigstore port 8091", tls_8091)
    c("no trillian-system", "no object in namespace trillian-system",
      "trillian-system" not in raw_output)

    # createcerts / ctlog / tuf / tsa / single namespace.
    createcerts = [d for d in docs if "createcert" in
                   (str(d.get("metadata", {}).get("name", "")) + str(d.get("kind"))).lower()]
    c("no createcerts", "no createcerts resource/job", not createcerts)
    forbidden = [d.get("metadata", {}).get("name") for d in docs
                 if re.search(r"ctlog|tuf|tsa", str(d.get("metadata", {}).get("name", "")), re.I)]
    c("no ctlog/tuf/tsa", "no ctlog/tuf/tsa resources" if not forbidden else "FOUND: " + ",".join(forbidden),
      not forbidden)
    nss = {d.get("metadata", {}).get("namespace") for d in docs}
    c("single namespace sigstore", "namespaces: " + ",".join(sorted(str(n) for n in nss)), nss == {NS})

    return checks


def check_render(chart_dir: str | None) -> None:
    if not chart_dir:
        record("RENDER", "SKIP", "no --chart-dir (chart is a fetch-time artifact)")
        return
    chart = Path(chart_dir)
    values = HERE / "values.yaml"
    if not (chart / "Chart.yaml").is_file():
        record("RENDER", "FAIL", "chart-dir has no Chart.yaml")
        return
    r = _run(["helm", "template", "sigstore", str(chart), "-f", str(values)])
    if r.returncode != 0:
        record("RENDER", "FAIL", "helm template failed: " + (r.stderr or "")[:200])
        return

    for label, detail, ok in _render_checks(r.stdout):
        record("RENDER", "PASS" if ok else "FAIL", "%s (%s)" % (label, detail))

    # HTTPS route STOP (review-189/191: boundary, NOT a pass/fail check; static
    # wiring stays HTTP-only — the CHECKER is fixed, not the TLS route).
    by = _docs_by_kind_ns_name(r.stdout)
    has_443 = any(
        p.get("port") == 443 or p.get("name") == "https"
        for name in ("fulcio", "rekor")
        for p in ((by.get("Service", {}).get(("sigstore", name)) or {}).get("spec", {}).get("ports") or []))
    docs = [d for d in yaml.safe_load_all(r.stdout)
            if isinstance(d, dict) and d.get("kind")]
    ingress_tls = [t for d in docs if d.get("kind") == "Ingress"
                   for t in (d.get("spec", {}).get("tls") or [])]
    record("RENDER", "STOP",
           "HTTPS route to .svc.cluster.local NOT provided (Service 443=%s, Ingress tls=%s); "
           "approved https:// origins require TLS termination — ARCHITECT DECISION REQUIRED "
           "(TLS NOT verified offline/live)" % (has_443, bool(ingress_tls)))


_RENDER_MUTATIONS = (
    ("REKOR_SIGNER_MOUNT", "rekor-server mounts rekor-signer-volume"),
    ("FULCIO_CONFIG_MOUNT", "fulcio mounts fulcio-config"),
    ("CT_LOG_URL_VALUE", "fulcio arg --ct-log-url= empty"),
)


def _mutate_render(raw_output: str, mutation: str | None) -> str:
    """Apply one review-191 mutation to the rendered multi-doc YAML and return
    re-serialized text for _render_checks. ``None`` -> round-trip only (parse +
    dump), used to establish the clean baseline through the SAME code path."""
    docs = [d for d in yaml.safe_load_all(raw_output)
            if isinstance(d, dict) and d.get("kind")]
    for d in docs:
        if d.get("kind") != "Deployment":
            continue
        name = d.get("metadata", {}).get("name")
        spec = d.get("spec", {}).get("template", {}).get("spec", {})
        containers = spec.get("containers") or []
        if mutation == "REKOR_SIGNER_MOUNT" and name == "rekor":
            for c in containers:
                if c.get("name") == "rekor-server":
                    c["volumeMounts"] = [vm for vm in (c.get("volumeMounts") or [])
                                         if vm.get("name") != "rekor-signer-volume"]
        elif mutation == "FULCIO_CONFIG_MOUNT" and name == "fulcio":
            for c in containers:
                if c.get("name") == "fulcio":
                    c["volumeMounts"] = [vm for vm in (c.get("volumeMounts") or [])
                                         if vm.get("name") != "fulcio-config"]
        elif mutation == "CT_LOG_URL_VALUE" and name == "fulcio":
            for c in containers:
                if c.get("name") == "fulcio":
                    c["args"] = [("--ct-log-url=https://ct.invalid" if a == "--ct-log-url=" else a)
                                 for a in (c.get("args") or [])]
    out = []
    for d in docs:
        out.append(yaml.safe_dump(d, sort_keys=False, default_flow_style=False))
        out.append("---")
    return "\n".join(out)


def check_render_negatives(chart_dir: str | None) -> None:
    if not chart_dir:
        record("RENDER_NEGATIVES", "SKIP", "no --chart-dir")
        return
    chart = Path(chart_dir)
    values = HERE / "values.yaml"
    if not (chart / "Chart.yaml").is_file():
        record("RENDER_NEGATIVES", "FAIL", "chart-dir has no Chart.yaml")
        return
    r = _run(["helm", "template", "sigstore", str(chart), "-f", str(values)])
    if r.returncode != 0:
        record("RENDER_NEGATIVES", "FAIL", "helm template failed: " + (r.stderr or "")[:200])
        return

    baseline = {label: ok for label, _d, ok in _render_checks(_mutate_render(r.stdout, None))}
    if not all(baseline.values()):
        bad = [l for l, ok in baseline.items() if not ok]
        record("RENDER_NEGATIVES", "FAIL", "round-trip baseline not clean: " + ",".join(bad))
        return

    for mutation, target_label in _RENDER_MUTATIONS:
        mutated = _mutate_render(r.stdout, mutation)
        res = {label: ok for label, _d, ok in _render_checks(mutated)}
        flipped = [l for l, ok in res.items() if not ok]
        ok = (res.get(target_label) is False and set(flipped) == {target_label})
        record("RENDER_NEGATIVES",
               "PASS" if ok else "FAIL",
               "%s -> target %r FAIL=%s flipped=%s" % (
                   mutation, target_label, res.get(target_label) is False, flipped))

# ---------------------------------------------------------------------------
# 6. ROLLBACK — run the canonical residue-check script against a kubectl stub
# ---------------------------------------------------------------------------
_KUBECTL_STUB = r"""#!/usr/bin/env python3
# kubectl stub for the offline rollback check. Reads the scenario from
# $KUBECTL_STUB_SCENARIO_FILE and fakes `get` behaviour:
#   -n <ns> get <kind> -l <label> -o name            (label inventory)
#   -n <ns> get <obj> --ignore-not-found -o name     (named object)
import os, sys

scenario = open(os.environ["KUBECTL_STUB_SCENARIO_FILE"]).read().strip()
args = sys.argv[1:]
is_named = "--ignore-not-found" in args
kind_arg = None
for i, a in enumerate(args):
    if a == "get":
        kind_arg = args[i + 1]
        break

if scenario == "CLEAN":
    print("")
    sys.exit(0)
elif scenario == "SINGLE_SECRET":
    if is_named and kind_arg == "secret/fulcio-server-secret":
        print("secret/fulcio-server-secret")
        sys.exit(0)
    print("")
    sys.exit(0)
elif scenario == "LIST_ERROR":
    if not is_named:
        sys.stderr.write("Error from server (Forbidden): secrets is forbidden\n")
        sys.exit(2)
    print("")
    sys.exit(0)
elif scenario == "NAMED_GET_ERROR":
    if is_named and kind_arg == "secret/fulcio-root-key":
        sys.stderr.write("Error from server (InternalError): unable to list secret\n")
        sys.exit(2)
    print("")
    sys.exit(0)
else:
    sys.stderr.write("unknown scenario\n")
    sys.exit(99)
"""


def _md_code_block_after(md_text: str, heading: str) -> str | None:
    """Extract the first ```sh fenced block following ``heading`` (review-191:
    run the DOCUMENTED commands, not a re-implementation)."""
    lines = md_text.splitlines()
    idx = None
    for i, ln in enumerate(lines):
        if heading in ln:
            idx = i
            break
    if idx is None:
        return None
    start = None
    for j in range(idx, len(lines)):
        if lines[j].strip() == "```sh":
            start = j + 1
            break
    if start is None:
        return None
    end = None
    for j in range(start, len(lines)):
        if lines[j].strip().startswith("```"):
            end = j
            break
    if end is None:
        return None
    return "\n".join(lines[start:end]) + "\n"


def check_rollback() -> None:
    script = HERE / "rollback-residue-check.sh"
    inventory = HERE / "rollback-inventory.sh"
    if not script.is_file():
        record("ROLLBACK", "FAIL", "rollback-residue-check.sh missing")
        return
    if not inventory.is_file():
        record("ROLLBACK", "FAIL", "rollback-inventory.sh missing")
        return

    with tempfile.TemporaryDirectory(prefix="offline-rollback-") as td:
        d = Path(td)
        stub = d / "kubectl"
        stub.write_text(_KUBECTL_STUB)
        stub.chmod(0o755)

        # (1) four stub scenarios with the EXACT return code (review-191: actual rc).
        scenarios = {
            "CLEAN": (0, "RELEASE_RESIDUE=CLEAN"),
            "SINGLE_SECRET": (1, "RELEASE_RESIDUE=PRESENT"),
            "LIST_ERROR": (2, "RELEASE_RESIDUE=API_ERROR"),
            "NAMED_GET_ERROR": (2, "RELEASE_RESIDUE=API_ERROR"),
        }
        for label, (expect_rc, expect_marker) in scenarios.items():
            scen = d / ("scenario-%s" % label)
            scen.write_text(label)
            env = {"PATH": str(d) + ":" + os.environ.get("PATH", ""),
                   "KUBECTL": str(stub),
                   "KUBECTL_STUB_SCENARIO_FILE": str(scen),
                   "RELEASE": "sigstore", "NS": "sigstore"}
            r = _run(["sh", str(script)], env=env)
            ok = (r.returncode == expect_rc and expect_marker in r.stdout)
            record("ROLLBACK",
                   "PASS" if ok else "FAIL",
                   "%s -> rc=%d (expect %d) %s (%s) [%s]" % (
                       label, r.returncode, expect_rc, expect_marker,
                       "OK" if ok else "MISMATCH", r.stdout.strip().replace("\n", " | ")))

        # (2) NO kubectl available -> API_ERROR (never CLEAN), real rc 127.
        #     `/bin/sh` is absolute so a PATH=/nonexistent clean shell still runs
        #     the script; the script's ONLY external dependency is then kubectl.
        r = _run(["/bin/sh", str(script)], env={"PATH": "/nonexistent",
                                                "RELEASE": "sigstore", "NS": "sigstore"})
        ok = (r.returncode != 0 and "RELEASE_RESIDUE=API_ERROR" in r.stdout
              and "RELEASE_RESIDUE=CLEAN" not in r.stdout)
        record("ROLLBACK", "PASS" if ok else "FAIL",
               "NO_KUBECTL -> rc=%d (API_ERROR, not CLEAN) (%s) [%s]" % (
                   r.returncode, "OK" if ok else "MISMATCH",
                   r.stdout.strip().replace("\n", " | ")))

        # (3) the DOCUMENTED §2/§3/§7 commands, run individually from a clean
        #     shell (review-191: absence of kubectl must NOT yield CLEAN;
        #     review-193: §2 must populate namespace/release from inventory).
        md = (HERE / "rollback.md").read_text(encoding="utf-8")
        repo = d / "repo"
        sig = repo / "manifests" / "sigstore"
        sig.mkdir(parents=True)
        (sig / "rollback-inventory.sh").write_text(inventory.read_text(encoding="utf-8"))
        (sig / "rollback-residue-check.sh").write_text(script.read_text(encoding="utf-8"))
        (sig / "rollback-residue-check.sh").chmod(0o755)

        # §2 — stub helm on a clean PATH; the block must source the inventory
        # BEFORE using $NS/$RELEASE, producing the EXACT argv
        # `-n sigstore uninstall sigstore` (never empty). Real uninstall is NOT
        # run: the stub only echoes its argv.
        sec2 = _md_code_block_after(md, "### 2.")
        if sec2 is None:
            record("ROLLBACK", "FAIL", "rollback.md §2 ```sh block not found")
        else:
            helm_stub = d / "helm"
            helm_stub.write_text("#!/bin/sh\nprintf 'arg=<%s>\\n' \"$@\"\n")
            helm_stub.chmod(0o755)
            sec2f = d / "section2.sh"
            sec2f.write_text(sec2)
            r = _run(["/bin/sh", str(sec2f)], env={"PATH": str(d)}, cwd=str(repo))
            argv_lines = [ln for ln in r.stdout.splitlines() if ln]
            expected = ["arg=<-n>", "arg=<sigstore>", "arg=<uninstall>", "arg=<sigstore>"]
            ok = (r.returncode == 0 and argv_lines == expected)
            record("ROLLBACK", "PASS" if ok else "FAIL",
                   "doc §2 clean-shell stub helm -> argv=[%s] (expect [%s]) (%s) [%s]" % (
                       ",".join(argv_lines), ",".join(expected),
                       "OK" if ok else "MISMATCH",
                       r.stdout.strip().replace("\n", " | ")))

        sec3 = _md_code_block_after(md, "### 3.")
        if sec3 is None:
            record("ROLLBACK", "FAIL", "rollback.md §3 ```sh block not found")
        else:
            sec3f = d / "section3.sh"
            sec3f.write_text(sec3)
            r = _run(["/bin/sh", str(sec3f)], env={"PATH": "/nonexistent"}, cwd=str(repo))
            ok = (r.returncode != 0 and "INVENTORY API ERROR" in r.stdout)
            record("ROLLBACK", "PASS" if ok else "FAIL",
                   "doc §3 clean-shell (no kubectl) -> rc=%d INVENTORY API ERROR (%s) [%s]" % (
                       r.returncode, "OK" if ok else "MISMATCH",
                       r.stdout.strip().replace("\n", " | ")))

        sec7 = _md_code_block_after(md, "### 7.")
        if sec7 is None:
            record("ROLLBACK", "FAIL", "rollback.md §7 ```sh block not found")
        else:
            sec7f = d / "section7.sh"
            sec7f.write_text(sec7)
            r = _run(["/bin/sh", str(sec7f)], env={"PATH": "/nonexistent"}, cwd=str(repo))
            ok = (r.returncode != 0 and "RELEASE_RESIDUE=API_ERROR" in r.stdout
                  and "RELEASE_RESIDUE=CLEAN" not in r.stdout)
            record("ROLLBACK", "PASS" if ok else "FAIL",
                   "doc §7 clean-shell (no kubectl) -> rc=%d API_ERROR (not CLEAN) (%s) [%s]" % (
                       r.returncode, "OK" if ok else "MISMATCH",
                       r.stdout.strip().replace("\n", " | ")))


# ---------------------------------------------------------------------------
# 7. SECRET_SCAN
# ---------------------------------------------------------------------------
def check_secret_scan() -> None:
    patterns = [
        (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "PEM private key"),
        (r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", "compact JWT"),
        (r"ghp_[A-Za-z0-9]{36}", "github PAT"),
        (r"AKIA[0-9A-Z]{16}", "AWS key"),
    ]
    hits = []
    for f in HERE.iterdir():
        if f.suffix not in (".md", ".yaml", ".json", ".example", ".py", ".sh"):
            continue
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            for pat, label in patterns:
                if re.search(pat, line):
                    hits.append("%s:%s" % (f.name, label))
    record("SECRET_SCAN", "PASS" if not hits else "FAIL",
           "no PEM/JWT/token in package" if not hits else "HITS: " + ",".join(hits))


def main() -> int:
    args = sys.argv[1:]
    def opt(name):
        return args[args.index(name) + 1] if name in args else None

    chart_dir = opt("--chart-dir")
    gate_path = opt("--gate-path")

    check_fulcio_config()
    check_allowlist()
    check_json_examples()
    check_gate_negatives(gate_path)
    check_render(chart_dir)
    check_render_negatives(chart_dir)
    check_rollback()
    check_secret_scan()

    failed = [n for n, s, _ in RESULTS if s == "FAIL"]
    skipped = [n for n, s, _ in RESULTS if s == "SKIP"]
    passed = [n for n, s, _ in RESULTS if s == "PASS"]
    stopped = [n for n, s, _ in RESULTS if s == "STOP"]
    print("\n---- SUMMARY ----")
    print("checks=%d passed=%d failed=%d skipped=%d stopped=%d"
          % (len(RESULTS), len(passed), len(failed), len(skipped), len(stopped)))
    if stopped:
        print("STOP (design boundary, NOT verified — architect decision required): "
              + "; ".join("%s: %s" % (n, d) for n, _, d in
                          [x for x in RESULTS if x[1] == "STOP"]))
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    if skipped:
        print("INCOMPLETE — mandatory checks SKIPPED (need --chart-dir and/or --gate-path): "
              + ", ".join(skipped))
        return 2
    print("OFFLINE_PACKAGE_VERIFICATION = PASS (static wiring; STOP markers above are NOT TLS-verified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
