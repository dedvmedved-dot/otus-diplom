# #307 — fail-safe Fulcio rollback: rework after the architect's request-changes on PR #308

Repository-only work. No cluster was addressed, no object was mutated, no
secret material was read. `kubectl` is a stub in every run below
(`harness/stub-kubectl.py`), which only records `argv` and replays canned
output.

- Task: #307 (запрос изменений — [comment 16014](https://git.aiopslab.online/aiopslab/otus-diplom/issues/307#issuecomment-16014), повтор — [comment 16034](https://git.aiopslab.online/aiopslab/otus-diplom/issues/307#issuecomment-16034))
- PR under rework: #308, branch `engineer/307-fulcio-rollback-safe`
- Head before rework: `042906e8b9fe11d1ec2954ec31b541b1553190f7`
- Head after rework: `d37ed7a3cb0ab6be008bbea681232d4edbb6f508`
- Merge-base with `main`: `03a2af14027019803374bc4ed885af0fac8f29ee`

## За владельца

- Способ: правки внесены в существующую ветку/PR #308 (как предписал архитектор), без новой цепочки ревью и без переоткрытия #309; историческое evidence #304 не переписывается, новый отчёт лежит отдельным каталогом.
- Способ проверки: 36 офлайн-тестов с подставным `kubectl` + два воспроизводимых harness-скрипта (блокер old-vs-new, матрица сценариев) вместо ручных прогонов «на глаз».
- Контракт бюджета: 2 с grace закладываются внутрь дедлайна; DELETE выпускается только при ≥4 с остатка, иначе `code=12` + `secret=kept`; после фактически отправленного DELETE состояние `unknown`.
- Дайджест обязателен: tag-only ссылка никогда не разрешает cleanup.
- Новая задача-ревью архитектору не создавалась: архитектор прямо запретил новый проход (`#309 не переоткрывать, нового ревью не заводить`), а директива запрещает новые ревью-цепочки. Итог опубликован в #307 с SHA и протоколом.

## Пункты запроса изменений → что сделано → где доказательство

### 1. Блокер: manifest и явные ожидания не согласовывались

Было: при переданных `--expected-image`/`--expected-template-sha256` вывод
ожиданий из `--pre-manifest` пропускался целиком, поэтому список
`imagePullSecrets` из манифеста не проверялся, проверка владения не срабатывала,
и Secret удалялся.

Стало (`ops/fulcio/rollback.sh`, блок «expectations: manifest is the source of
truth»): при наличии `--pre-manifest` из него **всегда** извлекаются все три
ожидания; явные `--expected-*` сверяются с манифестом и при расхождении дают
`RESULT=FAIL code=17 reason=expected-state-conflict secret=kept` до первого
вызова `kubectl`. Список pull-secret'ов приводится к одному нормализованному
виду (`norm_pull`: сортировка, дедупликация, без пустых) и используется и для
проверки владения, и для `verify`.

Доказательство: `11-blocker-repro.txt` — тот же контрпример, что в ревью
(манифест ссылается на `fulcio-registry-pull`, image/sha переданы явно,
read-back отличается отсутствием ссылки):

| процедура | вызовы kubectl | итог |
|---|---|---|
| старая (`042906e`) | `undo → status → get → delete` | `RESULT=PASS … secret=absent`, exit 0 — Secret уничтожен |
| новая (`d37ed7a`) | (нет вызовов) | `RESULT=FAIL code=17 reason=precondition-error secret=kept`, exit 17 |

Тесты: `test_manifest_reference_to_secret_is_detected_before_any_call`,
`test_manifest_conflicting_image_rejected`,
`test_manifest_conflicting_template_sha_rejected`,
`test_manifest_conflicting_pull_secrets_rejected`,
`test_manifest_alone_supplies_expectations`.

### 2. `digest_ok` вычислялся, но не участвовал в решении

Стало (`ops/fulcio/fulcio_rollback_state.py`, `cmd_verify`): PASS требует
точного совпадения строки образа **и** дайджеста, присутствующего с обеих
сторон. Совпадение tag-only ссылок даёт
`VERDICT=FAIL reason=image-digest-missing` → код 13, cleanup запрещён
(в `RESULT` попадает именно этот slug, а не общий `image-mismatch`).

Доказательство: `12-scenario-matrix.txt`, строка `tag-only on both sides` →
`rc=13 reason=image-digest-missing secret=kept`, вызовы `undo → status → get`
(без `delete`). Тесты: `test_tag_only_both_sides_blocks_cleanup`,
`test_verify_requires_a_digest`.

### 3. Таймаут: grace вне дедлайна, 20 вместо 12, `kept` после отправленного DELETE

Стало:

- бюджет — монотонный дедлайн в наносекундах (`date +%s%N`);
- каждый вызов выполняется под `timeout -k 2 <remaining-2>s`, то есть grace
  заложен **внутрь** дедлайна: при `--budget 119` процедура не может тянуться
  ~121 с; `--request-timeout` и `rollout status --timeout` нарезаются из того же
  слайса;
