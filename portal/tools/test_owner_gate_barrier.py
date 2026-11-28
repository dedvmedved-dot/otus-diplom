#!/usr/bin/env python3
"""Autonomous tests for the review #95 rework (owner-gate race + workflow blob + OIDC).

Offline, synthetic inputs only (no CI, no registry, no real secrets). Proves the
fail-closed branches the review names explicitly:

  * WRONG BLOB         — the executed workflow is OBSERVED as the git blob at the
                         fixed repo/path in the exact dispatch-commit tree and must
                         be a ``blob``; an absent path, a non-blob object, an invalid
                         commit, or a blob != the policy/workflow pin is rejected.
  * DELAYED PUT        — a gate whose PUT arrived after its validity window closed
                         (expired) is rejected; the single-run binding must still be
                         live at read time.
  * FOREIGN RUN        — a gate bound to a different run id is refused (replay).
  * WRONG ISSUER / IDENTITY — the keyless (OIDC) statement is accepted only with the
                         source-confirmed issuer (https://git.aiopslab.online/api/actions)
                         and the owner-confirmed identity, and only when OIDC trust
                         is explicitly confirmed; without confirmation it is BLOCKED.
  * BARRIER / OIDC structure — the workflow template carries an exclusive admission
                         barrier job and release-only enable-openid-connect.

It imports the SAME ``forgejo_lock_gate`` module the workflow drives, so there is
exactly one validation implementation (no parallel re-implementation).
"""
from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import forgejo_lock_gate as gate
import cosign_fixtures as fixtures

PINNED = "4c09d6b4a85e2d021516244988f48b92eade7acf"
TOOLS = "a" * 40
WORKFLOW = "c" * 40
OWNER = "owner-otus@example"
REGISTRY = "registry.example"
IMAGE = REGISTRY + "/aiopslab/otus-diplom-portal"
RUN_ID = "1234567890"
NOW = 2000000000  # 2033-05-18T03:33:20Z
# review #99 item 2: a CONFIRMED (owner-substituted) certificate identity. The
# POSITIVE flow uses this — the placeholder (gate.WORKFLOW_IDENTITY) is a
# REJECTION even at oidc_trust_confirmed=true.
CONFIRMED_IDENTITY = "repo:aiopslab/otus-diplom:ref:refs/heads/main"

MANIFEST = b'{"schemaVersion":2,"mediaType":"application/vnd.oci.image.manifest.v1+json"}'
DIGEST = "sha256:" + hashlib.sha256(MANIFEST).hexdigest()

# Independent policy bindings (what the workflow CLI passes via flags), plus the
# review #95 OIDC-trust confirmation and the review #99 CONFIRMED identity (both
# true only for the POSITIVE flow).
BINDINGS = {
    "owner": OWNER,
    "trusted_registry": REGISTRY,
    "identity": CONFIRMED_IDENTITY,
    "source_sha": PINNED,
    "tools_sha": TOOLS,
    "workflow_sha": WORKFLOW,
    "source_tree_sha256": gate.PINNED_SOURCE_TREE_SHA256,
    "oidc_trust_confirmed": True,
}


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def make_gate(**kw):
    g = {
        "owner": OWNER,
        "source_sha": PINNED,
        "tools_sha": TOOLS,
        "workflow_sha": WORKFLOW,
        "repository": "aiopslab/otus-diplom",
        "package": IMAGE,
        "ref": "refs/heads/main",
        "mode": "LIVE",
        "issued_at_utc": iso(NOW - 60),
        "expiry_hours": 1,
        "attempt": 1,
        "run_id": RUN_ID,
    }
    g.update(kw)
    return g


def make_statement(**kw):
    pred = gate.build_predicate(PINNED, WORKFLOW, TOOLS, RUN_ID)
    pred["builder"]["id"] = kw.get("builder", CONFIRMED_IDENTITY)
    if kw.get("build_type") is not None:
        pred["buildType"] = kw["build_type"]
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": IMAGE, "digest": {"sha256": DIGEST[len("sha256:"):]}}],
        "predicateType": kw.get("predicate_type", gate.SLSA),
        "predicate": pred,
    }


def make_spdx_statement(**kw):
    """A valid SPDX (spdxjson) attestation statement (review #103 item 2): a
    realistic Syft/cosign SPDX-2.3 document — document identity (SPDX-2.x +
    SPDXRef-DOCUMENT), non-empty name / documentNamespace and a NON-EMPTY
    packages list. The predicateType string alone proves nothing, so the gate
    (check_verified_spdx_statement) and the CUE policy require this shape."""
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": kw.get("image", IMAGE),
                     "digest": {"sha256": kw.get("digest", DIGEST)[len("sha256:"):]}}],
        "predicateType": kw.get("predicate_type", gate.SPDX),
        "predicate": {
            "spdxVersion": "SPDX-2.3",
            "dataLicense": "CC0-1.0",
            "SPDXID": "SPDXRef-DOCUMENT",
            "name": "otus-diplom-portal",
            "documentNamespace": "https://anchore.com/syft/otus-diplom-portal-0.1.0",
            "creationInfo": {
                "licenseListVersion": "3.24",
                "creators": ["Organization: Anchore, Inc", "Tool: syft-1.55.0"],
                "created": "2026-01-01T00:00:00Z",
            },
            "packages": [
                {"SPDXID": "SPDXRef-Package-portal", "name": "portal",
                 "versionInfo": "0.1.0", "downloadLocation": "NOASSERTION",
                 "licenseConcluded": "NOASSERTION", "licenseDeclared": "NOASSERTION",
                 "copyrightText": "NOASSERTION"},
            ],
            "documentDescribes": ["SPDXRef-Package-portal"],
        },
    }


def full_source_tree():
    """The COMPLETE pinned source tree (review #58 item 2)."""
    repo_root = Path(__file__).resolve().parents[2]
    return subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", PINNED],
        capture_output=True, text=True, check=True, cwd=str(repo_root)).stdout.splitlines()


def baseline():
    """A fully-valid evidence bundle (correct digests/identity/inventory)."""
    return {
        "owner_gate": make_gate(),
        "source_sha": PINNED,
        "tools_sha": TOOLS,
        "workflow_sha": WORKFLOW,
        "source_inventory": full_source_tree(),
        "tools_inventory": list(gate.REQUIRED_TOOLS_FILES),
        "registry_host": REGISTRY,
        "image_ref": IMAGE,
        "digest": DIGEST,
        "manifest_bytes": MANIFEST,
        "docker_content_digest": DIGEST,
        "verified_attestation": json.dumps(make_statement()) + "\n",
        "spdx_attestation": json.dumps(make_spdx_statement()) + "\n",
        "certificate_identity": CONFIRMED_IDENTITY,
        "certificate_issuer": gate.FORGEJO_OIDC_ISSUER,
        "actor": OWNER,
        "run_id": RUN_ID,
        "run_attempt": "1",
        "observed_repository": "aiopslab/otus-diplom",
        "observed_ref": "refs/heads/main",
        "observed_workflow_sha": WORKFLOW,
    }


