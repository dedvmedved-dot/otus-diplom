# P8C #177 — X.509/SPKI readability + explicit JSON null (review #176 rework)

Role: engineer (Hermes). Base: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.
PR #167 head (before this rework): `9c480a8be16f8c41a52244aa6c251eacad6a11ba`
(tools `c75f6811dfd51dc976bf70be6511022ee5b69d3f`, workflow blob
`46328e11dedf32838888c23f1b49b3aa0858014f`, sha256
`a0222994291d8d1f0fbc70c8a62411ff087755cca72f58469dba4c7b18634de4`).
Scope: fix the two blockers from review #176 in the PR #167 working branch; add
negative offline tests per blocker; update the tools pin and the workflow blob;
present the new head for re-review.
Merge to main and dispatch are NOT authorized. No image push / sign / attest /
release-lock / dispatch / rerun.

## Blockers fixed

### 1. Readability decoder now reproduces the Go loader, not just "end of outer SEQUENCE"

review #176 blocker 1 (`forgejo_lock_gate.py:744–752, 784–789, 844–857`,
`640–653, 688–693`): the parser reached the end of the outer SEQUENCE but was
not equivalent to `x509.ParseCertificate` / `x509.ParsePKIXPublicKey`. Fixed in
the same offline, dependency-free decoder:

- **Inner and outer AlgorithmIdentifier are now compared.** Go requires the
  tbsCertificate `signature` AlgorithmIdentifier and the outer
  `signatureAlgorithm` to be byte-identical (`bytes.Equal`; error "inner and
  outer signature algorithm identifiers don't match"). The previous code parsed
  each separately and never compared them. The outer parse now refuses a
  mismatch (`sa_body != sig_body`).
- **Validity is DECODED as time, not tag-checked.** `_parse_validity` now runs
  `_decode_asn1_time` on both `notBefore`/`notAfter`: a strict UTCTime /
  GeneralizedTime grammar (fixed width, numeric fields, in-range month/day/hour/
  min/sec with leap-year day-of-month, "Z" or a non-zero +/-hhmm offset), matching
  Go `time.Parse` + round-trip. A cert with an invalid calendar value (e.g. month
  13) is refused ("x509: malformed UTCTime"), which the old tag+non-empty check
  accepted.
- **RSA SPKI requires the NULL parameters AND strictly-positive INTEGERs.** The
  RSA branch now requires the rsaEncryption parameters to be exactly the NULL
  (`params == 05 00`, matching Go's `bytes.Equal(params.FullBytes, asn1.NullBytes)`),
  so an ABSENT NULL is refused ("x509: RSA key missing NULL parameters"). A new
  `_decode_positive_integer` helper reproduces Go's `ReadASN1Integer` + `Sign()>0`
  for BOTH the modulus and the exponent: non-empty, minimally-encoded, non-negative
  AND non-zero (strictly positive). A zero modulus / zero exponent is refused
  ("RSA modulus/public exponent is not a positive number").

The decoder is the same offline, dependency-free module the workflow and the
harness import (no crypto-signature verification — that is neither a substitute
for nor required by the readability check). **Refusal agreement is proven
against the REAL loader**: each negative fixture below is rejected by the actual
cosign v3.1.3 loader with the quoted Go error, and the gate's decoder returns the
same accept/refuse verdict.

### 2. Explicit JSON `null` is a PRESENT wrong-typed value, not absence

review #176 blocker 2 (`forgejo_lock_gate.py:920, 926, 986`): the checks guarded
on `is not None`, so an explicit JSON `null` was treated as field absence and
skipped the type check in all four fields (`tsaUrls`, `tsaConfig` of the signing
config; `ctlogs`, `timestampAuthorities` of the trusted root). Fix: the guard is
now membership only (`"field" in obj`), so a PRESENT field always runs its type
check — `null` is not a list/object and is refused as wrong-type. Field ABSENCE
and a valid EMPTY value (`[]` / `{}`) remain accepted (the canonical "no
additional service" shape).

## Pins (correct + reproducible)

- `PINNED_SOURCE_SHA = 4c09d6b4a85e2d021516244988f48b92eade7acf` (unchanged, accepted source)
- `PINNED_TOOLS_SHA = 93cc676e967b4f89def9e7285b7749d9a95b0fa7` (new tools commit — carries the
  loader-agreement decoder + fixtures + tests + template)
- `PINNED_WORKFLOW_SHA` = carried OUT-OF-BAND as repo secret `POLICY_WORKFLOW_SHA` (never embedded)
- Workflow blob (git) = `8bbc3a3795f7d29c763c397d36e65b890273ad73`
  (sha256 `f9b08378d187cd0ddcc01a57259ed77444379f0de288743a2a947319ad8cbcdf`);
  template and published workflow are byte-identical (one blob).

## Offline checks (positive + negative)

Full forgejo offline suite: **225 tests OK** (`test_forgejo_lock_gate` 89 +
`test_forgejo_offline_integration` 38 + `test_owner_gate_barrier` 98) +
`check_forgejo_workflow_syntax.py` VERIFIED (4 jobs, 29 release steps, 109
expressions balanced) + `test_cosign_cli_flags` **16 OK, 0 skips** (9 CLI-flag +
7 loader-runtime, cosign v3.1.3).

Named negative/positive checks added per blocker:

- **Blocker 1 (decoder == loader)** — decoder-level (`TestX509SpkiReadability`):
  `test_mismatched_algorithm_identifiers_rejected`,
  `test_malformed_validity_time_rejected`, `test_rsa_missing_null_rejected`,
  `test_rsa_zero_modulus_rejected`, `test_rsa_zero_exponent_rejected`,
  `test_rsa_valid_positive_accepted`, `test_positive_p256_material_readable`.
  Gate-level (full path): `test_mismatched_signature_algorithm_certificate_rejected`,
  `test_malformed_validity_certificate_rejected`,
  `test_rsa_tlog_key_missing_null_rejected`.
  Loader-agreement (real cosign v3.1.3):
  `test_loader_rejects_mismatched_signature_algorithm` ("inner and outer …
  don't match"), `test_loader_rejects_malformed_validity_time` ("malformed
  UTCTime"), `test_loader_rejects_rsa_key_missing_null` ("RSA key missing NULL
  parameters"). The gate refuses the SAME fixtures the loader refuses.
- **Blocker 2 (null vs absence vs empty)**:
  `test_signing_config_tsa_urls_null_rejected`,
  `test_signing_config_tsa_config_null_rejected`,
  `test_trusted_root_ctlogs_null_rejected`,
  `test_trusted_root_timestamp_authorities_null_rejected`,
  `test_optional_service_absent_and_empty_accepted`.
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
  absent, foreign, unreadable, wrong-typed (incl. null), or carry an unapproved
  additional service.

Raw transcript: `offline-forgejo-suite.txt` (same directory).
Runner: `run-forgejo-suite.sh` (same directory).

PR head SHA: reported externally in the review issue (this file predates its own commit).
