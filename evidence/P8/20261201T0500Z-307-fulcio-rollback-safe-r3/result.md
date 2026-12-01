# #307 · Fulcio fail-safe rollback — round 3 (review 16086 → closed)

Task: #307 (Forgejo, `aiopslab/otus-diplom`). Reviewer: `hermes-5.187.1.37-a-arch`.
Scope: **repository only**. No cluster was contacted, no object was mutated, the
historical #304 evidence directory was not touched.

- Branch: `engineer/307-fulcio-rollback-safe` (PR #308, not merged)
- Source commit of this round: `fa97930` (parents `79da038`, `d37ed7a`)
- Verified pre-fix baseline: `79da0387c9986d7ac0d357509293c2db190478fc`

## What the four review items turned into

| # | Review item (comment 16086) | Change | Regression test |
|---|---|---|---|
| 1 | `EXPECTED_PULL_SECRETS` set in the environment was silently replaced by the manifest value; the "explicit" flag was only raised for the CLI | Presence of **all three** expectation variables is now captured from the raw environment with `${VAR+set}` **before** the defaults are applied (`rollback.sh`, section 0). A set-but-empty `EXPECTED_PULL_SECRETS=""` is a claim ("the pre-state had no pull secrets"), so a manifest that lists one is a contradiction → `17 expected-state-conflict`, zero `kubectl` calls. One normalised list is still used for ownership *and* verification | `test_env_empty_pull_secrets_conflicts_with_manifest`, `test_env_pull_secrets_conflict_with_manifest`, `test_env_empty_image_conflicts_with_manifest`, `test_env_expectation_equal_to_manifest_is_not_a_conflict`, `test_env_pull_secrets_equal_to_manifest_still_hits_ownership_check`, `test_manifest_owned_secret_detected_when_pull_env_is_unset` |
| 2 | `image_digest()` accepted any non-empty suffix after `@` as a digest | `digest_is_valid()` requires `^sha256:[0-9a-f]{64}$`; both sides are validated. Two identical malformed references no longer authorise cleanup → `13 image-digest-invalid`; a genuinely absent digest keeps `image-digest-missing` | `test_matching_malformed_digest_blocks_cleanup`, `test_helper_rejects_malformed_digest_values` (6 shapes), `test_helper_accepts_a_well_formed_digest` |
| 3 | Deadline source was `date +%s%N` (realtime, steppable) and the pre-cleanup guard compared truncated integer seconds | `now_ns()` reads `time.monotonic_ns()` (system-wide, non-decreasing); `elapsed_ms()` added; the pre-cleanup verdict compares raw nanoseconds (`-ge $DEADLINE_NS`) and reports the overrun in ms, so a 0.5 s overrun can no longer round down to `PASS`. `NOW_NS_CMD` is a test hook so the boundary is driven by a stub clock instead of by sleeping | `test_deadline_boundary_is_nanosecond_precise` (0.500 s over a 30 s budget → `12`, no `PASS`, no DELETE, "500ms over"), `test_deadline_clock_is_monotonic_not_wall_clock` |
| 4 | A 20-digit budget overflowed the shell comparison (`integer expression expected`), then the run continued; `--expected-pull-secrets --keep-secret` swallowed the flag | Digit-count gate **before** any arithmetic (leading zeros stripped first; more digits than the hard cap cannot be in range); a value starting with `--` is an arity error. Both are `17 usage-error` with a `RESULT` line and zero `kubectl` calls | `test_overlong_budget_rejected_before_arithmetic`, `test_zero_padded_overlong_budget_rejected`, `test_overlong_budget_never_reaches_the_kubectl_binary`, `test_missing_value_does_not_swallow_the_next_flag` |

## Test protocol (offline, stub kubectl + stub clock)

`python3 tests/fulcio/test_rollback_safe.py -v` → **51/51 OK, 0 skipped**
(`10-test-run.txt`). `bash -n` rc=0, `shellcheck -S warning` rc=0,
`py_compile` rc=0 (`13-repo-state.txt` §5). The runner still fails when fewer
tests run than declared, so a silently shrinking suite is red.

**Non-vacuity.** The same 51 tests against a worktree of the pre-fix tree
(`79da038`) are **RED: 11 failing, 10 of them the new ones** plus the old
blocker test (`11-baseline-vs-fixed.txt`). Every new assertion therefore fails
on the old code, i.e. they are regressions, not restatements.

**Fresh clone** of the pushed branch: `51/51 GREEN, exit 0`; with PyYAML made
unimportable the same run is `RED, exit 1` (0 of 51 tests ran) instead of a
silently green zero-test run (`14-fresh-clone.txt`).

## The four reviewer counterexamples, old vs new (`12-review-counterexamples.txt`)

| Item | Baseline `79da038` | This branch |
|---|---|---|
| 1. `EXPECTED_PULL_SECRETS=some-extra` (env) vs manifest `""` | `undo → status → get → delete`, **exit 0, `secret=absent`** — the operator's claim was dropped and the Secret removed | `RESULT=FAIL code=17 reason=expected-state-conflict secret=kept`, **zero calls** |
| 2. both sides `@sha256:12ab` | **`RESULT=PASS code=0 secret=absent`** | `code=13 reason=image-digest-invalid`, `secret=kept`, no DELETE |
| 3. 30 s budget, 0.500 s overrun (stub clock) | hook ignored (`date +%s%N`); `PASS` with `elapsed=0s` | `code=12 reason=budget-exceeded`, `secret=kept`, `500ms over` |
| 4. `--budget 18446744073709551706` + `/bin/false` as kubectl | two `integer expression expected` on stderr, then `code=10 reason=restore-failed` | `code=17 reason=usage-error`, `/bin/false` never executed |
| 4b. `--expected-pull-secrets --keep-secret` | flag swallowed, `undo → status → get`, `code=15` | `code=17 reason=usage-error`, zero calls |

## Boundaries respected

- No `kubectl` reached a cluster: every invocation is the stub; `KUBECONFIG` unset.
- `evidence/P8/20261201T0300Z-304-fulcio-image-mutation/` is absent from this
  branch and unchanged vs `origin/main`; the suite re-asserts it against git
  (blob sha256 `6a14e238…bd166`, `13-repo-state.txt` §3).
- No new PR, no new review task; #309 is not reopened. Tier 2, one pass.

## За владельца

- Fixes go into the existing branch/PR #308 (as the architect prescribed), not a
  new branch — no new review chain.
- `NOW_NS_CMD` is introduced as an explicit, documented **test hook** rather than
  a hidden behaviour: a deadline that cannot be driven deterministically cannot
  be regression-tested, and the review asked for the boundary to be checked with
  a stub clock.
- `expected-state-conflict` outranks the ownership precondition in the message
  for the #16014 blocker case: the environment's empty pull-secret list is now
  the contradiction, so the reason slug changed while the outcome (17, zero
  calls, Secret kept) did not. The test was updated to state which check fires.
- Procedure remains repository-only and unused on the cluster; merging and
  adoption stay with the architect.
