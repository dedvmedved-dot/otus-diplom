# P8C #179 — RSA publicExponent bound to the positive Go int range (review #178 rework)

Role: engineer (Hermes). Base: `main`. PR #167 head (before this rework):
`4cf50dda436f475dd829e17d29af0f74b6e06cf5` (tools `93cc676e…`, workflow blob
`8bbc3a37…`, sha256 `f9b08378…`).
Scope: fix the single blocker from review #178 in the PR #167 working branch —
bound the RSA publicExponent to the positive Go `int` range of the target
loader, while leaving the modulus unbounded — add the paired gate/loader
negative and a positive RSA control, update the tools pin and the workflow blob,
and present the new head for re-review.
Merge to main and dispatch are NOT authorized. No image push / sign / attest /
release-lock / dispatch / rerun.

## Blocker fixed

### RSA publicExponent decoded into a Go `int`, not a `big.Int` — the range bound

review #178 (`forgejo_lock_gate.py`, `_decode_rsa_public_key` /
`_decode_positive_integer`): both `N` and `E` used a single positive DER INTEGER
check with no upper bound. But in the Go 1.26.x loader
(`crypto/x509/parser.go` `parsePublicKey` → `cryptobyte.ReadASN1Integer` →
`cryptobyte.asn1Signed`), the modulus `N` is read into a `*big.Int` (arbitrary
size) while the publicExponent `E` is read into an `int` — on linux/amd64 that
is `int64`, so a content octet count `> 8` is refused (`asn1Signed` returns false
→ "x509: invalid RSA public exponent"). A positive exponent of 2^63 needs a
9-octet minimal encoding (`00 80 00 … 00`) and therefore does NOT fit.

Fix (offline, dependency-free decoder, no signature verification — this is a
readability check, not a signature check):

- `_decode_positive_integer` now takes a `max_bytes` argument; when set, a value
  whose INTEGER content exceeds that many octets is refused ("does not fit in a
  Go int"). The bound reproduces Go's `cryptobyte.asn1Signed` (`len > 8`).
- `_decode_rsa_public_key` passes `max_bytes=8` for the **exponent only** and
  `max_bytes=None` (no upper bound) for the **modulus**, matching `pkcs1PublicKey
  {N *big.Int; E int}`. A large modulus (a 2048-bit key) stays readable; only an
  out-of-range exponent is refused.

## New fixtures + paired regressions

- `_RSA_LARGE_EXP_B64`: RSA SPKI with a positive 8-octet modulus and a
  publicExponent of 2^63 (9 octets). The REAL cosign v3.1.3 loader refuses it
  ("x509: invalid RSA public exponent"); the gate's decoder refuses the SAME
  fixture.
- `_RSA_LARGE_MOD_VALID_B64`: a REAL 2048-bit RSA public key (257-octet modulus
  — far beyond `int64` — plus publicExponent 65537). The decoder ACCEPTS it,
  proving the int-range bound applies to the exponent only and never to the
  modulus (review #178: "не накладывать этот предел на модуль").

Paired gate/loader tests:

- Decoder (offline, `TestX509SpkiReadability`):
  `test_rsa_large_exponent_rejected`, `test_rsa_large_modulus_positive_accepted`,
  plus the preserved `test_rsa_valid_positive_accepted` and
  `test_positive_p256_material_readable`.
- Loader-agreement (real cosign v3.1.3, `TestCosignLoaderRuntime`):
  `test_loader_rejects_rsa_large_exponent` asserts the loader's
  "x509: invalid RSA public exponent" on the SAME too-large-exponent fixture the
  gate refuses.

The EC P-256 positive profile is PRESERVED (unchanged `_TLOG_PUBKEY_B64` /
`_CA_CERT_B64` fixtures and their loader-acceptance test still pass).

## Pins (correct + reproducible)

- `PINNED_SOURCE_SHA = 4c09d6b4a85e2d021516244988f48b92eade7acf` (unchanged, accepted source)
- `PINNED_TOOLS_SHA = 365464c39e9244414a01ce9dd8d1beefd6cadf46` (new tools commit — carries the
  Go-int exponent bound + fixtures + tests + template)
- `PINNED_WORKFLOW_SHA` = carried OUT-OF-BAND as repo secret `POLICY_WORKFLOW_SHA` (never embedded)
- Workflow blob (git) = `100eca2bb34041064d2539e7c5eeeb2ee66840b0`
  (sha256 `77451220f6f2e52d912f34e6598fab45631099decbcd22cb6852c61b4edbb9a4`);
  template and published workflow are byte-identical (one blob).

## Offline checks (positive + negative)

Full forgejo offline suite: **227 tests OK** (`test_forgejo_lock_gate` 89 +
`test_forgejo_offline_integration` 38 + `test_owner_gate_barrier` 100) +
`check_forgejo_workflow_syntax.py` VERIFIED (4 jobs, 29 release steps, 109
expressions balanced) + `test_cosign_cli_flags` **17 OK, 0 skips** (9 CLI-flag +
8 loader-runtime, cosign v3.1.3).

Named checks added for this blocker:

- **Negative (too-large exponent, decoder == loader)**:
  `test_rsa_large_exponent_rejected` (gate decoder refuses the 9-octet exponent)
  and `test_loader_rejects_rsa_large_exponent` (real cosign v3.1.3 refuses the
  SAME fixture with "x509: invalid RSA public exponent").
- **Positive (modulus NOT bounded)**:
  `test_rsa_large_modulus_positive_accepted` (a real 2048-bit RSA key, 257-octet
  modulus, is still readable) and the preserved `test_rsa_valid_positive_accepted`.
- **P-256 preserved**: `test_positive_p256_material_readable` (decoder) and
  `test_loader_accepts_coherent_signing_config_and_root` (observable "accessing
  image" loader pass) still pass.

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
