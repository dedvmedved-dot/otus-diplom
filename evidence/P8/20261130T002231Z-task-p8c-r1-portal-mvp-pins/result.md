# P8C #234 result — Portal MVP pins fix + safe candidate without release

Role: engineer (Hermes). Base: main `03a2af14027019803374bc4ed885af0fac8f29ee`.
New source: `18d15a28ee3d9102e3611a6b540953059d2363d5`. UTC runid `20261130T002231Z`.
Branch: `engineer/234-p8c-pins-safe-candidate`.

This is a FRESH build — NOT the #231 build (4c09d6b4 / binary 3a038704…). No
deploy, no dispatch, no trust change, no release-lock edit to verified.

## Part 1 — pins + build (security gate now CLEAN)

| Item | #231 (was) | #234 (now) |
|---|---|---|
| Go | 1.27.3 | **1.27.4** (archive sha256 7226736c… VERIFIED) |
| x/net | v0.49.0 | **v0.62.0** |
| x/text | v0.33.0 | **v0.43.0** |
| client-go | v0.36.2 | v0.36.2 (UNCHANGED — no mass update) |
| trivy | 0 CRITICAL, 9 HIGH, 9 MEDIUM, 1 UNKNOWN | **0 CRITICAL / 0 HIGH / 0 MEDIUM / 0 LOW / 0 UNKNOWN** |
| govulncheck | 10 reachable (x/net + x/text + stdlib) | **No vulnerabilities found (EXIT=0)** |

- verify/vet/test/race: ALL PASS (see 14-build-tests.txt).
- **ACTUAL rootless builder** (not "rootless-equivalent" on root sandbox):
  buildkitd v0.34.0 under rootlesskit v2.3.1 as non-root user `sk` (uid 1000),
  userns + slirp4netns + newuidmap/newgidmap (proven by ps ownership + buildctl).
- New binary sha256 `64d2d54a0640d2390dfb0f28f317345a2b010ce0f48d0a3464a2d0b754258766`.
- New OCI manifest digest `sha256:8c739562a2dd6417953d9d454f7a63be3737c705565e6372ec70c1d235d948d4`
  (config `sha256:3eebd7ee70eb3f0ce23937f82c65b4eb569c5254727b7271bb5b688336d18a9e`,
  User 65532:65532, scratch base, Entrypoint /portal, ExposedPorts 8080/8081).
- SBOM SPDX (syft 1.55.0, 46 packages); trivy 0.76.0; govulncheck v1.10.0.
- Merged-ID ledger (18-security-ledger.md) closes all 18 IDs incl **CVE-2026-46600**
  (GO-2026-5942, x/net dns/dnsmessage v0.56.0 fix) — 0 unaccepted HIGH/CRITICAL.

## Part 2 — read-only CNPG/WAL/backup inventory (NO apply)

20-cnpg-wal-backup-inventory.md: 3/3 CNPG healthy; actual pod labels match the
candidate networkpolicy selectors (0 mismatches); barman-cloud plugin operator
correctly out-of-scope (control plane, cnpg-system); S3 egress IP freshness
re-confirmed (s3-backup.demo-pak.test → 172.30.143.10). Baseline ABSENT in
`portal` (only sigstore policy exists) — the Architect's §6 concern confirmed.
Apply order, health control, and UID-preconditioned rollback documented; mutation
authorization NOT taken.

## Part 3 — public params #222, workflow/policy pins, SAN+CT

30-public-params-workflow-pins-san-ct.md: trust-anchor fingerprints (#222) match
the Architect's #223 review but are NOT merged to `main`; workflow checkout SHA in
main is STALE (`11d5960a…` vs pinned `11bd7190…`); SAN + SCT evidence for the
keyless identity still MISSING (Architect decisions #189/#223). No new identity,
no CT bypass, no test key #221.

## Result to Architect

READY_FOR_ARCHITECT_REVIEW — security gate CLEAN; fresh rootless build + new
digest + scans + merged-ID ledger delivered; Part 2/3 findings attached. FINAL
ACCEPTED is the Architect's alone. Signing/attestation and dispatch remain
blocked on the unchanged SAN/CT decisions (not a security-gate issue anymore).
