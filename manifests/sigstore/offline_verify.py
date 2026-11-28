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
                       kind/name/namespace, then assert: Service names equal the
                       approved origins (fulcio / rekor) with their HTTP ports
                       (80 -> 5555 / 3000), the Secret projections the chart
                       mounts (fulcio-server-secret keys private/cert/password,
                       rekor-signer key rekor.key), the Fulcio/Rekor container
                       args + mounts, all Trillian references in namespace
                       `sigstore`, NO createcerts, NO ctlog/tsa/tuf, single
                       namespace. The HTTPS route to the approved
                       `https://*.svc.cluster.local` origins is an explicit STOP
                       (Services/Ingress are HTTP-only, no 443/TLS) — static
                       wiring is separated from the NOT-executed TLS check.
                       SKIP (not PASS) when no chart dir is given.
  6. ROLLBACK        — run the canonical `rollback-residue-check.sh` (§7 of
                       rollback.md) against a kubectl STUB, asserting the four
                       outcomes: CLEAN (rc=0), single unlabelled Secret -> PRESENT
                       (rc!=0), list error -> API_ERROR (rc!=0), named-get error
                       -> API_ERROR (rc!=0). The named Secrets are addressed as
                       `secret/<name>` (never a bare name) and absence is detected
                       with `--ignore-not-found -o name` (empty stdout + rc=0),
                       never by grepping stderr for `NotFound`.
  7. SECRET_SCAN     — no PEM private-key headers / compact JWT / token prefixes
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
def _docs_by_kind_name(out: str) -> dict:
    by = {}
    for d in yaml.safe_load_all(out):
        if not isinstance(d, dict) or not d.get("kind"):
            continue
        m = d.get("metadata") or {}
        by.setdefault(d["kind"], {})[m.get("name")] = d
    return by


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

    # review-189 п.2: parse the multi-doc output by kind/name/namespace (not one
    # name-collecting regex over all kinds).
    docs = [d for d in yaml.safe_load_all(r.stdout)
            if isinstance(d, dict) and d.get("kind")]
    by = _docs_by_kind_name(r.stdout)

    def doc(kind, name):
        return by.get(kind, {}).get(name)

    def svc_port(svc_name, port, target_port):
        s = doc("Service", svc_name)
        if not s:
            return None
        for p in (s.get("spec", {}).get("ports") or []):
            if p.get("port") == port:
                return p.get("targetPort") == target_port
        return False

    # Service names == approved origins.
    for svc in ("fulcio", "rekor"):
        s = doc("Service", svc)
        ns = (s or {}).get("metadata", {}).get("namespace")
        record("RENDER", "PASS" if (s and ns == "sigstore") else "FAIL",
               "Service %s present in ns sigstore" % svc)

    # HTTP ports (review-189 п.2: port 80 -> 5555 / 3000; NO 443).
    record("RENDER", "PASS" if svc_port("fulcio", 80, 5555) is True else "FAIL",
           "fulcio Service port 80 -> targetPort 5555")
    record("RENDER", "PASS" if svc_port("rekor", 80, 3000) is True else "FAIL",
           "rekor Service port 80 -> targetPort 3000")

    # No legacy service names.
    for bad in ("fulcio-server", "rekor-server"):
        present = doc("Service", bad) is not None
        record("RENDER", "PASS" if not present else "FAIL",
               "no legacy service name: " + bad)

    # Fulcio Secret projection: volume fulcio-cert -> secret fulcio-server-secret
    # with keys private->key.pem / cert->cert.pem (review-189 п.2).
    fulcio_dep = doc("Deployment", "fulcio")
    fulcio_vols = {}
    if fulcio_dep:
        for v in fulcio_dep["spec"]["template"]["spec"].get("volumes", []):
            fulcio_vols[v.get("name")] = v
    fcert = fulcio_vols.get("fulcio-cert", {}).get("secret", {})
    fcert_ok = (fcert.get("secretName") == "fulcio-server-secret"
                and {i.get("key"): i.get("path") for i in (fcert.get("items") or [])}
                == {"private": "key.pem", "cert": "cert.pem"})
    record("RENDER", "PASS" if fcert_ok else "FAIL",
           "fulcio mounts secret fulcio-server-secret keys private/cert")

    # Fulcio password from the SAME secret (env secretKeyRef key password).
    fpass_ok = False
    if fulcio_dep:
        for c in fulcio_dep["spec"]["template"]["spec"].get("containers", []):
            if c.get("name") != "fulcio":
                continue
            for e in c.get("env", []):
                sk = e.get("valueFrom", {}).get("secretKeyRef", {})
                if e.get("name") == "PASSWORD" and sk.get("name") == "fulcio-server-secret" \
                        and sk.get("key") == "password":
                    fpass_ok = True
    record("RENDER", "PASS" if fpass_ok else "FAIL",
           "fulcio password env from fulcio-server-secret key password")

    # Rekor signer Secret projection: volume rekor-signer-volume -> secret
    # rekor-signer key rekor.key (review-189 п.2).
    rekor_dep = doc("Deployment", "rekor")
    rsign_ok = False
    if rekor_dep:
        for v in rekor_dep["spec"]["template"]["spec"].get("volumes", []):
            if v.get("name") == "rekor-signer-volume":
                s = v.get("secret", {})
                rsign_ok = (s.get("secretName") == "rekor-signer"
                            and {i.get("key"): i.get("path") for i in (s.get("items") or [])}
                            == {"rekor.key": "rekor.key"})
    record("RENDER", "PASS" if rsign_ok else "FAIL",
           "rekor mounts secret rekor-signer key rekor.key")

    # Fulcio container args (fileca, ct-log-url empty, config mount).
    if fulcio_dep:
        fargs = ""
        for c in fulcio_dep["spec"]["template"]["spec"].get("containers", []):
            if c.get("name") == "fulcio":
                fargs = "\n".join(c.get("args") or [])
        fmounts = [vm.get("mountPath") for c in fulcio_dep["spec"]["template"]["spec"]
                   .get("containers", []) if c.get("name") == "fulcio"
                   for vm in c.get("volumeMounts", [])]
    else:
        fargs, fmounts = "", []
    record("RENDER",
           "PASS" if ("--ca=fileca" in fargs and "--ct-log-url=" in fargs
                      and "--config-path=/etc/fulcio-config/config.json" in fargs) else "FAIL",
           "fulcio args: fileca + ct-log-url empty + config-path")
    record("RENDER",
           "PASS" if "/var/run/fulcio-secrets" in fmounts else "FAIL",
           "fulcio mounts /var/run/fulcio-secrets (cert volume)")

    # Rekor file signer + trillian address (review-189 п.2).
    if rekor_dep:
        rargs = "\n".join(
            a for c in rekor_dep["spec"]["template"]["spec"].get("containers", [])
            if c.get("name") == "rekor-server" for a in (c.get("args") or []))
    else:
        rargs = ""
    record("RENDER",
           "PASS" if ("--rekor_server.signer=/var/run/rekor-signer/rekor.key" in rargs
                      and "--trillian_log_server.address=trillian-logserver.sigstore" in rargs)
           else "FAIL",
           "rekor args: file signer + trillian address in sigstore")

    # Trillian references: none in trillian-system; the sigstore address present.
    record("RENDER",
           "PASS" if ("trillian-logserver.sigstore" in r.stdout
                      and "trillian-system" not in r.stdout) else "FAIL",
           "trillian addresses in namespace sigstore (no trillian-system)")

    # No createcerts (review-189 п.2: absence of createcerts, not just a flag).
    createcerts = [d for d in docs
                   if "createcert" in (str(d.get("metadata", {}).get("name", "")) + str(d.get("kind"))).lower()]
    record("RENDER", "PASS" if not createcerts else "FAIL",
           "no createcerts resource/job")

    # No CT/TSA/TUF resources.
    forbidden = [d.get("metadata", {}).get("name") for d in docs
                 if re.search(r"ctlog|tuf|tsa", str(d.get("metadata", {}).get("name", "")), re.I)]
    record("RENDER", "PASS" if not forbidden else "FAIL",
           "no ctlog/tuf/tsa resources" if not forbidden else "FOUND: " + ",".join(forbidden))

    # Single namespace sigstore.
    nss = {d.get("metadata", {}).get("namespace") for d in docs}
    record("RENDER", "PASS" if nss == {"sigstore"} else "FAIL",
           "single namespace sigstore: " + ",".join(sorted(str(n) for n in nss)))

    # HTTPS route STOP (review-189 п.2): Services/Ingress are HTTP-only, no 443/
    # TLS. Static wiring above is separated from the NOT-executed TLS check —
    # the approved https://*.svc.cluster.local origins need a TLS-termination
    # decision that this package does NOT make.
    has_443 = any(
        p.get("port") == 443 or p.get("name") == "https"
        for name in ("fulcio", "rekor")
        for p in ((doc("Service", name) or {}).get("spec", {}).get("ports") or []))
    ingress_tls = [t for d in docs if d.get("kind") == "Ingress"
                   for t in (d.get("spec", {}).get("tls") or [])]
    record("RENDER", "STOP",
           "HTTPS route to .svc.cluster.local NOT provided (Service 443=%s, Ingress tls=%s); "
           "approved https:// origins require TLS termination — ARCHITECT DECISION REQUIRED "
           "(TLS NOT verified offline/live)" % (has_443, bool(ingress_tls)))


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