class TestWorkflowBlob(unittest.TestCase):
    """A1: the executed workflow is observed as a git blob at a fixed path in the
    exact dispatch-commit tree; anything else is rejected before side effects."""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        d = self._dir.name
        subprocess.run(["git", "init", "-q", d], check=True)
        subprocess.run(["git", "-C", d, "config", "user.email", "t@example"], check=True)
        subprocess.run(["git", "-C", d, "config", "user.name", "t"], check=True)
        wf = Path(d) / ".forgejo" / "workflows" / "p8c-portal-forgejo-release.yml"
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text("name: p8c-portal-forgejo-release\non: workflow_dispatch\n")
        subprocess.run(["git", "-C", d, "add", "."], check=True)
        subprocess.run(["git", "-C", d, "commit", "-q", "-m", "init"], check=True)
        self.commit = subprocess.run(
            ["git", "-C", d, "rev-parse", "HEAD"],
            capture_output=True, text=True).stdout.strip()

    def tearDown(self):
        self._dir.cleanup()

    def test_valid_blob(self):
        blob, reason = gate.observe_workflow_blob(
            self._dir.name, self.commit, ".forgejo/workflows/p8c-portal-forgejo-release.yml")
        self.assertTrue(gate.valid_sha(blob), reason)
        expected = subprocess.run(
            ["git", "-C", self._dir.name, "rev-parse",
             self.commit + ":.forgejo/workflows/p8c-portal-forgejo-release.yml"],
            capture_output=True, text=True).stdout.strip()
        self.assertEqual(blob, expected)

    def test_absent_path_rejected(self):
        blob, reason = gate.observe_workflow_blob(
            self._dir.name, self.commit, ".forgejo/workflows/does-not-exist.yml")
        self.assertIsNone(blob)
        self.assertIn("absent", reason)

    def test_non_blob_object_rejected(self):
        # ".forgejo" is a TREE object, not a blob — must be rejected.
        blob, reason = gate.observe_workflow_blob(self._dir.name, self.commit, ".forgejo")
        self.assertIsNone(blob)
        self.assertIn("not a blob", reason)

    def test_invalid_commit_rejected(self):
        blob, reason = gate.observe_workflow_blob(
            self._dir.name, "not-a-40-hex-sha", ".forgejo/workflows/p8c-portal-forgejo-release.yml")
        self.assertIsNone(blob)
        self.assertIn("invalid", reason)


class TestOwnerGateRace(unittest.TestCase):
    """The OWNER_GATE race: a wrong blob, a delayed PUT, or a foreign run is refused."""

    def _verify(self, gate_doc, **kw):
        params = dict(expected_owner=OWNER, expected_source_sha=PINNED,
                      expected_tools_sha=TOOLS, expected_workflow_sha=WORKFLOW,
                      expected_repository="aiopslab/otus-diplom", expected_package=IMAGE,
                      expected_ref="refs/heads/main", actor=OWNER, run_id=RUN_ID,
                      run_attempt="1", now=NOW,
                      observed_repository="aiopslab/otus-diplom",
                      observed_ref="refs/heads/main",
                      observed_workflow_sha=WORKFLOW)
        params.update(kw)
        return gate.verify_owner_gate(gate_doc, **params)

    def test_valid(self):
        ok, reason = self._verify(make_gate())
        self.assertTrue(ok, reason)

    def test_wrong_blob_rejected(self):
        # The observed workflow blob (computed from the dispatch tree) differs
        # from both the policy pin and the owner-documented workflow_sha.
        ok, reason = self._verify(make_gate(), observed_workflow_sha="b" * 40)
        self.assertFalse(ok)
        self.assertIn("workflow SHA", reason)

    def test_foreign_run_rejected(self):
        # A gate bound to a DIFFERENT run id (a foreign / competing run) is refused.
        ok, reason = self._verify(make_gate(run_id="some-other-run"))
        self.assertFalse(ok)
        self.assertIn("run_id", reason)

    def test_delayed_put_expired_rejected(self):
        # The owner's PUT arrived after the gate's validity window closed (the
        # race where the PUT is delayed past the expiry), so the gate is expired.
        ok, reason = self._verify(make_gate(issued_at_utc=iso(NOW - 7200), expiry_hours=1))
        self.assertFalse(ok)
        self.assertIn("expired", reason)

    def test_delayed_put_future_rejected(self):
        # A gate whose issued_at is still in the future cannot have been a valid
        # delayed PUT — it must be already elapsed at read time.
        ok, reason = self._verify(make_gate(issued_at_utc=iso(NOW + 600)))
        self.assertFalse(ok)
        self.assertIn("future", reason)


