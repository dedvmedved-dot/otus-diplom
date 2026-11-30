# P8C-R1 Portal MVP — result (#231, release order #227)

Role: engineer (Hermes). Base: main `03a2af14027019803374bc4ed885af0fac8f29ee`.
Source built: `4c09d6b4a85e2d021516244988f48b92eade7acf` (PINNED_SOURCE_SHA).
UTC runid: `20261129T235745Z`.

## Gates

| Gate | Status |
|---|---|
| G0 Git / start state | PASS (see 01-start-state.md, 02-git-ancestry.json) |
| G0 Runtime precheck | PASS (03-platform-precheck.json) |
| G0 Gateway/ingress baseline | PASS (04-gateway-baseline.json) |
| G0 NetworkPolicy | ABSENT BASELINE in portal (08-effective-network-policy.md — additive-only approach) |
| G1 interfaces/locks | PASS (source already implemented in tree; registry pin aligned to Forgejo per #227) |
| G2 local build (tests/vet/race/mod verify) | PASS (14-build-tests.txt) |
| G2 OCI build (scratch/nonroot) | PASS (15-image-digests.json — manifest sha256:83f65aef…) |
| G2 SBOM / scans | PARTIAL — 0 CRITICAL, but 9 HIGH + 1 stdlib reachable → ARCHITECT RISK DECISION (17-scans.json, 18-security-ledger.md) |
| G2 signing / attestation | **BLOCKED_SUPPLY_CHAIN** (19-provenance-and-image-signature.json) |
| G3–G6 deploy (migrate/backend/ingress/UI) | NOT_EXECUTED (blocked on signing identity + security gate) |
| G7 access/postcheck | NOT_EXECUTED (no runtime) |
| G8 evidence | produced (this package) |

## Key digests / SHAs

- source_sha `4c09d6b4a85e2d021516244988f48b92eade7acf` (tree sha256 `e273368f…`)
- tools_sha `365464c39e9244414a01ce9dd8d1beefd6cadf46`
- workflow blob `100eca2bb34041064d2539e7c5eeeb2ee66840b0` (sha256 `77451220…`)
- binary sha256 `3a038704e8b37bb9820a689225ab0de1d49f8a66524155dc9e79d6ae6858c7a1`
- OCI manifest digest `sha256:83f65aefccd9b6dbbbcef041ed819392e2633abdf6c4369b41229eeef4d36846`
- Go 1.27.3 (archive sha256 `65efbc80…` VERIFIED); syft 1.55.0; trivy 0.76.0; buildkit 0.34.0

## Target criteria

| Criterion | Value |
|---|---|
| PORTAL_UI | NOT_DEPLOYED (blocked) |
| PORTAL_API | NOT_DEPLOYED (blocked) |
| PORTAL_DB | CONNECTED (pre-existing CNPG portal-db healthy; Portal app not deployed) |
| PLATFORM_STATUS | NOT_DEPLOYED (blocked) |

## Why release/deploy is blocked (two independent decisions required)

1. **Signing identity (BLOCKED_SUPPLY_CHAIN).** Keyless is fail-closed
   (`oidc_trust_confirmed=false`): private Fulcio v1.10.2 `github-workflow` provider
   issues a GitHub SAN, not the Forgejo sub — SAN-issuance = ARCHITECT DECISION
   REQUIRED (#189); keyless verify requires one SCT with no bypass — CT = ARCHITECT
   DECISION REQUIRED (#189). The §8.11 alternative (already-authorized protected
   release key/KMS bound to this image) is NOT available — only the #221 test key,
   explicitly disqualified. Hermes did not change identity, did not disable CT, and
   did not use the test key.
2. **Security gate (ARCHITECT RISK DECISION REQUIRED).** 0 CRITICAL, but 9 unfixed
   HIGH (x/net v0.49.0 + x/text v0.33.0, pinned client-go deps) + 1 stdlib
   (GO-2026-6859, unused MaxBytesReader path). Not fixable without a forbidden dep/
   toolchain bump. See 18-security-ledger.md.

Per release order §2, with the alternative path unsupported, the correct outcome is
the completed **local build/tests/scans + prepared manifests without release** — which
is what was delivered. Registry push/pull was verified (then the throwaway tag was
removed); no unsigned image was left in the registry; `portal/versions.lock`
`image.digest` stays `NOT_VERIFIED`.

## Manifests prepared (no release)

- `portal/versions.lock` `image.registry` → `git.aiopslab.online/aiopslab/otus-diplom-portal` (owner decision #227; aligned with source_sha).
- `portal/manifests/deployment.yaml` image ref (web + migration Job) → `git.aiopslab.online/aiopslab/otus-diplom-portal@sha256:REPLACE_WITH_VERIFIED_DIGEST` (digest placeholder retained — filled only after signed release).

## Known prerequisites remaining (owner-gated, NOT requested here unless confirmed deficit)

- Release workflow dispatch admission barrier: `OWNER_GATE`, `POLICY_WORKFLOW_SHA`
  (= new workflow blob after placeholder substitution), `REGISTRY_TOKEN` (dedicated),
  `PRIVATE_TRUST_ROOT`/`PRIVATE_SIGNING_CONFIG` (keyless, moot until SAN/CT resolved).
- Placeholder substitution of `portal/tools/p8c-portal-forgejo-release.yml.template`
  (checkout `11bd7190…` + public Fulcio/Rekor params) is a dispatch-time action (#226 §6.1).

## Result to Architect

READY_FOR_ARCHITECT_REVIEW (build + prepare complete). FINAL ACCEPTED is the
Architect's alone. P8D+ not started. Raw evidence: this directory.
