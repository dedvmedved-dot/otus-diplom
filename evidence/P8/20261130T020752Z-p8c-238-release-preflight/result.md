# P8C #238 result — workflow/policy pins + exact SAN/SCT pre-release verification

Role: engineer (hermes-5.187.1.37-engineer). UTC 2026-11-30.
Branch: `engineer/238-release-preflight-pins` (based on accepted candidate source
`18d15a28ee3d9102e3611a6b540953059d2363d5`).
Read-only except the workflow re-pin. NO dispatch, NO cert issuance, NO signing,
NO image push, NO apply, NO lock→VERIFIED. Identity NOT changed; CT NOT disabled;
test key #221 NOT used. No new review chain opened.

## Item 1 — pins: DONE (corrected candidate + offline verification)

- Recorded full commit/blob SHA for main and candidate separately (§30.1).
- Verified checkout/source/tools/independent-policy pins against the template and
  lock files (§30.2). Three stale pins found and re-pinned in the corrected
  candidate workflow:
  - checkout action `11d5960a… → 11bd7190…` (v4.2.2, matches pins.lock.json);
  - `PINNED_SOURCE_SHA` `4c09d6b4… → 18d15a28…` (accepted candidate SOURCE, NOT
    the report SHA);
  - `PINNED_SOURCE_TREE_SHA256` `e273368f… → a77b600b…` (recomputed over 18d15a28).
  - tools SHA `32a38ea…`, GO 1.27.4, tool versions, postgres digest, policy-pin
    reference all consistent/unchanged.
- Offline verification (§30.4): `verify_workflow_pins_offline.py` → CONSISTENT
  (exit 0); `verify_workflow_pins_negative.py` → all 9 single-pin substitutions
  (including substituting the report SHA for the source) REJECTED (exit 0).
- New workflow blob SHA `ff788fe16f596a510920f4b49bb3407eed11236d`.

## Item 2 — SAN/SCT: NO-GO (proof does not exist)

- #222 anchors fingerprints match #223, but are NOT available at the checked SHA
  (not on main, not on candidate — only on the #222 branch).
- Actions OIDC issuer `https://git.aiopslab.online/api/actions` confirmed by live
  discovery, but the workflow/gate pin `https://git.aiopslab.online` (git OAuth
  issuer) — discrepancy.
- No leaf certificate with literal SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main`
  exists; no SCT by a trusted CT key exists.
- Minimal fix enumerated in §31.3 (issuer re-pin, Forgejo SAN issuance, real
  keyless run with SCT, anchor merge to main) — NOT executed (Architect decision,
  identity-change forbidden here).

## Disposition

**NO-GO.** Item 1 (workflow/policy pins) is fully corrected and offline-verified;
item 2 (exact SAN + trusted-CT SCT) remains unproven from available materials, and
the trust anchors are not on the checked SHA. Release readiness is therefore not
established — a separate release decision must not be taken on this candidate until
item 2 is closed by the Architect/Owner. READY_FOR_ARCHITECT_REVIEW.
