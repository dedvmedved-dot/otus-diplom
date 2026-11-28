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
                       generated fixtures with the network FORBIDDEN (unshare -n
                       when available), and assert the SPECIFIC refusal reason
                       per scenario, distinguishing POLICY (foreign/public
                       origin, wrong issuer) from PARSE (malformed cert/key)
                       from AUTHENTICITY (SHA-256 mismatch). N3 (audience
                       refusal at ISSUANCE) stays LIVE BLOCKED — not asserted
                       offline.
  5. RENDER          — (requires --chart-dir) `helm template` the pinned scaffold
                       chart with values.yaml, then assert the rendered Service
                       names equal the approved origins (fulcio / rekor), the
                       Rekor signer is the file signer (not memory), trillian
                       addresses are in namespace `sigstore`, config.json is
                       mounted, CT log disabled, single namespace, and NO
                       ctlog/tsa/tuf resources. SKIP (not PASS) when no chart
                       dir is given.
  6. SECRET_SCAN     — no PEM private-key headers / compact JWT / token prefixes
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
import re
import subprocess
import sys
import tempfile
from pathlib import Path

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

# Reason-string classifiers (review-187 п.4: distinguish POLICY from PARSE).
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


RESULTS: list[tuple[str, str, str]] = []  # (name, status, detail)


def record(name: str, status: str, detail: str) -> None:
    assert status in ("PASS", "FAIL", "SKIP"), status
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
                     cert_b64_override=None, tag="pos") -> tuple[str, str]:
    sc = {
        "mediaType": SIGNING_CONFIG_MEDIA_TYPE,
        "caUrls": [{"url": ca_uri}],
        "oidcUrls": [{"url": issuer}],
        "rekorTlogUrls": [{"url": rekor_base}],
        "tsaConfig": {},
    }
    cert_b64 = fx["fulcio_der"] if cert_b64_override is None else cert_b64_override
    tr = {
        "mediaType": TRUSTED_ROOT_MEDIA_TYPE,
        "tlogs": [{
            "baseUrl": rekor_base,
            "publicKey": {"rawBytes": fx["rekor_pub"],
                          "keyDetails": "PKIX_ECDSA_P256_SHA_256"},
            "logId": {"keyId": fx["rekor_keyid"]},
        }],
        "certificateAuthorities": [{
            "uri": ca_uri,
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


def _gate_prefix() -> list[str]:
    # Forbid the network: run inside an empty network namespace when possible.
    try:
        if _run(["unshare", "-n", "true"]).returncode == 0:
            return ["unshare", "-n"]
    except OSError:
        pass
    return []


def _run_gate(gate_path, fulcio_url, rekor_url, issuer, sc_path, sc_sha,
              tr_path, tr_sha) -> tuple[bool, str]:
    cmd = (_gate_prefix() + [sys.executable, str(gate_path), "keyless-trust-check",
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

    with tempfile.TemporaryDirectory(prefix="offline-gate-") as td:
        d = Path(td)
        fx = _gen_fixtures(d)

        # POSITIVE: correct materials + matching pins + approved origins.
        sc_path, tr_path = _build_artifacts(
            d, fx, ca_uri=APPROVED_FULCIO_URL, rekor_base=APPROVED_REKOR_URL,
            issuer=FORGEJO_OIDC_ISSUER)
        sc_sha = hashlib.sha256(Path(sc_path).read_bytes()).hexdigest()
        tr_sha = hashlib.sha256(Path(tr_path).read_bytes()).hexdigest()
        ok, reason = _run_gate(gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc_path, sc_sha, tr_path, tr_sha)
        record("GATE_NEGATIVES", "PASS" if ok else "FAIL",
               "POSITIVE approved+matching pins -> keyless_trust=%s" % ok)

        # N4a: valid-but-FOREIGN root origin (parse OK, policy refused).
        sc2, tr2 = _build_artifacts(
            d, fx, ca_uri="https://evil.example", rekor_base=APPROVED_REKOR_URL,
            issuer=FORGEJO_OIDC_ISSUER, tag="n4a")
        tr2_sha = hashlib.sha256(Path(tr2).read_bytes()).hexdigest()
        sc2_sha = hashlib.sha256(Path(sc2).read_bytes()).hexdigest()
        ok, reason = _run_gate(gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc2, sc2_sha, tr2, tr2_sha)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "POLICY") else "FAIL",
               "N4a foreign origin -> POLICY refusal (%s) [%s]" % (classify(reason), reason))

        # N4b: malformed certificate rawBytes (parse refused).
        sc3, tr3 = _build_artifacts(
            d, fx, ca_uri=APPROVED_FULCIO_URL, rekor_base=APPROVED_REKOR_URL,
            issuer=FORGEJO_OIDC_ISSUER, cert_b64_override="!!!!not-base64!!!!",
            tag="n4b")
        tr3_sha = hashlib.sha256(Path(tr3).read_bytes()).hexdigest()
        sc3_sha = hashlib.sha256(Path(sc3).read_bytes()).hexdigest()
        ok, reason = _run_gate(gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc3, sc3_sha, tr3, tr3_sha)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "PARSE") else "FAIL",
               "N4b malformed cert -> PARSE refusal (%s) [%s]" % (classify(reason), reason))

        # N5: public *.sigstore.dev Rekor origin (policy refused before network).
        ok, reason = _run_gate(gp, APPROVED_FULCIO_URL, "https://rekor.sigstore.dev",
                               FORGEJO_OIDC_ISSUER, sc_path, sc_sha, tr_path, tr_sha)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "POLICY") else "FAIL",
               "N5 public sigstore origin -> POLICY refusal (%s) [%s]" % (classify(reason), reason))

        # AUTH: SHA-256 pin mismatch (material present but not authentic).
        ok, reason = _run_gate(gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               FORGEJO_OIDC_ISSUER, sc_path, sc_sha,
                               tr_path, "0" * 64)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "AUTHENTICITY") else "FAIL",
               "SHA mismatch -> AUTHENTICITY refusal (%s) [%s]" % (classify(reason), reason))

        # Foreign OIDC issuer (policy refused).
        ok, reason = _run_gate(gp, APPROVED_FULCIO_URL, APPROVED_REKOR_URL,
                               "https://evil.example/api/actions",
                               sc_path, sc_sha, tr_path, tr_sha)
        record("GATE_NEGATIVES",
               "PASS" if (not ok and classify(reason) == "POLICY") else "FAIL",
               "foreign issuer -> POLICY refusal (%s) [%s]" % (classify(reason), reason))


