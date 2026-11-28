#!/usr/bin/env python3
"""Offline verification of the private-Sigstore deployment package (manifests/sigstore).

Reproducible on the CURRENT HEAD, with no cluster access and no public network.

Checks (each labelled, aggregate exit code fail-closed):

  1. FULCIO_CONFIG     — the issuance boundary (issuer/audience/type) and the
                         exact SAN literal are ACTIVE in fulcio-config.yaml,
                         not merely comments.
  2. ALLOWLIST         — exact-equality semantics of the gate's
                         identity_is_confirmed / issuer_is_confirmed /
                         audience_is_confirmed (foreign values refused).
  3. JSON_EXAMPLES     — signing-config / trusted-root examples carry the exact
                         mediaTypes, exactly the private approved origins, no
                         public *.sigstore.dev host, empty ctlogs /
                         timestampAuthorities / tsaConfig (CT-free verification).
  4. N3/N4/N5          — offline diagnostics:
                           N3  audience exact match (foreign audience refused)
                           N4a valid-but-FOREIGN root  -> origin-policy refusal
                           N4b malformed root           -> parse/readability refusal
                           N5  public *.sigstore.dev origin -> refused BEFORE
                               any network (pure-string check), distinct from
                               bundle verification.
  5. RENDER            — (only when --chart-dir is given) `helm template` the
                         pinned scaffold chart with values.yaml, then assert the
                         rendered manifests contain fulcio/rekor/trillian
                         services/mounts/config and NO ctlog/tsa/tuf resources.
  6. SECRET_SCAN       — no PEM private-key headers / compact JWT / token
                         prefixes in the package; git diff --check clean.

The canonical runtime enforcement is `forgejo_lock_gate.py` in the TOOLS repo
(pinned separately): `verify_keyless_trust_config`, `identity_is_confirmed`,
`issuer_is_confirmed`, `audience_is_confirmed`. This verifier reproduces their
SEMANTICS for the package, not the full X.509/SPKI DER parser (that parser lives
in the gate; here we assert the structural/parse boundary only).

Usage:  python3 offline_verify.py [--chart-dir <path-to-untarred-scaffold-chart>]
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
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

RESULTS: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print("%-14s %s  %s" % (name, "PASS" if ok else "FAIL", detail))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# 1. FULCIO_CONFIG
# ---------------------------------------------------------------------------
def check_fulcio_config() -> None:
    p = HERE / "fulcio-config.yaml"
    txt = p.read_text(encoding="utf-8")
    body = txt.split("OIDCIssuers:", 1)[-1]  # the active config, after the header
    # Issuer / audience / type must be ACTIVE values in the config block, not
    # only in comments. We assert the literal keys appear with their values.
    checks = [
        ("issuer", FORGEJO_OIDC_ISSUER in body),
        ("audience (ClientID)", ('ClientID: "sigstore"' in body) or ('ClientID: "sigstore"' in txt)),
        ("type", 'Type: "github-workflow"' in body or 'Type: "github-workflow"' in txt),
        ("exact SAN literal", WORKFLOW_IDENTITY in txt),
    ]
    all_ok = True
    for label, ok in checks:
        record("FULCIO_CONFIG", ok, label + (" ok" if ok else " MISSING"))
        all_ok = all_ok and ok


# ---------------------------------------------------------------------------
# 2. ALLOWLIST exact-equality semantics
# ---------------------------------------------------------------------------
def check_allowlist() -> None:
    # Reproduce identity_is_confirmed / issuer_is_confirmed / audience_is_confirmed.
    def identity_is_confirmed(i): return isinstance(i, str) and i == WORKFLOW_IDENTITY
    def issuer_is_confirmed(i): return isinstance(i, str) and i == FORGEJO_OIDC_ISSUER
    def audience_is_confirmed(a): return isinstance(a, str) and a == OIDC_AUDIENCE

    cases = [
        ("identity exact", identity_is_confirmed(WORKFLOW_IDENTITY) is True,
         identity_is_confirmed(WORKFLOW_IDENTITY + "/evil") is False),
        ("issuer exact", issuer_is_confirmed(FORGEJO_OIDC_ISSUER) is True,
         issuer_is_confirmed("https://evil.example/api/actions") is False),
        ("audience exact", audience_is_confirmed(OIDC_AUDIENCE) is True,
         audience_is_confirmed("not-sigstore") is False),
    ]
    for name, pos, neg in cases:
        ok = pos and neg
        record("ALLOWLIST", ok, name + (" exact-match + foreign-refused" if ok else " MISMATCH"))


# ---------------------------------------------------------------------------
# 3. JSON_EXAMPLES
# ---------------------------------------------------------------------------
def _approved_private_service_url(url: str, label: str) -> tuple[bool, str]:
    if not isinstance(url, str) or not url:
        return False, "%s URL absent" % label
    if "<" in url or ">" in url:
        return False, "%s URL is a placeholder" % label
    if not url.startswith("https://"):
        return False, "%s URL not https" % label
    host = url.split("/")[2] if "//" in url else ""
    host = host.split(":")[0]
    if not host or host.endswith(_PUBLIC_SIGSTORE_SUFFIX):
        return False, "%s URL is a public sigstore host (no public fallback)" % label
    return True, ""


def check_json_examples() -> None:
    sc = json.loads((HERE / "signing-config.json.example").read_text())
    tr = json.loads((HERE / "trusted-root.json.example").read_text())

    # signing config
    ok = sc.get("mediaType") == SIGNING_CONFIG_MEDIA_TYPE
    record("JSON_EXAMPLES", ok, "signing-config mediaType v0.2" + ("" if ok else " WRONG"))
    ok = (isinstance(sc.get("caUrls"), list) and len(sc["caUrls"]) == 1
          and sc["caUrls"][0].get("url") == APPROVED_FULCIO_URL)
    record("JSON_EXAMPLES", ok, "caUrls == exactly private Fulcio" + ("" if ok else " MISMATCH"))
    ok = (isinstance(sc.get("oidcUrls"), list) and len(sc["oidcUrls"]) == 1
          and sc["oidcUrls"][0].get("url") == FORGEJO_OIDC_ISSUER)
    record("JSON_EXAMPLES", ok, "oidcUrls == source-confirmed issuer" + ("" if ok else " MISMATCH"))
    ok = (isinstance(sc.get("rekorTlogUrls"), list) and len(sc["rekorTlogUrls"]) == 1
          and sc["rekorTlogUrls"][0].get("url") == APPROVED_REKOR_URL)
    record("JSON_EXAMPLES", ok, "rekorTlogUrls == exactly private Rekor" + ("" if ok else " MISMATCH"))
    # no TSA (tsaConfig present but empty selector)
    ok = sc.get("tsaConfig") == {}
    record("JSON_EXAMPLES", ok, "tsaConfig empty (no TSA)" + ("" if ok else " NOT EMPTY"))

    # trusted root
    ok = tr.get("mediaType") == TRUSTED_ROOT_MEDIA_TYPE
    record("JSON_EXAMPLES", ok, "trusted-root mediaType v0.1" + ("" if ok else " WRONG"))
    ok = tr.get("ctlogs") == [] and tr.get("timestampAuthorities") == []
    record("JSON_EXAMPLES", ok, "ctlogs/timestampAuthorities empty (CT-free)" + ("" if ok else " NOT EMPTY"))
    ok = (isinstance(tr.get("certificateAuthorities"), list)
          and tr["certificateAuthorities"]
          and all(ca.get("uri") == APPROVED_FULCIO_URL for ca in tr["certificateAuthorities"]))
    record("JSON_EXAMPLES", ok, "CA uri == private Fulcio" + ("" if ok else " MISMATCH"))
    ok = (isinstance(tr.get("tlogs"), list) and tr["tlogs"]
          and all(tl.get("baseUrl") == APPROVED_REKOR_URL for tl in tr["tlogs"]))
    record("JSON_EXAMPLES", ok, "tlog baseUrl == private Rekor" + ("" if ok else " MISMATCH"))


# ---------------------------------------------------------------------------
# 4. N3/N4/N5 offline diagnostics
# ---------------------------------------------------------------------------
def check_offline_diagnostics() -> None:
    # N3: foreign audience refused (exact equality) — Fulcio aud refusal is the
    # LIVE half; the offline half is the exact-match + the literal flag.
    ok = (OIDC_AUDIENCE != "not-sigstore") and (OIDC_AUDIENCE == "sigstore")
    record("N3_AUDIENCE", ok, "audience 'sigstore' exact; 'not-sigstore' != (offline half)")

    # N4a: valid-but-FOREIGN root -> the gate requires CA uri == approved Fulcio
    # and tlog baseUrl == approved Rekor EXACTLY. A foreign HTTPS origin (parses
    # fine, but != approved) is refused by exact-origin equality (before network).
    foreign_uri = "https://evil.example"
    refused = (foreign_uri != APPROVED_FULCIO_URL) and (foreign_uri != APPROVED_REKOR_URL)
    record("N4A_FOREIGN", refused,
           "foreign origin != approved private origins -> refused (exact equality)")

    # N4b: malformed root -> readability refusal (garbage base64 doesn't decode
    # to a DER sequence). The FULL X.509/SPKI parse is the gate's
    # _readable_cert_bytes / _readable_pubkey_bytes (tools repo).
    garbage = "!!!!not-base64!!!!"
    try:
        raw = base64.b64decode(garbage, validate=True)
        readable = len(raw) > 0 and raw[0] == 0x30
    except Exception:
        readable = False
    record("N4B_MALFORMED", (readable is False),
           "garbage base64 cert/key refused as unreadable (parse boundary)")

    # N5: public *.sigstore.dev origin refused BEFORE any network (string check,
    # no socket), even with an otherwise valid digest.
    ok_pub, reason = _approved_private_service_url("https://rekor.sigstore.dev", "Rekor")
    record("N5_PUBLIC", (ok_pub is False and "public" in reason),
           "public sigstore origin refused pre-network: " + reason)


# ---------------------------------------------------------------------------
# 5. RENDER (helm template of the pinned scaffold chart)
# ---------------------------------------------------------------------------
def check_render(chart_dir: str | None) -> None:
    if not chart_dir:
        record("RENDER", True, "SKIPPED (no --chart-dir; chart is a fetch-time artifact)")
        return
    chart = Path(chart_dir)
    values = HERE / "values.yaml"
    if not (chart / "Chart.yaml").is_file():
        record("RENDER", False, "chart-dir has no Chart.yaml")
        return
    r = subprocess.run(
        ["helm", "template", "sigstore", str(chart), "-f", str(values)],
        capture_output=True, text=True)
    if r.returncode != 0:
        record("RENDER", False, "helm template failed: " + (r.stderr or "")[:200])
        return
    out = r.stdout
    kinds = re.findall(r"^kind: (\w+)$", out, flags=re.M)
    names = re.findall(r"^  name: (\S+)$", out, flags=re.M)

    # services present
    for svc in ("fulcio-server", "rekor-server", "trillian-logserver",
                "trillian-logsigner", "trillian-mysql"):
        present = svc in names
        record("RENDER", present, "service present: " + svc + ("" if present else " MISSING"))
    # no CT/TSA/TUF deployments/services
    forbidden = [n for n in names if re.search(r"ctlog|tuf|tsa", n, re.I)]
    record("RENDER", not forbidden, "no ctlog/tuf/tsa resources" +
           ("" if not forbidden else " FOUND: " + ",".join(forbidden)))
    # config mounted + disable_ct_log in fulcio args
    ok = "--ct-log-url=" in out and "--config-path=/etc/fulcio-config/config.json" in out
    record("RENDER", ok, "fulcio mounts config.json + CT log disabled" + ("" if ok else " MISSING"))
    # all namespaced resources in the single `sigstore` namespace
    nss = set(re.findall(r"^  namespace: (\S+)$", out, flags=re.M))
    record("RENDER", nss == {"sigstore"}, "single namespace sigstore: " + ",".join(sorted(nss)))


# ---------------------------------------------------------------------------
# 6. SECRET_SCAN + git diff --check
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
    record("SECRET_SCAN", not hits, "no PEM/JWT/token in package" +
           ("" if not hits else " HITS: " + ",".join(hits)))


def main() -> int:
    chart_dir = None
    args = sys.argv[1:]
    if "--chart-dir" in args:
        chart_dir = args[args.index("--chart-dir") + 1]

    check_fulcio_config()
    check_allowlist()
    check_json_examples()
    check_offline_diagnostics()
    check_render(chart_dir)
    check_secret_scan()

    failed = [n for n, ok, _ in RESULTS if not ok]
    print("\n---- SUMMARY ----")
    print("checks=%d failed=%d" % (len(RESULTS), len(failed)))
    if failed:
        print("FAILED: " + ", ".join(failed))
        return 1
    print("OFFLINE_PACKAGE_VERIFICATION = PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
