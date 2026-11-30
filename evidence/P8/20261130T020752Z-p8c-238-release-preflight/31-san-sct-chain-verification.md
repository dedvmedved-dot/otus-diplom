# 31 — SAN + SCT chain verification to #222 anchors (P8C #238, item 2)

Role: engineer. UTC 2026-11-30. Read-only verification from public/repo materials.
NO signing, NO cert issuance, NO identity change, NO CT disable, NO test key #221.

## Required proof (architect order #237 item 2)

A leaf certificate that satisfies ALL of:

1. chain to the verified #222 anchors (private Fulcio root/intermediate + Rekor SPKI);
2. OIDC issuer = `https://git.aiopslab.online/api/actions`;
3. literal SAN value = `repo:aiopslab/otus-diplom:ref:refs/heads/main` in the leaf;
4. SCT signed by a trusted CT key for that certificate.

Explicitly stated: OIDC sub, a Rekor entry, or the mere presence of an SCT
extension do NOT by themselves prove the result.

## Findings

### 2a. Trust anchors #222 — fingerprints match #223, but NOT on the checked SHA

Anchors live at `docs/architecture/trust-anchors/` on branch
`engineer/221-live-deploy-sigstore` head `10844ea63932f5c3085307e67eb9f93e397d1420`
(issue #222). Manifest v1 fingerprints (re-verified this run):

| role | DER sha256 fingerprint |
|---|---|
| fulcio-root | `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9` |
| fulcio-intermediate | `82ec9c20ba63190aaea044b66743fd26c23480bd84ff462623f61fd92f400b05` |
| rekor (spki) | `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10` |

These match the Architect's #223 review body. BUT:

    git ls-tree -r --name-only origin/main | grep -i trust-anchor     # → NONE
    git ls-tree -r --name-only 18d15a28     | grep -i trust-anchor     # → NONE
    git merge-base --is-ancestor 10844ea6 origin/main  # → NOT ancestor
    git merge-base --is-ancestor 10844ea6 18d15a28     # → NOT ancestor

**Anchor availability at the checked SHA (main 03a2af1 / candidate 18d15a28):
NOT AVAILABLE** — the anchors exist only on the #222 branch, not merged to main
and not in the candidate. (Publication to main is the separate Owner/dispatch item
#226 §6.1; the runtime `trust` pod publishes `/.well-known/trust-anchors/`.)

### 2b. Issuer — live discovery vs workflow pin

Live read-only discovery (git.aiopslab.online):

    GET /.well-known/openid-configuration            → issuer "https://git.aiopslab.online"  (git OAuth)
    GET /api/actions/.well-known/openid-configuration → issuer "https://git.aiopslab.online/api/actions"

So the Forgejo **Actions** OIDC issuer (what a keyless certificate's `iss` claim
would carry) is `https://git.aiopslab.online/api/actions` — matching the architect's
required issuer.

The workflow and gate tool pin a DIFFERENT issuer:

    .forgejo/workflows/p8c-portal-forgejo-release.yml  OIDC_ISSUER: "https://git.aiopslab.online"
    portal/tools/forgejo_lock_gate.py                 FORGEJO_OIDC_ISSUER = "https://git.aiopslab.online"

**DISCREPANCY**: the pinned issuer is the git OAuth issuer, NOT the Actions issuer
`https://git.aiopslab.online/api/actions`. cosign `--certificate-oidc-issuer` at the
actual run would check the wrong value. (Identity NOT changed here — item is
Architect decision; see §3 minimal fix.)

### 2c. Literal SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main` — NOT PROVEN

No leaf certificate carrying this SAN exists in the repository or in any produced
signature/attestation (no keyless signature was ever produced for the Forgejo
identity — #231 `19` empty, this run produced none). The workflow instead declares
a GitHub-style identity:

    WORKFLOW_IDENTITY: "https://git.aiopslab.online/aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main"

which is NOT the Forgejo `repo:…:ref:…` SAN. No certificate with the literal SAN
`repo:aiopslab/otus-diplom:ref:refs/heads/main` is available in public materials.

### 2d. SCT signed by a trusted CT key — NOT PROVEN

No certificate exists (2c), therefore no SCT for it exists. No CT-log SCT is
present in evidence for this identity. CT is NOT disabled in the workflow (no
`--insecure-ignore-sct` / `--insecure-ignore-tlog`), but with no cert there is
nothing to verify an SCT against.

## 3. Minimal fix (not executed — requires Architect decision)

1. Re-pin issuer: `OIDC_ISSUER` / `FORGEJO_OIDC_ISSUER` →
   `https://git.aiopslab.online/api/actions`.
2. Configure the private Fulcio `github-workflow` provider (or a Forgejo identity
   provider) to issue the literal SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main`
   for this workflow identity — the private Fulcio v1.10.2 currently issues a
   GitHub-style SAN, not the Forgejo sub (#189).
3. Produce a real keyless signature/attestation at a live run, obtaining an SCT
   from the trusted CT log, and verify `cosign verify … --certificate-identity
   repo:aiopslab/otus-diplom:ref:refs/heads/main --certificate-oidc-issuer
   https://git.aiopslab.online/api/actions` (no SCT bypass).
4. Merge `docs/architecture/trust-anchors/` to main (public anchor publication).

None of these were performed: identity not changed, CT not disabled, test key
#221 not used, no dispatch/sign/apply.

## 4. Verdict (item 2)

NO-GO — the required exact-SAN leaf certificate + trusted-CT SCT proof does not
exist in the available public materials, and the #222 anchors are not available at
the checked SHA (main / candidate). See `result.md` for the combined disposition.
