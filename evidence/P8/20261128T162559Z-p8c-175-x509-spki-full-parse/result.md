# P8C #175 — full offline X.509/SPKI parse + per-chain refusal before push (review #174 rework)

Role: engineer (Hermes). Base: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.
PR #167 head (before this rework): `ce1b6e941aadcbb57c6cb553dd2aecfb1d3cb31e`
(tools `c4eee31a561b021abea31eb1f09e7f84d6fbd8bd`, workflow blob
`afe900c90642f16e87726d4e2e2604bfc5d36164`).
Scope: fix the three blockers from review #174 in the PR #167 working branch; add
negative offline tests per blocker; update the tools pin and the workflow blob;
present the new head for re-review.
Merge to main and dispatch are NOT authorized. No image push / sign / attest /
release-lock / dispatch / rerun.

## Blockers fixed

### 1. Skeleton tag check → full X.509 / SPKI parse (algorithm + key content + outer signature)
review #174 item 1: `_is_readable_x509_certificate` / `_is_readable_public_key`
only checked outer DER tags — the certificate was not parsed to the end (the
outer signatureAlgorithm / signatureValue were never read) and the algorithm and
key content were not decoded. That was a form check, not readability; the SHA
fixed the transmitted bytes but did not close the gap between the gate and the
loader. Fix (pure Python, no network, no extra deps, in `forgejo_lock_gate.py`):

- a strict DER TLV reader (definite lengths, minimal length encoding) + a real
  OBJECT IDENTIFIER decoder;
- `_is_readable_x509_certificate` now reproduces the Go `x509.ParseCertificate`
  parse to the END: outer SEQUENCE = exactly tbsCertificate + signatureAlgorithm
  + signatureValue; tbsCertificate fully parsed (optional [0] version / serial /
  inner signature AlgorithmIdentifier / issuer / validity / subject / SPKI /
  optional [3] extensions); the outer signatureAlgorithm is decoded and the
  signatureValue is a non-empty BIT STRING. A certificate missing its outer
  signature fields (the exact skeleton the old tag check accepted) is refused.
- `_is_readable_public_key` now reproduces `x509.ParsePKIXPublicKey`:
  AlgorithmIdentifier OID + parameters AND the decoded subjectPublicKey BIT
  STRING content — EC named curve (P-224/256/384/521) with an ON-CURVE point
  (the Go `elliptic.Unmarshal` check), RSA (NULL params + modulus/exponent), or
  Ed25519 (32 bytes, no params). Unknown algorithms are refused fail-closed.

### 2. Every passed chain must be usable (not "at least one")
review #174 item 2: `_validate_trusted_root` used a `usable_ca` flag ("at least
one readable chain"), so an empty or unreadable NEIGHBORING chain of the same
origin did not negate success. Fix: the CA loop now fails the WHOLE root on ANY
malformed CA entry, non-object `certChain`, empty `certificates`, or any
certificate `rawBytes` that is not a fully-readable X.509 certificate —
regardless of its neighbours or order.

### 3. Wrong-typed fields are refused before policy
review #174 item 3: the `tsaUrls` / `tsaConfig` (signing config) and `ctlogs` /
`timestampAuthorities` (trusted root) checks depended on the field's type, so a
wrong-typed field (e.g. a bare URL string instead of a list) was silently
accepted. Fix: for every PRESENT field the TYPE is checked first (list / object),
and only then the "unapproved additional service" policy applies.

## Pins (correct + reproducible)

- `PINNED_SOURCE_SHA = 4c09d6b4a85e2d021516244988f48b92eade7acf` (unchanged, accepted source)
- `PINNED_TOOLS_SHA = c75f6811dfd51dc976bf70be6511022ee5b69d3f` (new tools commit — carries the
  full-parse gate + fixtures + tests + template)
- `PINNED_WORKFLOW_SHA` = carried OUT-OF-BAND as repo secret `POLICY_WORKFLOW_SHA` (never embedded)
- Workflow blob (git) = `46328e11dedf32838888c23f1b49b3aa0858014f`
  (sha256 `a0222994291d8d1f0fbc70c8a62411ff087755cca72f58469dba4c7b18634de4`);
  template and published workflow are byte-identical (one blob).

## Offline checks (positive + negative)

Full forgejo offline suite: **210 tests OK** (`test_forgejo_lock_gate` 89 +
`test_forgejo_offline_integration` 38 + `test_owner_gate_barrier` 83) +
`check_forgejo_workflow_syntax.py` VERIFIED (4 jobs, 29 release steps, 109
expressions balanced) + `test_cosign_cli_flags` **13 OK, 0 skips** (9 CLI-flag +
4 loader-runtime, cosign v3.1.3).

Named negative/positive checks added per blocker:
- **Blocker 1 (full parse, partial DER refused)**: gate tests
  `test_partially_readable_certificate_rejected` (tbs skeleton, outer signature
  MISSING), `test_partially_readable_public_key_rejected` (id-ecPublicKey OID,
  curve parameters MISSING), `test_off_curve_public_key_rejected` (full EC P-256
  algorithm + curve, OFF-CURVE point). All three were ACCEPTED by the previous
  tag-only check and are refused by the full parser.
- **Blocker 2 (every chain)**: `test_mixed_chain_readable_then_unreadable_rejected`
  and `test_mixed_chain_unreadable_then_readable_rejected` (both orders).
- **Blocker 3 (wrong types)**: `test_signing_config_tsa_urls_wrong_type_rejected`,
  `test_signing_config_tsa_config_wrong_type_rejected`,
  `test_trusted_root_ctlogs_wrong_type_rejected`,
  `test_trusted_root_timestamp_authorities_wrong_type_rejected`.
- Positive EC P-256 fixture and the policy/loader split are PRESERVED:
  `test_valid_private_trust_config` (gate) and
  `test_loader_accepts_coherent_signing_config_and_root` (observable "accessing
  image" loader pass with the real cosign v3.1.3) still pass; the origin-policy
  half stays in the gate (`test_owner_gate_barrier.py`) and the loader-compat
  half in `test_cosign_cli_flags.py`.

## Boundaries honoured

- No merge to main, no dispatch/rerun, no image push, no sign/attest, no lock write.
- `admission → test → preflight → release` preserved; operational admission barrier
  NOT marked complete.
- Private Fulcio/Rekor/TUF NOT assumed deployed; `oidc_trust_confirmed` stays false
  and the workflow refuses fail-closed before push when the private materials are
  absent, foreign, unreadable, wrong-typed, or carry an unapproved additional service.

Raw transcript: `offline-forgejo-suite.txt` (same directory).
Runner: `run-forgejo-suite.sh` (same directory).

PR head SHA: reported externally in the review issue (this file predates its own commit).