class TestOIDCTrust(unittest.TestCase):
    """B: release-only keyless OIDC with source-confirmed issuer and explicit trust."""

    def test_issuer_is_source_confirmed(self):
        self.assertEqual(gate.FORGEJO_OIDC_ISSUER, "https://git.aiopslab.online/api/actions")

    def test_identity_is_pinned_literal_san(self):
        # Owner decision (#162 comment 12512): the SAN is pinned LITERALLY to
        # repo:aiopslab/otus-diplom:ref:refs/heads/main (no placeholder, no regex,
        # no diagnostic sub).
        self.assertEqual(gate.WORKFLOW_IDENTITY, "repo:aiopslab/otus-diplom:ref:refs/heads/main")

    def test_audience_is_sigstore(self):
        # Owner decision (#162 comment 12512): the OIDC token audience is the
        # LITERAL sigstore.
        self.assertEqual(gate.OIDC_AUDIENCE, "sigstore")

    def test_trust_not_confirmed_blocks(self):
        ev = baseline()
        allowed, reason = gate.decide_lock_update(
            ev, dict(BINDINGS, oidc_trust_confirmed=False), now=NOW)
        self.assertFalse(allowed)
        self.assertIn("OIDC trust not confirmed", reason)

    def test_wrong_issuer_rejected(self):
        ev = baseline()
        ev["certificate_issuer"] = "https://evil.example"
        allowed, reason = gate.decide_lock_update(ev, BINDINGS, now=NOW)
        self.assertFalse(allowed)
        self.assertIn("issuer", reason)

    def test_wrong_identity_rejected(self):
        ev = baseline()
        ev["certificate_identity"] = "repo:evil/other:ref:refs/heads/main"
        allowed, reason = gate.decide_lock_update(ev, BINDINGS, now=NOW)
        self.assertFalse(allowed)
        self.assertIn("identity", reason)

    def test_positive_allowed_with_confirmed_trust(self):
        ev = baseline()
        allowed, reason = gate.decide_lock_update(ev, BINDINGS, now=NOW)
        self.assertTrue(allowed, reason)

    def test_foreign_binding_identity_rejected_even_with_confirmed_trust(self):
        # Owner decision (#162): oidc_trust_confirmed=true with a FOREIGN
        # (non-literal) SAN must NOT reach push/sign. The expected binding is
        # changed to a foreign identity — rejected by EXACT equality (no regex).
        ev = baseline()
        foreign = "repo:aiopslab/otus-diplom:ref:refs/heads/engineer/139-oidc-enable-openid"
        allowed, reason = gate.decide_lock_update(
            ev, dict(BINDINGS, identity=foreign), now=NOW)
        self.assertFalse(allowed)
        self.assertIn("identity not confirmed", reason)

    def test_evidence_foreign_identity_rejected(self):
        # The binding is the literal SAN but the evidence carries a FOREIGN
        # (near-miss, diagnostic-sub) identity — the diagnostic sub must NOT be
        # accepted into the release policy (owner decision #162).
        ev = baseline()
        ev["certificate_identity"] = "repo:aiopslab/otus-diplom:ref:refs/heads/engineer/139-oidc-enable-openid"
        allowed, reason = gate.decide_lock_update(ev, BINDINGS, now=NOW)
        self.assertFalse(allowed)
        self.assertIn("identity not confirmed", reason)

    def test_wrong_audience_rejected(self):
        # review #168 item 1: the audience is a pure POLICY value. A foreign
        # audience passed via the overridable binding is refused fail-closed by
        # the literal check — no public-sigstore fallback.
        ev = baseline()
        allowed, reason = gate.decide_lock_update(
            ev, dict(BINDINGS, audience="https://git.aiopslab.online/api/actions"), now=NOW)
        self.assertFalse(allowed)
        self.assertIn("audience not confirmed", reason)

    def test_foreign_binding_audience_rejected_even_with_matching_evidence(self):
        # review #168 item 1: the audience used to be compared only BETWEEN the
        # overridable binding and the evidence, so a matching WRONG pair passed.
        # It is now matched against the literal `sigstore` independently, so a
        # wrong-but-consistent override (binding AND a stale evidence value both
        # foreign) is still refused.
        ev = baseline()
        ev["certificate_audience"] = "foreign-audience"  # stale key now ignored
        allowed, reason = gate.decide_lock_update(
            ev, dict(BINDINGS, audience="foreign-audience"), now=NOW)
        self.assertFalse(allowed)
        self.assertIn("audience not confirmed", reason)

    def test_foreign_binding_issuer_rejected_even_with_matching_evidence(self):
        # review #168 item 1: same class for the issuer — a matching WRONG pair
        # (overridable binding + evidence both foreign) is refused by the literal
        # issuer check, not merely by their mutual (non-)mismatch.
        ev = baseline()
        ev["certificate_issuer"] = "https://evil.example"
        allowed, reason = gate.decide_lock_update(
            ev, dict(BINDINGS, issuer="https://evil.example"), now=NOW)
        self.assertFalse(allowed)
        self.assertIn("issuer not confirmed", reason)