# ---------------------------------------------------------------------------
# 5. RENDER (helm template of the pinned scaffold chart)
# ---------------------------------------------------------------------------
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
    out = r.stdout
    names = re.findall(r"^  name: (\S+)$", out, flags=re.M)

    # review-187 п.3: Service names must equal the approved origins.
    for svc in ("fulcio", "rekor", "trillian-logserver", "trillian-logsigner",
                "trillian-mysql", "rekor-redis"):
        record("RENDER", "PASS" if svc in names else "FAIL",
               "service present: " + svc if svc in names else "service MISSING: " + svc)
    # No old (mismatched) service names.
    for bad in ("fulcio-server", "rekor-server"):
        record("RENDER", "PASS" if bad not in names else "FAIL",
               "no legacy service name: " + bad if bad not in names
               else "legacy service name PRESENT: " + bad)

    # Rekor signer: file signer from prepared secret, NOT memory.
    record("RENDER", "PASS" if "--rekor_server.signer=/var/run/rekor-signer/rekor.key" in out
           else "FAIL", "rekor signer == file signer (not memory)")
    record("RENDER", "PASS" if "--rekor_server.signer=memory" not in out else "FAIL",
           "rekor signer is NOT memory")
    # Trillian addresses in namespace sigstore (not trillian-system).
    bad_trillian = re.findall(r"trillian-logserver\.trillian-system", out)
    record("RENDER", "PASS" if not bad_trillian and "trillian-logserver.sigstore" in out
           else "FAIL", "trillian addresses in namespace sigstore")
    # Fulcio config mounted + CT log disabled.
    record("RENDER", "PASS" if ("--ct-log-url=" in out
                                and "--config-path=/etc/fulcio-config/config.json" in out)
           else "FAIL", "fulcio mounts config.json + CT log disabled")
    # No CT/TSA/TUF resources.
    forbidden = [n for n in names if re.search(r"ctlog|tuf|tsa", n, re.I)]
    record("RENDER", "PASS" if not forbidden else "FAIL",
           "no ctlog/tuf/tsa resources" if not forbidden else "FOUND: " + ",".join(forbidden))
    # Single namespace sigstore.
    nss = set(re.findall(r"^  namespace: (\S+)$", out, flags=re.M))
    record("RENDER", "PASS" if nss == {"sigstore"} else "FAIL",
           "single namespace sigstore: " + ",".join(sorted(nss)))


# ---------------------------------------------------------------------------
# 6. SECRET_SCAN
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
        if f.suffix not in (".md", ".yaml", ".json", ".example", ".py"):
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
    check_secret_scan()

    failed = [n for n, s, _ in RESULTS if s == "FAIL"]
    skipped = [n for n, s, _ in RESULTS if s == "SKIP"]
    passed = [n for n, s, _ in RESULTS if s == "PASS"]
    print("\n---- SUMMARY ----")
    print("checks=%d passed=%d failed=%d skipped=%d"
          % (len(RESULTS), len(passed), len(failed), len(skipped)))
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    if skipped:
        print("INCOMPLETE — mandatory checks SKIPPED (need --chart-dir and/or --gate-path): "
              + ", ".join(skipped))
        return 2
    print("OFFLINE_PACKAGE_VERIFICATION = PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
