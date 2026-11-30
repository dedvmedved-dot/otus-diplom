# 30 — Part 3 verification: public params #222, workflow/policy pins, SAN+CT

Role: engineer. UTC 2026-11-30. Read-only verification. NO new identity, NO CT
bypass, NO test key (#221). Results attached to this task (no review chain opened).

## 1. Public parameters #222 (Sigstore trust anchors)

Issue #222 head SHA `10844ea63932f5c3085307e67eb9f93e397d1420` (branch
`engineer/221-live-deploy-sigstore`), which carries the public trust anchors:

- docs/architecture/trust-anchors/current.json (pointer v1)
- docs/architecture/trust-anchors/v1/manifest.json — anchors with DER SHA-256 fingerprints:
  - fulcio-root       `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9`
  - fulcio-intermediate `82ec9c20ba63190aaea044b66743fd26c23480bd84ff462623f61fd92f400b05`
  - rekor (spki)      `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10`
  - (rekor keyId `BLaCqgvJHQ/DJhS4A/E6q8BP2sMYQNOeZkeU+bGXnhA=` per #223)
- docs/architecture/trust-anchors/v1/{fulcio-root,fulcio-intermediate,rekor}.pem

These fingerprints MATCH the Architect's #223 review body exactly.

**Finding: `docs/architecture/trust-anchors/` is NOT in `main`.** It lives only on
branch `engineer/221-live-deploy-sigstore` (and its review branches). The public
anchor publication to main is a SEPARATE outstanding item (publication is
Owner/dispatch-time per #226 §6.1); the runtime trust server publishes
`/.well-known/trust-anchors/` via the `trust` pod (sigstore ns, Running).

## 2. Final workflow/policy pins — consistency check

`.forgejo/workflows/p8c-portal-forgejo-release.yml` (main) env pins vs
`portal/tools/pins.lock.json` and `portal/versions.lock`:

| Pin | forgejo workflow (main) | pins.lock.json / versions.lock | Consistent? |
|---|---|---|---|
| GO_VERSION | 1.27.4 (updated this task) | 1.27.4 | ✓ |
| GO_SHA256 | 7226736c… (updated) | 7226736c… | ✓ |
| checkout action | `https://data.forgejo.org/actions/checkout@11d5960a326750d5838078e36cf38b85af677262` | `actions/checkout` `11bd71901bbe5b1630ceea73d27597364c9af683` (v4.2.2) | ✗ STALE — workflow blob still carries the old checkout SHA |
| PINNED_SOURCE_SHA | 4c09d6b4… (#231 source) | (new candidate) 18d15a28… | ✗ needs re-pin at dispatch to the accepted candidate |
| PINNED_TOOLS_SHA | 32a38ea… | — | (unchanged; tools tree not part of this task) |

**Finding:** the workflow checkout SHA (`11d5960a…`) is the STALE blob the
Architect already flagged in #233 (§8.11 / 10-source-lock.json note: "stale
workflow blob in main (tools 32a38ea / checkout 11d5960a) must be replaced by the
corrected candidate template at dispatch"). It is NOT the pinned `11bd7190…`
(v4.2.2). Substitution is a dispatch-time authorized-run action (#226 §6.1) —
NOT performed here (no dispatch authorized).

## 3. SAN + CT evidence for the chosen identity

Chosen (unchanged) keyless identity: SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main`,
issuer `https://git.aiopslab.online/api/actions`, audience `sigstore`,
image `git.aiopslab.online/aiopslab/otus-diplom-portal`.

Status of SAN + CT/SCT proof:
- **SAN issuance: NOT PROVEN.** Private Fulcio v1.10.2 `github-workflow` provider
  issues a GitHub-style SAN, not the Forgejo `repo:…/ref:…` sub → ARCHITECT
  DECISION REQUIRED (#189). No exact-SAN certificate for the Forgejo identity
  exists in evidence.
- **CT / SCT: NOT PROVEN.** cosign v3.1.3 keyless verify requires ≥1 SCT with no
  bypass; no verified SCT from a CT log for this identity is present (no
  signature/attestation was produced in #231; `19` empty). ARCHITECT DECISION
  REQUIRED (#189/#223).
- **No signature or attestation was produced this run either** — signing remains
  blocked on the same two Architect decisions; identity NOT changed, CT NOT
  disabled, test key #221 NOT used.

## 4. Missing (explicit list — not resolvable by engineer)

1. Exact-SAN certificate evidence for the Forgejo keyless identity (custom
   identity provider / SAN contract) — Architect decision.
2. A verifiable SCT from a CT log (no `--insecure-ignore-sct`) — Architect decision.
3. `docs/architecture/trust-anchors/` merge to `main` (public anchor publication).
4. Workflow checkout SHA re-pin `11d5960a… → 11bd7190…` + PINNED_SOURCE_SHA →
   accepted candidate (dispatch-time substitution, Owner-authorized).
5. Signing key alternative §8.11 (a real protected release key/KMS bound to this
   image) — absent; not created.

## 5. Disposition

Part 3 verification complete. Security gate is now CLEAN (Part 1); the remaining
release blockers are the unchanged supply-chain identity items (SAN/CT) plus the
dispatch-time pin substitution. No new identity, no CT bypass, no test key.
