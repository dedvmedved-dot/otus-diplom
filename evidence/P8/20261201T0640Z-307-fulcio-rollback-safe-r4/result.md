# #307 · Fulcio fail-safe rollback — round 4 (review #312, items 1 and 2)

Task: #314 (`aiopslab/otus-diplom`), order `docs/orders/313-fulcio.md`.
Review that defined the scope: PR #308 review #204 (`#pullreview-204`, review #312).
Scope: **repository only.** No cluster was contacted, nothing was mutated, the
historical #304 evidence directory was not touched, no new PR/review was opened,
#308 was not merged, the rollback procedure was not applied.

- Branch: `engineer/307-fulcio-rollback-safe` (existing PR #308, still open)
- Start HEAD of this round: `60f7f074c24008673cec64b6eafa308327714e86`
- Source commit of this round: `0cda026a91b4537fce36edb2f2f68092a0b1aba0`
- Baseline used for the RED proof: a worktree of `60f7f074` (the start HEAD)

## The two review items

| # | Review item (#312) | Change | Regression test |
|---|---|---|---|
| 1 | `rollback.sh:198` — the argv loop assigned `EXPECTED_IMAGE`/`EXPECTED_TEMPLATE_SHA256`/`EXPECTED_PULL_SECRETS` straight into the variables that the manifest cross-check reads, so a `--expected-*` flag **overwrote** an explicitly set environment value before the comparison. `EXPECTED_IMAGE=""` in the environment plus `--expected-image <manifest image>` yielded `rc=0 secret=absent` and a real `delete secret fulcio-registry-pull` | The raw environment **values** (not only their presence) are captured before the argv loop into `ENV_EXPECTED_*`, and the CLI keeps its own `CLI_EXPECTED_*`/`CLI_*_SET`. With `--pre-manifest`, all three expectations are now cross-checked **per source, independently, environment first** (`17 expected-state-conflict`, `secret=kept`, zero `kubectl` calls). Two contradicting explicit claims are refused as well, manifest or not | `test_cli_flag_cannot_hide_env_image_conflict_with_manifest`, `…_template_sha_…`, `…_pull_secrets_…`, `test_env_and_cli_agreeing_with_manifest_is_not_a_conflict` (non-vacuity), `test_env_and_cli_contradicting_without_manifest_is_refused` |
| 2 | `fulcio_rollback_state.py:126` — `DIGEST_RE = ^sha256:[0-9a-f]{64}$` with `.match()` accepts the digest followed by one trailing LF, because `$` also matches just before a final `\n`. Expected and read-back image both with that LF (template sha256 recomputed) compared equal **and** digest-valid → `rc=0 secret=absent`, DELETE sent, no `--pre-manifest` needed | The pattern is anchored only by `fullmatch`: the whole suffix must be exactly `sha256:<64 lowercase hex>`. Any trailing byte (LF, CRLF, second LF) is `image-digest-invalid` → caller exit `13`, Secret kept, no DELETE | `test_trailing_newline_in_digest_from_cli_blocks_cleanup`, `test_trailing_newline_in_digest_from_environment_blocks_cleanup`, `test_helper_rejects_digest_with_trailing_newline` (LF, CRLF, double LF) |

Nothing else in the contract changed: code 17 stays "usage/precondition, no
`kubectl` call", code 13 stays "image/digest mismatch, Secret kept", the
ownership precondition, the budget accounting and the exit-code table are
untouched.

## Test protocol (offline, stub `kubectl`)

- `python3 tests/fulcio/test_rollback_safe.py -v` on the fixed source
  (`0cda026`, PyYAML 6.0.1 present): **59/59 OK, 0 skipped, exit 0**
  (`10-test-run.txt`). The runner fails when fewer tests than the declared
  `EXPECTED_MIN_TESTS` (now 59) actually run and when anything is skipped, so a
  quietly shrinking or skipping suite is RED.
- **RED proof on the start HEAD.** The same test file (only `ops/` differs) run
  against a worktree of `60f7f074`: **7 of the 8 new tests fail**, all 51
  pre-existing ones still pass (`11-baseline-vs-fixed.txt`). The eighth new test
  is the deliberate non-vacuity control — it asserts that stating the same
  expectations on both channels still succeeds, and it must pass on both trees.
  Concrete baseline failures: `0 != 17` (items 1, 1b), `0 != 13` (item 2 on both
  channels), `13 != 17` (env-vs-CLI contradiction, where the CLI value used to
  win), `4 != 3` (helper level, trailing LF).
- **Structural gates**: `bash -n` rc=0, `shellcheck -S warning` rc=0,
  `py_compile` rc=0 for both Python files (`13-repo-state.txt` §4).
- **Fresh clone** of the pushed branch: `59/59 GREEN, 0 skipped, exit 0`; with
  PyYAML made unimportable the same run is `RED, exit 1` (0 tests ran) instead of
  a silently green zero-test run (`14-fresh-clone.txt`).
- Historical `#304` evidence: `git diff main...HEAD -- <that dir>` is empty with
  rc=0, `git ls-tree -r --name-only HEAD -- <that dir>` is empty, and the
  historical blob at `e7d7a14b` still hashes to
  `6a14e238b4555a4f5a9669102255e940731876667ddfebd2efe049d02fcbd166`
  (`13-repo-state.txt` §5). The #304 file is not present at `HEAD` at all, so
  this branch cannot have rewritten it.

## The two reviewer counterexamples, old vs new (`12-review-counterexamples.txt`)

| Case | Start HEAD `60f7f07` | This change |
|---|---|---|
| `EXPECTED_IMAGE=''` (env) + `--expected-image <fixture image>` + `--pre-manifest <fixture>` | `undo → status → get → delete`, **exit 0, `secret=absent`** | `RESULT=FAIL code=17 reason=expected-state-conflict secret=kept`, **zero calls** |
| `EXPECTED_TEMPLATE_SHA256=''` (env) + `--expected-template-sha256 <manifest sha>` + `--pre-manifest` | `undo → status → get → delete`, **exit 0, `secret=absent`** | `17 expected-state-conflict secret=kept`, zero calls |
| `EXPECTED_PULL_SECRETS=''` (env) + `--expected-pull-secrets <manifest list>` + a manifest that references the Secret | `17 precondition-error` — the environment claim was dropped and the conflict with the manifest was never reported | `17 expected-state-conflict secret=kept`, zero calls |
| valid digest + one trailing LF in the expected and the read-back image (flag), no `--pre-manifest` | `undo → status → get → delete`, **exit 0, `secret=absent`** | `13 image-digest-invalid secret=kept`, calls `undo, status, get`, **no DELETE** |
| same trailing LF supplied through the environment | `undo → status → get → delete`, **exit 0, `secret=absent`** | `13 image-digest-invalid secret=kept`, **no DELETE** |

## What this round did NOT do

- No new PR, no new review chain: the fix is two commits on the existing branch
  (source `0cda026`, then this evidence commit). PR #308 stays open, unmerged.
- The rollback procedure was not applied, no `kubectl` was run against a cluster,
  the Secret was not deleted anywhere.
- `evidence/P8/20261201T0300Z-304-fulcio-image-mutation/**` and every earlier
  `evidence/P8/…-307-…` directory are unchanged; this round adds a new directory
  only.

## За владельца

- Порог строгости выбран в пользу fail-safe: **оба** явных источника (окружение
  и CLI) сверяются с манифестом независимо, а два противоречащих друг другу
  явных утверждения отклоняются кодом 17 даже без манифеста. Это закрывает весь
  класс «один канал прячет другой», а не только воспроизведённый случай.
- Форма digest зафиксирована строго как `fullmatch` по `sha256:<64 hex>`: любые
  завершающие байты (LF/CRLF) считаются `image-digest-invalid`, а не «отсутствием
  digest» — сохранён отдельный код причины.
- Причина отказа для pull-secrets в этом сценарии меняется с `precondition-error`
  на `expected-state-conflict` (оба — 17, оба без вызовов kubectl): конфликт
  утверждений точнее описывает ситуацию, чем проверка владения.
- Историческое evidence #304 не трогалось и не переписывалось; новый PR и новое
  ревью не открывались, #308 не сливался, откат не применялся.
- Роли не присваиваются: этот отчёт фиксирует факты, исполнение и протокол, а не
  вердикт ревью.