class TestKeylessTrustConfig(unittest.TestCase):
    """review #168 item 3 + review #170: oidc_trust_confirmed=true must not merely
    flip a flag — the PRIVATE Fulcio/Rekor/TUF trust chain must be PRESENT,
    AUTHENTIC (pinned SHA), APPROVED (coherent private origins) and APPLICABLE
    before sign/attest/verify, or the release fails closed (no public-sigstore
    fallback). review #170: the positive fixture must be a REAL Sigstore
    trusted root (not arbitrary bytes), the agreed signing config is parsed and
    its service URLs must be EXACTLY the approved private origins, and a foreign
    origin or an unfit root is refused even when its digest matches the pin."""

    FULCIO = fixtures.APPROVED_FULCIO_URL
    REKOR = fixtures.APPROVED_REKOR_URL
    OIDC = fixtures.APPROVED_OIDC_ISSUER

    def _write(self, obj):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "sigstore.json"
        p.write_text(json.dumps(obj))
        return str(p), hashlib.sha256(p.read_bytes()).hexdigest()

    def _check(self, fulcio=FULCIO, rekor=REKOR, oidc=OIDC,
               sc=None, tr=None, sc_sha=None, tr_sha=None):
        if sc is None:
            sc_path, default_sc_sha = self._write(fixtures.make_signing_config())
            sc = sc_path
            if sc_sha is None:
                sc_sha = default_sc_sha
        elif sc_sha is None:
            sc_sha = hashlib.sha256(Path(sc).read_bytes()).hexdigest()
        if tr is None:
            tr_path, default_tr_sha = self._write(fixtures.make_trusted_root())
            tr = tr_path
            if tr_sha is None:
                tr_sha = default_tr_sha
        elif tr_sha is None:
            tr_sha = hashlib.sha256(Path(tr).read_bytes()).hexdigest()
        return gate.verify_keyless_trust_config(fulcio, rekor, oidc,
                                                sc, sc_sha, tr, tr_sha)

    def test_valid_private_trust_config(self):
        # POSITIVE with real local fixtures: a structurally-valid Sigstore
        # trusted root + a coherent signing_config.v0.2 bound to the approved
        # private origins, each with its correct sha256.
        sc, sc_sha = self._write(fixtures.make_signing_config())
        tr, tr_sha = self._write(fixtures.make_trusted_root())
        ok, reason = gate.verify_keyless_trust_config(
            self.FULCIO, self.REKOR, self.OIDC, sc, sc_sha, tr, tr_sha)
        self.assertTrue(ok, reason)

    def test_placeholder_fulcio_url_rejected(self):
        ok, reason = self._check(fulcio="<PRIVATE_FULCIO_URL_OWNER_SUPPLIED>")
        self.assertFalse(ok)
        self.assertIn("placeholder", reason)

    def test_non_https_fulcio_url_rejected(self):
        ok, reason = self._check(fulcio="http://fulcio.private.example")
        self.assertFalse(ok)
        self.assertIn("not https", reason)

    def test_public_sigstore_fulcio_url_rejected(self):
        # review #170: a public sigstore host is NEVER an approved private origin.
        ok, reason = self._check(fulcio="https://fulcio.sigstore.dev")
        self.assertFalse(ok)
        self.assertIn("public sigstore", reason)

    def test_foreign_origin_signing_config_rejected_even_with_correct_digest(self):
        # review #170 item 1: a signing config whose caUrls points at a FOREIGN
        # origin is refused even when its SHA-256 matches the pin (coherence
        # checked independently of authenticity).
        sc, sc_sha = self._write(fixtures.make_signing_config(fulcio_url="https://evil.example"))
        ok, reason = self._check(sc=sc, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("not the approved private origin", reason)

    def test_foreign_oidc_issuer_rejected(self):
        # A signing config with a foreign OIDC issuer is refused fail-closed.
        sc, sc_sha = self._write(fixtures.make_signing_config(oidc_issuer="https://evil.example"))
        ok, reason = self._check(sc=sc, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("OIDC issuer is not the approved origin", reason)

    def test_unfit_root_rejected_even_with_correct_digest(self):
        # review #170 item 1: a trusted root that PARSES as trustedroot v0.1 but
        # has NO usable certificate chain is refused even when its SHA-256
        # matches the pin.
        tr = fixtures.make_trusted_root()
        tr["certificateAuthorities"][0]["certChain"] = {"certificates": []}
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("unfit", reason)

    def test_root_not_a_sigstore_root_rejected(self):
        # Arbitrary JSON (not a Sigstore trusted root) is refused — the positive
        # fixture must be a REAL Sigstore root.
        p, sha = self._write({"hello": "world"})
        ok, reason = self._check(tr=p, tr_sha=sha)
        self.assertFalse(ok)
        self.assertIn("mediaType", reason)

    def test_missing_trust_root_sha_rejected(self):
        ok, reason = self._check(tr_sha="")
        self.assertFalse(ok)
        self.assertIn("SHA-256", reason)

    def test_missing_trust_root_file_rejected(self):
        sc, sc_sha = self._write(fixtures.make_signing_config())
        ok, reason = gate.verify_keyless_trust_config(
            self.FULCIO, self.REKOR, self.OIDC, sc, sc_sha,
            "/nonexistent/trusted-root.json", "a" * 64)
        self.assertFalse(ok)
        self.assertIn("absent", reason)

    def test_trust_root_sha_mismatch_rejected(self):
        ok, reason = self._check(tr_sha="b" * 64)
        self.assertFalse(ok)
        self.assertIn("mismatch", reason)

    def test_signing_config_sha_mismatch_rejected(self):
        ok, reason = self._check(sc_sha="b" * 64)
        self.assertFalse(ok)
        self.assertIn("signing config SHA-256 mismatch", reason)

    # --- review #172 item 1: forbid unapproved additional services (TSA) ------

    def test_signing_config_tsa_urls_rejected(self):
        # An unapproved ADDITIONAL service — a foreign Timestamp Authority URL
        # INSIDE the signing-config JSON (NO CLI override) — is refused
        # fail-closed even when its digest matches the pin.
        sc = fixtures.make_signing_config()
        sc["tsaUrls"] = [{"url": "https://tsa.evil.example", "majorApiVersion": 1,
                          "validFor": {"start": "2026-01-01T00:00:00Z"}}]
        sc_path, sc_sha = self._write(sc)
        ok, reason = self._check(sc=sc_path, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("TSA", reason)

    def test_signing_config_tsa_selector_rejected(self):
        # A non-empty tsaConfig selector also selects a TSA (unapproved).
        sc = fixtures.make_signing_config()
        sc["tsaConfig"] = {"selector": "ANY"}
        sc_path, sc_sha = self._write(sc)
        ok, reason = self._check(sc=sc_path, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("TSA", reason)

    # --- review #172 item 1: readable cert/key material (not non-empty) -------

    def test_unreadable_certificate_rejected_even_with_correct_digest(self):
        # A STRUCTURALLY-CORRECT trusted root whose CA certificate rawBytes is
        # not a readable X.509 certificate (garbage base64) is refused BEFORE
        # any push/sign, even when its SHA-256 matches the pin.
        tr = fixtures.make_trusted_root()
        tr["certificateAuthorities"][0]["certChain"]["certificates"][0]["rawBytes"] = (
            "bm90LWEtcGVtLWdhcmJhZ2U=")
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable certificate", reason)

    def test_unreadable_tlog_key_rejected_even_with_correct_digest(self):
        # A structurally-correct root whose tlog public key rawBytes is not a
        # readable public key (garbage base64) is refused even at the correct SHA.
        tr = fixtures.make_trusted_root()
        tr["tlogs"][0]["publicKey"]["rawBytes"] = "bm90LWEtcGVtLWdhcmJhZ2U="
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable", reason)

    def test_trusted_root_additional_service_rejected(self):
        # A trusted root carrying an unapproved additional service (non-empty
        # timestampAuthorities = TSA) is refused fail-closed.
        tr = fixtures.make_trusted_root()
        tr["timestampAuthorities"] = [{"uri": "https://tsa.evil.example"}]
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("additional service", reason)

    # --- review #174: partial DER, mixed chains, wrong types ------------------

    def test_partially_readable_certificate_rejected(self):
        # A certificate-shaped DER the OLD tag-only check ACCEPTED (a tbs
        # skeleton with serial + five SEQUENCEs) but which is NOT a full
        # certificate — the outer signatureAlgorithm / signatureValue are
        # MISSING. The full (Go-x509-compatible) parser must refuse it even at
        # the correct digest.
        tr = fixtures.make_trusted_root()
        tr["certificateAuthorities"][0]["certChain"]["certificates"][0]["rawBytes"] = (
            fixtures._PARTIAL_CERT_B64)
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable certificate", reason)

    def test_partially_readable_public_key_rejected(self):
        # An SPKI the OLD tag-only check ACCEPTED (AlgorithmIdentifier OID + a
        # non-empty BIT STRING) but which does NOT fully decode — the EC
        # id-ecPublicKey algorithm is missing its named-curve parameters. The
        # full parser must refuse it (algorithm not fully decoded).
        tr = fixtures.make_trusted_root()
        tr["tlogs"][0]["publicKey"]["rawBytes"] = fixtures._PARTIAL_KEY_NO_CURVE_B64
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable", reason)

    def test_off_curve_public_key_rejected(self):
        # An SPKI with a full EC P-256 algorithm + curve but an OFF-CURVE point —
        # the key CONTENT does not decode (Go elliptic.Unmarshal rejects it). The
        # OLD check (BIT STRING non-empty) accepted it; the full parser refuses.
        tr = fixtures.make_trusted_root()
        tr["tlogs"][0]["publicKey"]["rawBytes"] = fixtures._PARTIAL_KEY_OFF_CURVE_B64
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable", reason)

    def test_mixed_chain_readable_then_unreadable_rejected(self):
        # review #174 item 2: EVERY CA chain must be usable — a READABLE first CA
        # does not mask an unreadable SECOND CA of the same origin.
        tr = fixtures.make_trusted_root()
        second = dict(tr["certificateAuthorities"][0])
        second["certChain"] = {"certificates": [{"rawBytes": "bm90LWEtcGVtLWdhcmJhZ2U="}]}
        tr["certificateAuthorities"].append(second)
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable certificate", reason)

    def test_mixed_chain_unreadable_then_readable_rejected(self):
        # The reverse order: an unreadable FIRST CA must fail the whole root even
        # when the SECOND CA is readable.
        tr = fixtures.make_trusted_root()
        good = dict(tr["certificateAuthorities"][0])
        bad = dict(good)
        bad["certChain"] = {"certificates": [{"rawBytes": "bm90LWEtcGVtLWdhcmJhZ2U="}]}
        tr["certificateAuthorities"] = [bad, good]
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable certificate", reason)

    def test_signing_config_tsa_urls_wrong_type_rejected(self):
        # review #174 item 3: a PRESENT tsaUrls of the WRONG TYPE (a bare URL
        # string, not a list) must be refused before the TSA policy applies.
        sc = fixtures.make_signing_config()
        sc["tsaUrls"] = "https://tsa.evil.example"
        sc_path, sc_sha = self._write(sc)
        ok, reason = self._check(sc=sc_path, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    def test_signing_config_tsa_config_wrong_type_rejected(self):
        # A PRESENT tsaConfig of the WRONG TYPE (a string, not an object) must be
        # refused — the old isinstance(dict) check silently accepted it.
        sc = fixtures.make_signing_config()
        sc["tsaConfig"] = "https://tsa.evil.example"
        sc_path, sc_sha = self._write(sc)
        ok, reason = self._check(sc=sc_path, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    def test_trusted_root_ctlogs_wrong_type_rejected(self):
        # A PRESENT ctlogs of the WRONG TYPE (an object, not a list) must be
        # refused before the CT-log policy applies.
        tr = fixtures.make_trusted_root()
        tr["ctlogs"] = {"uri": "https://ct.evil.example"}
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    def test_trusted_root_timestamp_authorities_wrong_type_rejected(self):
        # A PRESENT timestampAuthorities of the WRONG TYPE (a bare string, not a
        # list) must be refused.
        tr = fixtures.make_trusted_root()
        tr["timestampAuthorities"] = "https://tsa.evil.example"
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    # --- review #176 blocker 2: explicit JSON null is a WRONG TYPE ----------

    def test_signing_config_tsa_urls_null_rejected(self):
        # An explicit JSON null is a PRESENT field of the WRONG TYPE (not a
        # list), distinct from an ABSENT field. The OLD ``is not None`` guard
        # treated null as absence and skipped the type check.
        sc = fixtures.make_signing_config()
        sc["tsaUrls"] = None
        sc_path, sc_sha = self._write(sc)
        ok, reason = self._check(sc=sc_path, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    def test_signing_config_tsa_config_null_rejected(self):
        # A PRESENT tsaConfig == null is not an object, so it must be refused as
        # wrong-type (the OLD ``is not None`` guard skipped it).
        sc = fixtures.make_signing_config()
        sc["tsaConfig"] = None
        sc_path, sc_sha = self._write(sc)
        ok, reason = self._check(sc=sc_path, sc_sha=sc_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    def test_trusted_root_ctlogs_null_rejected(self):
        # A PRESENT ctlogs == null is not a list, so it must be refused as
        # wrong-type (the OLD ``is not None`` guard skipped it).
        tr = fixtures.make_trusted_root()
        tr["ctlogs"] = None
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    def test_trusted_root_timestamp_authorities_null_rejected(self):
        # A PRESENT timestampAuthorities == null is not a list, so it must be
        # refused as wrong-type (the OLD ``is not None`` guard skipped it).
        tr = fixtures.make_trusted_root()
        tr["timestampAuthorities"] = None
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("wrong type", reason)

    def test_optional_service_absent_and_empty_accepted(self):
        # review #176 blocker 2: ABSENCE and a valid EMPTY value are BOTH the
        # canonical "no additional service" shape and must be accepted, distinct
        # from a wrong-typed (or null) value. tsaUrls absent + tsaConfig {} +
        # ctlogs [] + timestampAuthorities [] (the fixture defaults) pass, and an
        # explicit empty tsaUrls list also passes.
        sc, sc_sha = self._write(fixtures.make_signing_config())
        tr, tr_sha = self._write(fixtures.make_trusted_root())
        ok, reason = self._check(sc=sc, tr=tr, sc_sha=sc_sha, tr_sha=tr_sha)
        self.assertTrue(ok, reason)
        sc2 = fixtures.make_signing_config()
        sc2["tsaUrls"] = []
        sc2_path, sc2_sha = self._write(sc2)
        ok2, reason2 = self._check(sc=sc2_path, sc_sha=sc2_sha)
        self.assertTrue(ok2, reason2)

    # --- review #176 blocker 1: decoder agrees with the Go loader ------------

    def test_mismatched_signature_algorithm_certificate_rejected(self):
        # A cert whose OUTER signatureAlgorithm differs from the INNER one — Go
        # requires them byte-identical. The OLD parser decoded each separately
        # and never compared them; the full gate must refuse it as unreadable.
        tr = fixtures.make_trusted_root()
        tr["certificateAuthorities"][0]["certChain"]["certificates"][0]["rawBytes"] = (
            fixtures._MISMATCH_AI_CERT_B64)
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable certificate", reason)

    def test_malformed_validity_certificate_rejected(self):
        # A cert whose notBefore UTCTime is an invalid calendar value (month 13).
        # The OLD parser only checked the tag + non-emptiness; the fixed parser
        # DECODES the time and refuses it as unreadable.
        tr = fixtures.make_trusted_root()
        tr["certificateAuthorities"][0]["certChain"]["certificates"][0]["rawBytes"] = (
            fixtures._BAD_VALIDITY_CERT_B64)
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable certificate", reason)

    def test_rsa_tlog_key_missing_null_rejected(self):
        # An RSA tlog public key whose AlgorithmIdentifier omits the NULL
        # parameters — Go refuses it ("RSA key missing NULL parameters"). The OLD
        # code accepted an absent NULL; the gate must refuse it as unreadable.
        tr = fixtures.make_trusted_root()
        tr["tlogs"][0]["publicKey"]["rawBytes"] = fixtures._RSA_NO_NULL_B64
        tr_path, tr_sha = self._write(tr)
        ok, reason = self._check(tr=tr_path, tr_sha=tr_sha)
        self.assertFalse(ok)
        self.assertIn("readable", reason)


class TestX509SpkiReadability(unittest.TestCase):
    """review #176 blocker 1: the offline DER decoder (forgejo_lock_gate) must
    agree with the Go x509 loader on ACCEPT/REFUSE for the supported profile.
    Direct decoder-level tests with the fixtures the REAL cosign v3.1.3 loader
    also rejects/accepts (see test_cosign_cli_flags.py)."""

    def test_positive_p256_material_readable(self):
        # The supported profile (EC P-256) stays readable: the valid CA cert and
        # tlog key must both be accepted.
        self.assertTrue(gate._is_readable_x509_certificate(
            base64.b64decode(fixtures._CA_CERT_B64)))
        self.assertTrue(gate._is_readable_public_key(
            base64.b64decode(fixtures._TLOG_PUBKEY_B64)))

    def test_mismatched_algorithm_identifiers_rejected(self):
        self.assertFalse(gate._is_readable_x509_certificate(
            base64.b64decode(fixtures._MISMATCH_AI_CERT_B64)))

    def test_malformed_validity_time_rejected(self):
        self.assertFalse(gate._is_readable_x509_certificate(
            base64.b64decode(fixtures._BAD_VALIDITY_CERT_B64)))

    def test_rsa_missing_null_rejected(self):
        self.assertFalse(gate._is_readable_public_key(
            base64.b64decode(fixtures._RSA_NO_NULL_B64)))

    def test_rsa_zero_modulus_rejected(self):
        self.assertFalse(gate._is_readable_public_key(
            base64.b64decode(fixtures._RSA_ZERO_MOD_B64)))

    def test_rsa_zero_exponent_rejected(self):
        self.assertFalse(gate._is_readable_public_key(
            base64.b64decode(fixtures._RSA_ZERO_EXP_B64)))

    def test_rsa_valid_positive_accepted(self):
        # RSA strictness is a real parse, not a blanket refusal: a valid RSA
        # SPKI (NULL + strictly-positive modulus/exponent) is accepted, matching
        # the loader.
        self.assertTrue(gate._is_readable_public_key(
            base64.b64decode(fixtures._RSA_VALID_B64)))

    def test_rsa_large_exponent_rejected(self):
        # review #178: the Go loader reads the RSA publicExponent into a Go int
        # (int64 on amd64); an exponent of 2^63 (9 content octets) does not fit
        # and is unreadable ("x509: invalid RSA public exponent"). The gate's
        # decoder refuses it too.
        self.assertFalse(gate._is_readable_public_key(
            base64.b64decode(fixtures._RSA_LARGE_EXP_B64)))

    def test_rsa_large_modulus_positive_accepted(self):
        # review #178: the int-range bound applies to the EXPONENT only. A real
        # 2048-bit RSA modulus (257 octets, far beyond int64) with exponent
        # 65537 is still readable — the modulus is a big.Int and has no upper
        # bound, so the exponent's Go-int bound must NOT leak onto it.
        self.assertTrue(gate._is_readable_public_key(
            base64.b64decode(fixtures._RSA_LARGE_MOD_VALID_B64)))


class TestSpdxAttestation(unittest.TestCase):
    """review #103 item 2: the SPDX (spdxjson) attestation must carry a SIGNED
    NON-EMPTY SPDX document of the expected shape — not just a predicateType and
    a subject list. Independent negative fixtures for missing / empty / foreign
    documents, alongside the positive Syft/cosign shape."""

    def _verify(self, spdx_stmt):
        ev = baseline()
        ev["spdx_attestation"] = json.dumps(spdx_stmt) + "\n"
        return gate.decide_lock_update(ev, BINDINGS, now=NOW)

    def test_valid_spdx_allowed(self):
        allowed, reason = self._verify(make_spdx_statement())
        self.assertTrue(allowed, reason)

    def test_spdx_wrong_predicate_type_rejected(self):
        allowed, reason = self._verify(make_spdx_statement(predicate_type=gate.SLSA))
        self.assertFalse(allowed)
        self.assertIn("SPDX", reason)

    def test_spdx_wrong_subject_digest_rejected(self):
        allowed, reason = self._verify(
            make_spdx_statement(digest="sha256:" + "b" * 64))
        self.assertFalse(allowed)
        self.assertIn("subject", reason)

    def test_spdx_missing_subject_rejected(self):
        stmt = make_spdx_statement()
        stmt["subject"] = []
        allowed, reason = self._verify(stmt)
        self.assertFalse(allowed)
        self.assertIn("subject", reason)

    def test_spdx_missing_attestation_rejected(self):
        ev = baseline()
        ev.pop("spdx_attestation")
        allowed, reason = gate.decide_lock_update(ev, BINDINGS, now=NOW)
        self.assertFalse(allowed)
        self.assertIn("SPDX", reason)

    # --- review #103 item 2: predicate CONTENT, not just the shell ------------

    def test_spdx_missing_predicate_rejected(self):
        stmt = make_spdx_statement()
        stmt.pop("predicate")
        allowed, reason = self._verify(stmt)
        self.assertFalse(allowed)
        self.assertIn("predicate", reason)

    def test_spdx_empty_predicate_rejected(self):
        stmt = make_spdx_statement()
        stmt["predicate"] = {}
        allowed, reason = self._verify(stmt)
        self.assertFalse(allowed)
        self.assertIn("predicate", reason)

    def test_spdx_foreign_document_wrong_version_rejected(self):
        stmt = make_spdx_statement()
        stmt["predicate"]["spdxVersion"] = "SPDX-1.0"  # not SPDX-2.x
        allowed, reason = self._verify(stmt)
        self.assertFalse(allowed)
        self.assertIn("spdxVersion", reason)

    def test_spdx_foreign_document_wrong_spdxid_rejected(self):
        stmt = make_spdx_statement()
        stmt["predicate"]["SPDXID"] = "SPDXRef-SomethingElse"
        allowed, reason = self._verify(stmt)
        self.assertFalse(allowed)
        self.assertIn("SPDXID", reason)

    def test_spdx_empty_packages_rejected(self):
        stmt = make_spdx_statement()
        stmt["predicate"]["packages"] = []
        allowed, reason = self._verify(stmt)
        self.assertFalse(allowed)
        self.assertIn("packages", reason)

    def test_spdx_missing_document_namespace_rejected(self):
        stmt = make_spdx_statement()
        stmt["predicate"].pop("documentNamespace")
        allowed, reason = self._verify(stmt)
        self.assertFalse(allowed)
        self.assertIn("documentNamespace", reason)


class TestGateChangedBetweenJobs(unittest.TestCase):
    """review #99 item 2: the release re-checks the gate against the POLICY pin +
    THIS job's observed blob; a gate that changed between preflight and release is
    refused BEFORE build/push."""

    def _verify(self, gate_doc, **kw):
        params = dict(expected_owner=OWNER, expected_source_sha=PINNED,
                      expected_tools_sha=TOOLS, expected_workflow_sha=WORKFLOW,
                      expected_repository="aiopslab/otus-diplom", expected_package=IMAGE,
                      expected_ref="refs/heads/main", actor=OWNER, run_id=RUN_ID,
                      run_attempt="1", now=NOW,
                      observed_repository="aiopslab/otus-diplom",
                      observed_ref="refs/heads/main",
                      observed_workflow_sha=WORKFLOW)
        params.update(kw)
        return gate.verify_owner_gate(gate_doc, **params)

    def test_valid_gate_accepted(self):
        ok, reason = self._verify(make_gate())
        self.assertTrue(ok, reason)

    def test_gate_workflow_sha_changed_between_jobs_rejected(self):
        # The OWNER_GATE secret was swapped between preflight and release: the gate
        # now documents a DIFFERENT workflow_sha. Re-verification must refuse it
        # even though the observed blob (WORKFLOW) is unchanged.
        ok, reason = self._verify(make_gate(workflow_sha="d" * 40))
        self.assertFalse(ok)
        self.assertIn("workflow_sha", reason)

    def test_gate_source_sha_changed_between_jobs_rejected(self):
        ok, reason = self._verify(make_gate(source_sha="e" * 40))
        self.assertFalse(ok)
        self.assertIn("source_sha", reason)


class TestToolsPin(unittest.TestCase):
    """review #99 item 3 + review #103 item 3: the EXACT pinned tools checkout
    must implement every gate mode the workflow drives AND carry/load both CUE
    policies — a stale tools pin (predating workflow-blob) or one missing a
    policy is refused fail-closed."""

    def _tools_dir(self, gate_text, *, policies=None):
        import tempfile
        d = tempfile.mkdtemp()
        p = Path(d) / "portal" / "tools"
        p.mkdir(parents=True)
        (p / "forgejo_lock_gate.py").write_text(gate_text)
        # Copy the REAL CUE policies into the checkout so a complete tools dir
        # loads them from the SAME checkout (review #103 item 3).
        real_tools = Path(gate.__file__).parent
        names = policies if policies is not None else ("cosign-slsa-policy.cue",
                                                       "cosign-spdx-policy.cue")
        for name in names:
            (p / name).write_text((real_tools / name).read_text())
        return d

    def test_complete_gate_accepted(self):
        d = self._tools_dir(Path(gate.__file__).read_text())
        ok, reason = gate.verify_tools_pin(d)
        self.assertTrue(ok, reason)

    def test_stale_gate_missing_workflow_blob_rejected(self):
        # A gate predating workflow-blob (like the stale PINNED_TOOLS_SHA 32a38ea)
        # is missing the workflow-blob mode and must be refused.
        stale = Path(gate.__file__).read_text().replace(
            'if mode == "workflow-blob":', 'if mode == "workflow-blob-REMOVED":')
        d = self._tools_dir(stale)
        ok, reason = gate.verify_tools_pin(d)
        self.assertFalse(ok)
        self.assertIn("workflow-blob", reason)

    def test_missing_gate_file_rejected(self):
        import tempfile
        d = tempfile.mkdtemp()
        ok, reason = gate.verify_tools_pin(d)
        self.assertFalse(ok)
        self.assertIn("missing", reason)

    # --- review #103 item 3: the CUE policies must be carried by the checkout ---

    def test_gate_with_commands_but_missing_spdx_policy_rejected(self):
        # The gate implements every required mode but the SPDX CUE policy is
        # absent — the workflow opens it only after push/sign, so it must be
        # caught HERE (before any external write), not at verify time.
        d = self._tools_dir(Path(gate.__file__).read_text(),
                            policies=("cosign-slsa-policy.cue",))
        ok, reason = gate.verify_tools_pin(d)
        self.assertFalse(ok)
        self.assertIn("CUE policy missing", reason)

    def test_gate_with_commands_but_missing_slsa_policy_rejected(self):
        d = self._tools_dir(Path(gate.__file__).read_text(),
                            policies=("cosign-spdx-policy.cue",))
        ok, reason = gate.verify_tools_pin(d)
        self.assertFalse(ok)
        self.assertIn("CUE policy missing", reason)

    def test_gate_with_empty_cue_policy_rejected(self):
        d = self._tools_dir(Path(gate.__file__).read_text())
        p = Path(d) / "portal" / "tools" / "cosign-spdx-policy.cue"
        p.write_text("")
        ok, reason = gate.verify_tools_pin(d)
        self.assertFalse(ok)
        self.assertIn("empty", reason)

    def test_gate_with_swapped_cue_policies_rejected(self):
        # review #106 item 3: presence + a bare `predicateType:` substring cannot
        # tell the two policies apart — an EXACT copy of the SLSA policy placed at
        # the SPDX path used to pass (tools_pin=true). Each policy must match its
        # own role; the SPDX path carrying the SLSA policy must be refused.
        d = self._tools_dir(Path(gate.__file__).read_text())
        real_tools = Path(gate.__file__).parent
        p = Path(d) / "portal" / "tools" / "cosign-spdx-policy.cue"
        p.write_text((real_tools / "cosign-slsa-policy.cue").read_text())
        ok, reason = gate.verify_tools_pin(d)
        self.assertFalse(ok)
        self.assertIn("swapped or corrupted", reason)

    def test_gate_with_corrupted_cue_policy_rejected(self):
        # review #106 item 3: a corrupted (truncated) CUE policy is still readable
        # and non-empty, but its bytes no longer match the pre-reviewed reference —
        # it must be refused fail-closed before any external write.
        d = self._tools_dir(Path(gate.__file__).read_text())
        p = Path(d) / "portal" / "tools" / "cosign-spdx-policy.cue"
        raw = p.read_bytes()
        p.write_bytes(raw[: len(raw) // 2])
        ok, reason = gate.verify_tools_pin(d)
        self.assertFalse(ok)
        self.assertIn("swapped or corrupted", reason)


class TestWorkflowStructure(unittest.TestCase):
    """The workflow template encodes the barrier + release-only OIDC + fixed URL."""

    def _doc(self):
        import yaml
        template = Path(__file__).parent / "p8c-portal-forgejo-release.yml.template"
        return yaml.safe_load(template.read_text())

    def test_admission_barrier_job_runs_first(self):
        doc = self._doc()
        jobs = doc["jobs"]
        self.assertIn("admission", jobs)
        self.assertEqual(jobs["admission"]["runs-on"], "otus-diplom-admission")
        self.assertEqual(jobs["test"]["needs"], "admission")

    def test_release_only_oidc(self):
        doc = self._doc()
        jobs = doc["jobs"]
        self.assertTrue(jobs["release"].get("enable-openid-connect"))
        # preflight must NOT enable OIDC / carry id-token (unprivileged gate).
        self.assertNotIn("enable-openid-connect", jobs["preflight"])
        self.assertIsNone(jobs["preflight"].get("permissions", {}).get("id-token"))

    def test_fail_closed_inputs_present(self):
        doc = self._doc()
        # PyYAML 1.1 coerces the bare `on` trigger key to boolean True (see
        # check_forgejo_workflow_syntax.py); accept either spelling.
        trigger = doc.get("on") or doc.get(True)
        inputs = trigger["workflow_dispatch"]["inputs"]
        self.assertIn("admission_confirmed", inputs)
        self.assertIn("oidc_trust_confirmed", inputs)
        self.assertEqual(inputs["admission_confirmed"]["default"], False)
        self.assertEqual(inputs["oidc_trust_confirmed"]["default"], False)

    def test_cosign_version_has_no_double_v(self):
        doc = self._doc()
        self.assertEqual(doc["env"]["COSIGN_VERSION"], "3.1.3")

    def test_tool_versions_have_no_double_v(self):
        # review #99 item 3: rootlesskit/syft/trivy VERSION vars hold the bare tag
        # (buildkit keeps the "v" because its asset name includes it).
        doc = self._doc()
        self.assertEqual(doc["env"]["ROOTLESSKIT_VERSION"], "2.3.1")
        self.assertEqual(doc["env"]["SYFT_VERSION"], "1.55.0")
        self.assertEqual(doc["env"]["TRIVY_VERSION"], "0.76.0")

    def test_verify_attestation_uses_policy_not_annotations(self):
        # review #99 item 1: cosign verify-attestation has NO -a flag; the source
        # binding is enforced via --policy (CUE). The image-signature verify/sign
        # keep the bare -a ref=… (supported there).
        text = (Path(__file__).parent / "p8c-portal-forgejo-release.yml.template").read_text()
        self.assertIn("--policy tools/portal/tools/cosign-slsa-policy.cue", text)
        self.assertIn("--policy tools/portal/tools/cosign-spdx-policy.cue", text)
        self.assertNotIn('-a ref="${{', text)

    def test_release_rechecks_owner_gate(self):
        # review #99 item 2: the release job re-verifies the gate (policy pin +
        # observed blob) BEFORE build/push.
        doc = self._doc()
        steps = [s.get("name", "") for s in doc["jobs"]["release"]["steps"]]
        self.assertIn("Re-verify owner gate in release (before build/push/sign)", steps)

    def test_release_identity_literal_san_pinned(self):
        # Owner decision (#162 comment 12512): the release job pins the LITERAL
        # SAN and refuses any other identity/audience before push/sign.
        text = (Path(__file__).parent / "p8c-portal-forgejo-release.yml.template").read_text()
        self.assertIn('WORKFLOW_IDENTITY: "repo:aiopslab/otus-diplom:ref:refs/heads/main"', text)
        self.assertIn('OIDC_AUDIENCE: "sigstore"', text)
        self.assertIn('"${{ env.WORKFLOW_IDENTITY }}" == "repo:aiopslab/otus-diplom:ref:refs/heads/main"', text)
        self.assertIn('"${{ env.OIDC_AUDIENCE }}" == "sigstore"', text)

    def test_tools_pin_check_step_present(self):
        # review #99 item 3: the exact tools-pin check runs in every job.
        doc = self._doc()
        for job in ("test", "preflight", "release"):
            steps = [s.get("name", "") for s in doc["jobs"][job]["steps"]]
            self.assertIn("Verify pinned tools implement every gate mode (exact tools pin)", steps)

    # --- review #168 item 2: audience bound on all three keyless operations ----

    def test_attest_commands_request_literal_audience(self):
        # The LITERAL sigstore audience is requested (--oidc-client-id) by sign
        # AND both attestations — three occurrences, so the actual token audience
        # is bound for ALL three keyless operations, never left to a default.
        text = (Path(__file__).parent / "p8c-portal-forgejo-release.yml.template").read_text()
        self.assertEqual(text.count('--oidc-client-id "${{ env.OIDC_AUDIENCE }}"'), 3)
        self.assertIn('cosign attest --yes --type spdxjson --oidc-client-id "${{ env.OIDC_AUDIENCE }}"', text)
        self.assertIn('cosign attest --yes --type slsaprovenance --oidc-client-id "${{ env.OIDC_AUDIENCE }}"', text)

    def test_evidence_bundle_does_not_emit_audience(self):
        # The token audience is NOT an observation (not in the certificate, token
        # never logged/saved) — it must not be emitted into the evidence bundle.
        text = (Path(__file__).parent / "p8c-portal-forgejo-release.yml.template").read_text()
        self.assertNotIn('"certificate_audience"', text)

    # --- review #168 item 3: private trust config fail-closed, no fallback ----

    def test_private_keyless_trust_step_present(self):
        # The workflow verifies the PRIVATE trust chain (fail-closed) BEFORE any
        # build/push/sign, so oidc_trust_confirmed=true cannot skip it.
        doc = self._doc()
        steps = [s.get("name", "") for s in doc["jobs"]["release"]["steps"]]
        self.assertIn("Verify private keyless trust configuration (fail-closed, no public fallback)", steps)

    def test_no_public_sigstore_fallback(self):
        # The absence of a public-sigstore fallback is enforced by CODE: sign/
        # attest use the agreed private --signing-config + --trusted-root,
        # verify/verify-attestation pass --trusted-root, and no public sigstore
        # host appears as a cosign target.
        text = (Path(__file__).parent / "p8c-portal-forgejo-release.yml.template").read_text()
        self.assertNotIn("fulcio.sigstore.dev", text)
        self.assertNotIn("rekor.sigstore.dev", text)
        self.assertIn('--signing-config "$RUNNER_TEMP/signing-config.json"', text)
        self.assertIn('--trusted-root "$RUNNER_TEMP/trusted-root.json"', text)

    def test_sign_attest_use_signing_config_not_service_urls(self):
        # review #170: cosign v3.1.3's --use-signing-config defaults TRUE, so
        # explicit --fulcio-url/--rekor-url/--oidc-issuer on sign/attest are a
        # REJECTED combination ("cannot specify service URLs and use signing
        # config"). The three signing commands (sign + 2 attest) therefore pass
        # --signing-config (3x) + --trusted-root and NOT the service-URL flags;
        # the only remaining --fulcio-url/--oidc-issuer is the gate's policy
        # origin input, and --rekor-url survives only on verify/verify-attestation
        # (legacy verify loader) and the gate step.
        text = (Path(__file__).parent / "p8c-portal-forgejo-release.yml.template").read_text()
        self.assertEqual(text.count('--signing-config "$RUNNER_TEMP/signing-config.json"'), 3)
        self.assertEqual(text.count('--fulcio-url "${{ env.FULCIO_URL }}"'), 1)
        self.assertEqual(text.count('--oidc-issuer "${{ env.OIDC_ISSUER }}"'), 1)
        self.assertEqual(text.count('--rekor-url "${{ env.REKOR_URL }}"'), 4)
        # No cosign sign/attest line carries a service URL flag.
        for line in text.splitlines():
            if "cosign sign" in line or "cosign attest" in line:
                self.assertNotIn("--fulcio-url", line)
                self.assertNotIn("--oidc-issuer", line)
                self.assertNotIn("--rekor-url", line)


if __name__ == "__main__":
    unittest.main(verbosity=2)
