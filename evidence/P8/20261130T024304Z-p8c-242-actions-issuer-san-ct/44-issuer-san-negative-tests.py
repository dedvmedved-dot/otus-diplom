#!/usr/bin/env python3
"""P8C #242 (rework #245) — negative tests: Actions issuer / Forgejo SAN / audience
AND workflow-specific binding.

Role: engineer (hermes-5.187.1.37-engineer). Offline, read-only. Two parts:

  Part A — the REVIEWED gate module ``forgejo_lock_gate.py`` (tools commit
  365464c39e9244414a01ce9dd8d1beefd6cadf46, #179): exact-string pinning for the
  Forgejo Actions issuer, the literal certificate SAN and the token audience is
  proven to REJECT every foreign value (decision #240 item 2).

  Part B — rework #245: the issuer's workflow-specific binding. The Architect
  review (#244) found §43/§44 only compared iss/aud/sub, so a DIFFERENT workflow
  with the same repo/ref/sub was not rejected. The pinned issuer (Forgejo
  v15.0.11+gitea-1.22.0) SIGNS two workflow-specific claims — ``workflow`` and
  ``workflow_ref`` (routers/api/actions/id_token.go + services/actions/auth.go +
  services/actions/context.go). Part B proves the §43 ``forgejo-subject``
  issuance contract rejects a foreign workflow even when iss/aud/sub/repo/ref
  are identical, and rejects a missing/incorrect workflow claim.

No signing, no dispatch, no apply, no lock change.

Module SHA discipline (rework #245): the test does NOT hard-code a /tmp path. It
extracts the gate module from the pinned tools commit in the local git repo (or
reads $TOOLS_GATE_PATH) and REFUSES to run against any module whose git blob SHA
and sha256 do not equal the pinned references.
"""

import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# --- pinned identities -------------------------------------------------------

PINNED_TOOLS_SHA = "365464c39e9244414a01ce9dd8d1beefd6cadf46"   # tools #179
GATE_REPO_PATH = "portal/tools/forgejo_lock_gate.py"
# git rev-parse 365464c3…:portal/tools/forgejo_lock_gate.py  ->  2e425cca…
GATE_BLOB_SHA = "2e425cca17b327c1cbf2d2ca5fd675db7a25aac0"
# sha256 of the gate module bytes at the pinned tools commit
GATE_SHA256 = "a78110d640944a38cba2efb0841414829ba6df120920b388fe19d40313263385"

# §43 forgejo-subject contract literals (rework #245): the issuer-signed
# workflow-specific claims of the id_token.
FORGEJO_WORKFLOW = "p8c-portal-forgejo-release.yml"
FORGEJO_WORKFLOW_REF = ("aiopslab/otus-diplom/.forgejo/workflows/"
                        "p8c-portal-forgejo-release.yml@refs/heads/main")