- `KEXEC` различает «бинарник не запускали» и «запустили и не дождались»;
- cleanup: при остатке < 4 с DELETE не выпускается → `code=12`, `secret=kept`
  (раньше — `code=20`); после фактически отправленного DELETE состояние
  `secret=unknown` (таймаут → `code=12`, ошибка ответа → `code=20`);
- финальный контроль использует выбранный `--budget`, а не hard cap.

Доказательство: `12-scenario-matrix.txt`:

| сценарий | итог |
|---|---|
| `budget=2` (grace не оплачивается) | `code=12 secret=kept`, вызовов нет |
| `budget=6`, `get` съедает свой слайс | `code=12 secret=kept`, `undo → status → get`, без `delete` |
| `delete rc=1` | `code=20 reason=cleanup-failed secret=unknown` |
| `delete` завис | `code=12 reason=budget-exceeded secret=unknown` |

Тесты: `test_cleanup_refused_when_budget_below_reserve`,
`test_secret_delete_error_reports_unknown_state`,
`test_delete_timeout_reports_unknown_state`,
`test_budget_exhaustion_exits_12_and_keeps_secret`,
`test_budget_without_room_for_grace_exits_12_without_calls`,
`test_rollout_status_timeout_is_sliced_from_the_budget`.

### 4. CLI: arity, `--expected-pull-secrets`, арифметика до валидации

Стало: разбор argv идёт до любых вычислений; для каждой опции проверяется
наличие значения и непустота (кроме `--expected-pull-secrets`, где `""` —
осмысленный «пустой список»); бюджет проверяется как десятичное число,
ведущие нули нормализуются (`090` → 90, а не «invalid octal»); любой
usage-отказ — `code=17` + строка `RESULT` и ноль вызовов `kubectl`.
Отдельно валидируется, что sha256 шаблона — 64 lowercase hex.

Доказательство: `12-scenario-matrix.txt`, блок «review item 4» — 5 отказов,
все `code=17 reason=usage-error secret=kept`, `kubectl: (none)`; плюс
`test_cli_leading_zero_budget_is_decimal` (успешный прогон с `budget=90s`).

### «Отсутствие PyYAML не должно давать зелёный прогон»

- `rollback.sh` при `--pre-manifest` проверяет `import yaml` и падает закрыто
  (`code=17`, ни одного вызова), а не посреди процедуры;
- `fulcio_rollback_state.py` при отсутствии PyYAML печатает причину и
  возвращает код 6, а не «тихий» `SystemExit`;
- в наборе тестов отсутствие PyYAML — `RuntimeError` в `setUpClass`
  (ERROR, не skip); раннер `main()` отдельно валит прогон, если выполнено
  меньше `EXPECTED_MIN_TESTS` тестов или есть хоть один skip.

## Протокол проверки

`10-test-run.txt`:

```
$ bash -n ops/fulcio/rollback.sh                             rc=0
$ shellcheck -S warning ops/fulcio/rollback.sh               rc=0
$ python3 -m py_compile …                                     rc=0
$ python3 tests/fulcio/test_rollback_safe.py -v
  Ran 36 tests in 19.1s — OK
  SUITE RESULT: GREEN — 36/36 tests, 0 skipped               rc=0
```

`11-blocker-repro.txt` — воспроизведение блокера на `042906e` и его отсутствие
на `d37ed7a`. `12-scenario-matrix.txt` — 14 сценариев, все `AS_EXPECTED`.
`13-repo-state.txt` — SHA, sha256 файлов, доказательства неприкосновенности
`evidence/P8/20261201T0300Z-304-fulcio-image-mutation/`
(`git ls-tree` пуст, `git diff origin/main...HEAD -- <каталог>` пуст, blob
`rollback.sh` из `e7d7a14b` = `6a14e238b4555a4f5a9669102255e940731876667ddfebd2efe049d02fcbd166`).

Воспроизведение (не требует кластера):

```bash
python3 tests/fulcio/test_rollback_safe.py -v
bash evidence/P8/20261201T0430Z-307-fulcio-rollback-safe-r2/harness/repro-blocker.sh
bash evidence/P8/20261201T0430Z-307-fulcio-rollback-safe-r2/harness/scenario-matrix.sh
```

## Границы

- Кластер не адресовался; `KUBECONFIG` не экспортировался; все вызовы
  `kubectl` — заглушка.
- `evidence/P8/20261201T0300Z-304-fulcio-image-mutation/` не изменён и не
  скопирован.
- PR #308 не слит; процедура не применялась к `pak-portal`.
- #309 не переоткрывался, новая задача ревью не создавалась (запрет
  архитектора, comment 16034).

## Известные ограничения

- Сценарий «DELETE отправлен, ответ потерян» неотличим от «DELETE отклонён
  сервером» на уровне кода возврата `kubectl`: оба дают `secret=unknown`.
  Это осознанно консервативно — обещает меньше, чем знает.
- Порог 4 с на cleanup — константа процедуры (`DELETE_RESERVE_SECONDS`),
  зафиксирована тестом и описана в README.
- Проверки ограничены репозиторием: реальное поведение `rollout undo` на
  кластере этим нарядом не подтверждается и не требуется.