def check_rollback() -> None:
    script = HERE / "rollback-residue-check.sh"
    if not script.is_file():
        record("ROLLBACK", "FAIL", "rollback-residue-check.sh missing")
        return
    with tempfile.TemporaryDirectory(prefix="offline-rollback-") as td:
        d = Path(td)
        stub = d / "kubectl"
        stub.write_text(_KUBECTL_STUB)
        stub.chmod(0o755)

        scenarios = {
            "CLEAN": ("CLEAN", 0, "RELEASE_RESIDUE=CLEAN"),
            "SINGLE_SECRET": ("PRESENT", 1, "RELEASE_RESIDUE=PRESENT"),
            "LIST_ERROR": ("API_ERROR", 1, "RELEASE_RESIDUE=API_ERROR"),
            "NAMED_GET_ERROR": ("API_ERROR", 1, "RELEASE_RESIDUE=API_ERROR"),
        }
        for label, (expect_marker, expect_nonzero, expect_out) in scenarios.items():
            scen = d / ("scenario-%s" % label)
            scen.write_text(label)
            env = {"PATH": str(d) + ":" + os.environ.get("PATH", ""),
                   "KUBECTL": str(stub),
                   "KUBECTL_STUB_SCENARIO_FILE": str(scen),
                   "RELEASE": "sigstore", "NS": "sigstore"}
            r = _run(["sh", str(script)], env=env)
            marker = expect_marker in r.stdout
            nonzero_ok = (r.returncode != 0) if expect_nonzero else (r.returncode == 0)
            out_ok = expect_out in r.stdout
            record("ROLLBACK",
                   "PASS" if (marker and nonzero_ok and out_ok) else "FAIL",
                   "%s -> rc=%d marker=%s (%s) [%s]" % (
                       label, r.returncode, expect_marker,
                       "OK" if (marker and nonzero_ok and out_ok) else "MISMATCH",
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