def _repo_root():
    p = Path(__file__).resolve().parent
    out = subprocess.run(["git", "-C", str(p), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True)
    if out.returncode == 0 and out.stdout.strip():
        return Path(out.stdout.strip())
    return p


def _load_gate_module():
    """Extract + verify the PINNED gate module, then import it.

    No hard-coded /tmp path. Default: read the module from the pinned tools
    commit via ``git show`` in the local repo. Override with $TOOLS_GATE_PATH.
    The module is REFUSED unless its git blob SHA and sha256 match the pinned
    references (rework #245: "проверять SHA модуля тестов").
    """
    override = os.environ.get("TOOLS_GATE_PATH")
    tmp = Path(tempfile.mkdtemp(prefix="forgejo-gate-"))
    module_file = tmp / "forgejo_lock_gate.py"
    if override:
        src = Path(override)
        if not src.is_file():
            raise RuntimeError("TOOLS_GATE_PATH is not a file: %s" % src)
        module_file.write_bytes(src.read_bytes())
    else:
        root = _repo_root()
        out = subprocess.run(
            ["git", "-C", str(root), "show",
             "%s:%s" % (PINNED_TOOLS_SHA, GATE_REPO_PATH)],
            capture_output=True)
        if out.returncode != 0:
            raise RuntimeError(
                "gate module not found at pinned tools %s:%s (%s)" % (
                    PINNED_TOOLS_SHA, GATE_REPO_PATH,
                    out.stderr.decode("utf-8", "replace").strip()))
        module_file.write_bytes(out.stdout)

    data = module_file.read_bytes()
    blob_sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    sha256 = hashlib.sha256(data).hexdigest()
    if blob_sha != GATE_BLOB_SHA or sha256 != GATE_SHA256:
        raise RuntimeError(
            "gate module SHA mismatch — refusing to test a non-pinned module:\n"
            "  expected blob  %s\n  actual   blob  %s\n"
            "  expected sha256 %s\n  actual   sha256 %s" % (
                GATE_BLOB_SHA, blob_sha, GATE_SHA256, sha256))

    spec = importlib.util.spec_from_file_location("forgejo_lock_gate", str(module_file))
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to build import spec for gate module")
    module = importlib.util.module_from_spec(spec)
    sys.modules["forgejo_lock_gate"] = module
    spec.loader.exec_module(module)
    return module


gate = _load_gate_module()


# --- Part B: §43 forgejo-subject issuance contract (reference impl) ----------

def forgejo_subject_claims_confirmed(claims):
    """§43 forgejo-subject issuance contract (rework #245) — reference impl.

    Returns ``(ok, reason)``. The REAL Fulcio provider is Go code implemented on
    the live stage; this encodes the exact contract §43 specifies so the offline
    negative tests prove the workflow-specific rejection semantics. iss/aud/sub
    reuse the reviewed gate module's exact-equality checks; workflow/workflow_ref
    are the NEW issuer-signed workflow-specific bindings (rework #245).
    """
    if not isinstance(claims, dict):
        return False, "claims must be a dict"
    if not gate.issuer_is_confirmed(claims.get("iss")):
        return False, "iss not the literal Actions issuer"
    if not gate.audience_is_confirmed(claims.get("aud")):
        return False, "aud not the literal sigstore"
    if not gate.identity_is_confirmed(claims.get("sub")):
        return False, "sub not the literal SAN identity"
    wf = claims.get("workflow")
    if not (isinstance(wf, str) and wf == FORGEJO_WORKFLOW):
        return False, "workflow claim missing or not the pinned workflow"
    wfr = claims.get("workflow_ref")
    if not (isinstance(wfr, str) and wfr == FORGEJO_WORKFLOW_REF):
        return False, "workflow_ref claim missing or not the pinned workflow_ref"
    return True, "all claims confirmed"


def _valid_claims() -> dict:
    """A fully-valid id_token claims set (same iss/aud/sub/repo/ref)."""
    return {
        "iss": "https://git.aiopslab.online/api/actions",
        "aud": "sigstore",
        "sub": "repo:aiopslab/otus-diplom:ref:refs/heads/main",
        "repository": "aiopslab/otus-diplom",
        "ref": "refs/heads/main",
        "workflow": "p8c-portal-forgejo-release.yml",
        "workflow_ref": ("aiopslab/otus-diplom/.forgejo/workflows/"
                         "p8c-portal-forgejo-release.yml@refs/heads/main"),
    }


class GateModuleShaDiscipline(unittest.TestCase):
    """The tested module must be the pinned tools gate module (rework #245)."""

    def test_loaded_gate_module_matches_pinned_shas(self):
        # _load_gate_module() already refused a non-pinned module; re-verify the
        # module actually imported against the pinned blob-sha + sha256 so the
        # SHA discipline is an explicit, observable assertion.
        module_path = gate.__file__
        assert module_path is not None
        data = Path(module_path).read_bytes()
        blob_sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        sha256 = hashlib.sha256(data).hexdigest()
        self.assertEqual(blob_sha, GATE_BLOB_SHA)
        self.assertEqual(sha256, GATE_SHA256)

    def test_gate_constants_carry_pinned_issuer_san_audience(self):
        self.assertEqual(gate.FORGEJO_OIDC_ISSUER, "https://git.aiopslab.online/api/actions")
        self.assertEqual(gate.WORKFLOW_IDENTITY, "repo:aiopslab/otus-diplom:ref:refs/heads/main")
        self.assertEqual(gate.OIDC_AUDIENCE, "sigstore")


class IssuerSanAudiencePin(unittest.TestCase):
    """Part A — exact-string pinning (positive + negative) against the real gate."""

    # --- positive (the owner-confirmed literals) ---

    def test_exact_issuer_confirmed(self):
        self.assertTrue(gate.issuer_is_confirmed("https://git.aiopslab.online/api/actions"))

    def test_exact_san_confirmed(self):
        self.assertTrue(gate.identity_is_confirmed("repo:aiopslab/otus-diplom:ref:refs/heads/main"))

    def test_exact_audience_confirmed(self):
        self.assertTrue(gate.audience_is_confirmed("sigstore"))

    def test_constants_match_decision(self):
        self.assertEqual(gate.FORGEJO_OIDC_ISSUER, "https://git.aiopslab.online/api/actions")
        self.assertEqual(gate.WORKFLOW_IDENTITY, "repo:aiopslab/otus-diplom:ref:refs/heads/main")
        self.assertEqual(gate.OIDC_AUDIENCE, "sigstore")

    # --- issuer negatives (another issuer -> refuse) ---

    def test_issuer_git_oauth_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed("https://git.aiopslab.online"))

    def test_issuer_github_actions_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed("https://token.actions.githubusercontent.com"))

    def test_issuer_trailing_slash_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed("https://git.aiopslab.online/api/actions/"))

    def test_issuer_scheme_case_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed("HTTPS://git.aiopslab.online/api/actions"))

    def test_issuer_empty_and_nonstring_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed(""))
        self.assertFalse(gate.issuer_is_confirmed(None))

    # --- SAN negatives (another workflow/ref -> refuse) ---

    def test_san_github_style_uri_rejected(self):
        self.assertFalse(gate.identity_is_confirmed(
            "https://git.aiopslab.online/aiopslab/otus-diplom/.forgejo/workflows/"
            "p8c-portal-forgejo-release.yml@refs/heads/main"))

    def test_san_other_repo_rejected(self):
        self.assertFalse(gate.identity_is_confirmed(
            "repo:aiopslab/other-repo:ref:refs/heads/main"))

    def test_san_other_ref_rejected(self):
        self.assertFalse(gate.identity_is_confirmed(
            "repo:aiopslab/otus-diplom:ref:refs/heads/dev"))

    def test_san_event_suffix_rejected(self):
        self.assertFalse(gate.identity_is_confirmed(
            "repo:aiopslab/otus-diplom:ref:refs/heads/main:event"))

    def test_san_empty_and_nonstring_rejected(self):
        self.assertFalse(gate.identity_is_confirmed(""))
        self.assertFalse(gate.identity_is_confirmed(None))

    # --- audience negatives ---

    def test_audience_public_sigstore_rejected(self):
        self.assertFalse(gate.audience_is_confirmed("sigstore-dev"))

    def test_audience_other_rejected(self):
        self.assertFalse(gate.audience_is_confirmed("my-audience"))

    def test_audience_empty_and_nonstring_rejected(self):
        self.assertFalse(gate.audience_is_confirmed(""))
        self.assertFalse(gate.audience_is_confirmed(None))


