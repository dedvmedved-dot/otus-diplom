# Fulcio rollback — fail-safe procedure (task #307)

`rollback.sh` is the corrected rollback procedure for the Fulcio Deployment in
`pak-portal` (`ns/sigstore`, `deployment/fulcio`). It is repository-only
material: it has never been executed against the cluster, and it changes no
cluster state by itself.

## Why a new file instead of fixing the old one

`evidence/P8/20261201T0300Z-304-fulcio-image-mutation/rollback.sh` is
historical evidence of order #304 and is left byte-identical (the suite in
`tests/fulcio/test_rollback_safe.py` asserts this against `git`). It had two
defects, both reported in #306/#307:

| # | Defect | Consequence |
|---|--------|-------------|
| D1 | `delete secret fulcio-registry-pull` ran unconditionally, after the wait | Secret removed even when the restore failed or the rollout never completed — pods of the new image can no longer pull |
| D2 | last statement was `echo`; `RS=$?` was captured but never used as the exit status | script always exited `0`; `apply ... \| echo` also swallowed apply errors |

## What the corrected procedure guarantees

1. **The pre-mutation manifest is the source of truth.** With `--pre-manifest`
   all three expectations — image incl. digest, canonical pod-template sha256,
   `imagePullSecrets` — are always derived from it, every explicitly provided
   expectation must agree with it, and any contradiction is refused with code 17
   *before the first `kubectl` call*. One normalised (sorted, de-duplicated)
   pull-secret list is used both for the ownership precondition and for
   verification.
   "Explicitly provided" means the CLI flag **or the environment variable**, and
   it includes an explicitly empty value: `EXPECTED_PULL_SECRETS=""` states "the
   pre-state had no pull secrets", so a manifest that lists one is a
   contradiction, not a default to be overwritten (`reason=expected-state-conflict`).
   Both sources are cross-checked **independently and before the CLI can touch
   them**: a `--expected-*` flag that agrees with the manifest does not excuse a
   contradicting environment variable, and two contradicting explicit claims are
   refused too — otherwise `EXPECTED_IMAGE="" --expected-image <manifest image>`
   would hide the contradiction and authorise the Secret deletion.
2. **Secret is removed only after a verified success.** Verification compares
   the read-back Deployment against those expectations: exact image string
   **and** a digest that is present on both sides, equal, and in the documented
   `sha256:<64 lowercase hex>` form — matched with `fullmatch`, so a stray
   trailing newline is not "the documented form" — canonical pod-template
   sha256, and the pull-secret list. A matching *tag-only* reference carries no
   digest, and two matching *malformed* references (including one with a
   trailing LF) prove just as little, so neither ever authorises cleanup
   (`code=13 reason=image-digest-missing` / `reason=image-digest-invalid`).
3. **Ownership is checked before anything runs.** If the pre-mutation
   `imagePullSecrets` reference the Secret, the procedure refuses (code 17):
   that Secret was not created by order #304 and removing it would break pulls.
4. **Every failure keeps the Secret and exits non-zero** — restore error,
   `rollout status` error, unreadable/unparsable state, image/digest mismatch,
   template mismatch, `imagePullSecrets` drift, budget exceeded.
5. **One wait budget, hard-capped below 2 minutes.** Default `--budget 90`,
   accepted decimal range `1..119`; `120` is rejected before any `kubectl`
   call. The deadline runs on `CLOCK_MONOTONIC` in nanoseconds (never on
   `date +%s%N`, which NTP can step): every call is charged against it, the
   outer `timeout`'s SIGKILL grace is reserved *inside* the deadline (so the
   choice of `119` cannot stretch to ~121 s), the final verdict is compared in
   nanoseconds so a sub-second overrun cannot round down to `PASS`, and
   exhaustion is signalled as `RESULT=FAIL code=12 reason=budget-exceeded`. A
   budget so small that the grace cannot be paid for (2 s) fails closed without
   calling `kubectl` at all.
6. **The DELETE is never issued unaffordable and never reported falsely.** If
   fewer than 4 s of the budget remain after verification, the Secret is kept
   and the run ends with code 12. If the DELETE was actually sent but its
   outcome could not be confirmed (timeout, error reply), the Secret state is
   reported as `unknown`, not as `kept` (`code=12` for a timeout, `code=20`
   for an error reply).
7. **No return code is masked.** Every `kubectl` rc is captured explicitly
   (no `|| echo`), logged with the phase label, and the script's exit status
   *is* the outcome. `RESULT=FAIL code=N reason=<slug> secret=<state>` is the
   machine-readable last line on every failure; `RESULT=PASS code=0
   secret=<state> …` on success.
8. **argv is validated before any computation.** Missing option values (a
   missing value never swallows the following flag: `--expected-pull-secrets
   --keep-secret` is an arity error), non-decimal budgets, budgets whose
   leading-zero-stripped digit count cannot fit `1..119` (checked *before* any
   arithmetic, so a 20-digit value cannot overflow `$((...))`), out-of-range
   budgets (including `090`, normalised as decimal rather than read as an
   invalid octal), unknown arguments and empty values all fail with code 17, a
   `RESULT` line and zero `kubectl` calls.

## Usage

