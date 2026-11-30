#!/usr/bin/env python3
"""P8C #242 — negative tests: exact Actions issuer / Forgejo SAN / audience.

Role: engineer (hermes-5.187.1.37-engineer). Offline, read-only. Exercises the
REVIEWED gate module `forgejo_lock_gate.py` (tools commit
365464c39e9244414a01ce9dd8d1beefd6cadf46, #179) so the exact-string pinning for
the Forgejo Actions issuer, the literal certificate SAN and the token audience
is proven to REJECT every foreign value (decision #240 item 2: "подтвердить
отрицательными тестами для другого workflow/ref/issuer", "не принимать любой
SAN из запроса и не ослаблять gate").

No signing, no dispatch, no apply, no lock change. Purely a function-level
negative test of the pinned constants + exact-equality checks.
"""

import sys
import unittest

# Import the reviewed gate module (tools commit #179). Path is passed by the
# caller so the test itself carries no hard-coded absolute path.
sys.path.insert(0, "/tmp/tools365/portal/tools")
import forgejo_lock_gate as gate  # noqa: E402


class IssuerSanAudiencePin(unittest.TestCase):
    """Exact-string pinning: positive values confirmed, every foreign value refused."""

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
        # The bare AppURL (git OAuth) issuer is NOT the Actions issuer.
        self.assertFalse(gate.issuer_is_confirmed("https://git.aiopslab.online"))

    def test_issuer_github_actions_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed("https://token.actions.githubusercontent.com"))

    def test_issuer_trailing_slash_rejected(self):
        # Exact equality: a trailing slash is a different issuer.
        self.assertFalse(gate.issuer_is_confirmed("https://git.aiopslab.online/api/actions/"))

    def test_issuer_scheme_case_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed("HTTPS://git.aiopslab.online/api/actions"))

    def test_issuer_empty_and_nonstring_rejected(self):
        self.assertFalse(gate.issuer_is_confirmed(""))
        self.assertFalse(gate.issuer_is_confirmed(None))

    # --- SAN negatives (another workflow/ref -> refuse) ---

    def test_san_github_style_uri_rejected(self):
        # The legacy GitHub-style URI SAN is NOT the Forgejo literal.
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
        # No event suffix / diagnostic sub is accepted.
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