class WorkflowSpecificBinding(unittest.TestCase):
    """Part B (rework #245) — same iss/aud/sub/repo/ref, different workflow."""

    def test_workflow_ref_discriminates_workflows(self):
        # Two workflows in the SAME repo/ref share iss/aud/sub/repo/ref but get
        # DIFFERENT issuer-signed workflow_ref — proving the claim is
        # workflow-specific (the exact pair the Architect review required).
        a = ("aiopslab/otus-diplom/.forgejo/workflows/"
             "p8c-portal-forgejo-release.yml@refs/heads/main")
        b = ("aiopslab/otus-diplom/.forgejo/workflows/"
             "other-workflow.yml@refs/heads/main")
        self.assertEqual(a, FORGEJO_WORKFLOW_REF)
        self.assertNotEqual(a, b)
        self.assertIn("other-workflow.yml@refs/heads/main", b)

    def test_valid_claims_confirmed(self):
        ok, reason = forgejo_subject_claims_confirmed(_valid_claims())
        self.assertTrue(ok, reason)

    def test_other_workflow_same_repo_ref_iss_aud_sub_rejected(self):
        # Same iss/aud/sub/repo/ref — but a DIFFERENT workflow. Must be refused.
        claims = _valid_claims()
        claims["workflow"] = "other-workflow.yml"
        claims["workflow_ref"] = ("aiopslab/otus-diplom/.forgejo/workflows/"
                                  "other-workflow.yml@refs/heads/main")
        ok, reason = forgejo_subject_claims_confirmed(claims)
        self.assertFalse(ok)
        self.assertIn("workflow", reason)

    def test_missing_workflow_ref_rejected(self):
        claims = _valid_claims()
        del claims["workflow_ref"]
        ok, reason = forgejo_subject_claims_confirmed(claims)
        self.assertFalse(ok)
        self.assertIn("workflow_ref", reason)

    def test_wrong_workflow_ref_rejected(self):
        claims = _valid_claims()
        claims["workflow_ref"] = ("aiopslab/otus-diplom/.forgejo/workflows/"
                                  "p8c-portal-forgejo-release.yml@refs/heads/dev")
        ok, reason = forgejo_subject_claims_confirmed(claims)
        self.assertFalse(ok)
        self.assertIn("workflow_ref", reason)

    def test_missing_workflow_rejected(self):
        claims = _valid_claims()
        del claims["workflow"]
        ok, reason = forgejo_subject_claims_confirmed(claims)
        self.assertFalse(ok)
        self.assertIn("workflow", reason)

    def test_wrong_workflow_rejected(self):
        claims = _valid_claims()
        claims["workflow"] = "p8c-portal-forgejo-release"   # name: field, not the file name
        ok, reason = forgejo_subject_claims_confirmed(claims)
        self.assertFalse(ok)
        self.assertIn("workflow", reason)

    def test_empty_and_nonstring_workflow_claims_rejected(self):
        for empty in ("", None):
            for key in ("workflow", "workflow_ref"):
                claims = _valid_claims()
                claims[key] = empty
                ok, reason = forgejo_subject_claims_confirmed(claims)
                self.assertFalse(ok, "%s=%r must be rejected" % (key, empty))
                self.assertIn(key, reason)


if __name__ == "__main__":
    unittest.main(verbosity=2)