Derive the three expectations from the saved pre-mutation manifest (the same
canonicalization is used on both sides, so no hand-computed hashes):

```bash
python3 ops/fulcio/fulcio_rollback_state.py expected \
  --manifest evidence/P8/20261201T0300Z-304-fulcio-image-mutation/fulcio-deploy-pre.yaml
```

Run the rollback (operator host with `KUBECONFIG` already exported; order #304
used `KUBECONFIG=/etc/kubernetes/admin.conf`, this script does not override it):

```bash
KUBECONFIG=/etc/kubernetes/admin.conf ops/fulcio/rollback.sh \
  --pre-manifest /root/299-mut/fulcio-deploy-pre.yaml \
  --budget 90
```

Explicit expectations are also accepted — but if `--pre-manifest` is also
given, they must agree with it, otherwise the run is refused:

```bash
ops/fulcio/rollback.sh \
  --kubectl ./stub-kubectl \
  --expected-image 'ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6…809f' \
  --expected-template-sha256 11b9…41d9 \
  --budget 30
```

`--keep-secret` skips step 6 on success (useful when the Secret must stay for
subsequent pulls); the deployment state is still verified and the selected
budget is still enforced.

## Exit codes

| Code | Meaning | Secret |
|------|---------|--------|
| 0 | restored + verified | absent (or kept/kept-by-flag) |
| 10 | restore failed (`rollout undo` and pre-manifest apply both failed) | kept |
| 11 | rollout did not complete (`rollout status` rc≠0) | kept |
| 12 | wait budget exceeded (< 120 s hard cap) | kept, or `unknown` if a DELETE had already been sent |
| 13 | image string/digest differs from pre-state, or no digest in the documented `sha256:<64 hex>` form to prove it | kept |
| 14 | pod template differs from pre-state | kept |
| 15 | state unreadable/unparsable (outcome unknown) | kept |
| 16 | `imagePullSecrets` differ from pre-state | kept |
| 17 | usage/precondition error (no `kubectl` call made; includes contradictions between `--pre-manifest` and `--expected-*`, and a pre-state that already references the Secret) | kept |
| 20 | restored + verified, Secret deletion failed | `unknown` |

Secret states in `RESULT`: `kept`, `kept-by-flag`, `absent`, `unknown`
(`unknown` = a DELETE was sent but not confirmed; check
`kubectl -n <ns> get secret <name>` before re-running).

## Requirements

`bash` 4+, coreutils (`date` only for log timestamps, `timeout`), `python3`
(source of the monotonic deadline clock and of the state helper), and —
whenever `--pre-manifest` is used — `PyYAML`, because the manifest is both the
apply fallback and the source of truth for the expectation cross-check. Without
PyYAML the procedure fails closed with code 17 before any `kubectl` call.

`NOW_NS_CMD` is a test hook, not an operational knob: it replaces the
`time.monotonic_ns()` reader so the offline suite can drive the deadline
boundary deterministically. Leaving it unset is the normal case.

## Offline verification

```bash
python3 tests/fulcio/test_rollback_safe.py -v
```

The suite drives `rollback.sh` with a stub `kubectl` (no cluster, no
mutations) and — for the deadline boundary — a stub `NOW_NS_CMD` clock: success,
every error code above, budget/grace accounting, delete-state reporting, argv
validation, manifest/expectation contradictions (CLI *and* environment
presence, checked independently — an agreeing flag never hides a contradicting
environment variable), digest-format rejection (including a digest followed by a
trailing LF), monotonic-clock/sub-second deadline
precision, ordering (delete strictly after verification), `--timeout` slicing,
and the guarantee that the #304 evidence file is untouched. It is deliberately
not *vacuously* green: a missing PyYAML is an error rather than a skip, and the
runner fails when fewer tests than declared actually ran or when any test was
skipped. All of these tests were confirmed to FAIL against the pre-fix tree
(`79da0387`), so they are regressions rather than restatements.

Evidence of the last offline run: `evidence/P8/20261201T0500Z-307-fulcio-rollback-safe-r3/`
(`10-test-run.txt`, `11-baseline-vs-fixed.txt`, `12-review-counterexamples.txt`,
`13-repo-state.txt`, `14-fresh-clone.txt`, `harness/repro_307_r3.py`,
`result.md`).

## Known limitations

- The canonicalization treats `null` and a missing key as equivalent, and
  ignores server-side churn outside `spec.template` (revision annotations are
  not compared). Anything inside `spec.template` is compared exactly.
- `rollout undo` with no previous revision falls back to `apply -f
  <pre-manifest>`; a saved manifest that contains `metadata.uid`/
  `resourceVersion` can be rejected by the API server, in which case the
  procedure fails closed (code 10) and keeps the Secret.
- Cleanup is refused (code 12, Secret kept) when less than 4 s of the budget
  remain after verification: the DELETE runs on the same deadline, so the
  operator should re-run with `--keep-secret` or a larger budget.
- `--budget 1`/`2` is accepted by the contract but cannot pay for the 2 s
  kill grace, so such a run stops with code 12 and zero `kubectl` calls.
- The procedure does not touch certificates, CT, `trust-anchors`, Portal or CA
  material; it is limited to the Deployment and the pull Secret of order #304.
