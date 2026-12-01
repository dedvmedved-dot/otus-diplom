# #307 — Fulcio: безопасное завершение отката при ошибке восстановления (только репозиторий)

**Задача:** [#307](https://git.aiopslab.online/aiopslab/otus-diplom/issues/307) (по #306, дефекты исторического `rollback.sh` из #305/#304).
**Роль:** Implementation Engineer (Hermes). **Tier:** 2 (один проход ревью).
**Ветка:** `engineer/307-fulcio-rollback-safe`. **Source SHA:** `780b4ea699d09965ac21ffcc0e6cead2e987964e`.
**Кластер не задействован:** ни одного вызова реального `kubectl`, нет `KUBECONFIG`, нет мутаций.

## Что именно было не так в исторической процедуре

`evidence/P8/20261201T0300Z-304-fulcio-image-mutation/rollback.sh` (файл **не изменялся**, это evidence наряда #304):

| Дефект | Строки исторического файла | Последствие |
|---|---|---|
| D1 — Secret удалялся безусловно | `kubectl -n sigstore delete secret fulcio-registry-pull --ignore-not-found` после `rollout status`, без проверки `$RS` | при неудачном восстановлении/незавершённом rollout секрет удалён → поды нового образа теряют доступ к registry |
| D2 — код возврата скрыт | `RS=$?` захвачен, но не используется; последняя команда — `echo`; `kubectl apply … \|\| echo "apply-fallback: FAILED"` | скрипт всегда выходил `0`; ошибки apply/rollout неотличимы от успеха |

## Что сделано (только репозиторий)

Новая отдельная процедура, историческое evidence не переписывается:

- `ops/fulcio/rollback.sh` — исправленная процедура (fail-safe);
- `ops/fulcio/fulcio_rollback_state.py` — вывод ожидаемого состояния из сохранённого pre-manifest и сверка прочитанного Deployment (stdlib, без кластера);
- `ops/fulcio/README.md` — контракт процедуры, коды возврата, ограничения;
- `tests/fulcio/test_rollback_safe.py` — офлайн-набор с подставным `kubectl` (19 тестов);
- `tests/fulcio/fixtures/fulcio-deploy-pre-304.yaml` + `.provenance.txt` — байт-в-байт копия pre-manifest из `e7d7a14b` (blob sha256 `57992de5…2333`), чтобы набор не зависел от неслитой ветки #304.

### Поведение исправленной процедуры

1. **Secret удаляется только после подтверждённого успеха.** Сверка read-back Deployment с pre-manifest по трём осям: образ (точная строка + digest), канонический sha256 `spec.template` (без `imagePullSecrets` — у них отдельная проверка), список `imagePullSecrets`.
2. **Любая ошибка → Secret остаётся, код возврата ≠ 0**, с отдельным кодом на класс отказа:
   `10` восстановление не удалось (undo и apply), `11` rollout не завершился, `12` превышен бюджет ожидания, `13` несовпадение образа/digest, `14` несовпадение шаблона, `15` состояние не читается/не парсится, `16` дрейф `imagePullSecrets`, `17` usage/precondition, `20` восстановление+сверка ok, но удаление Secret не удалось.
3. **Бюджет ожидания один и < 2 мин:** по умолчанию 90 с, допустимо 1..119; `120` отвергается до первого вызова `kubectl` (код 17). Каждый вызов заряжается в один deadline и выполняется под реальным `timeout` (TERM, затем KILL через 2 с; 137 трактуется как исчерпание бюджета), превышение печатает `RESULT=FAIL code=12 reason=budget-exceeded`.
4. **Коды возврата не скрываются:** каждый `kubectl` rc захватывается явно (без `|| echo`), логируется с меткой фазы, exit status скрипта = результат; финальная строка `RESULT=PASS code=0 … secret=absent|kept-by-flag` либо `RESULT=FAIL code=N reason=<slug> secret=<state>`.
5. **Проверка владения:** если pre-state уже ссылается на Secret в `imagePullSecrets`, процедура отказывается (17) — такой Secret создан не нарядом #304 и удалять его нельзя (обход только явным `--keep-secret`).

## Проверка (реальный прогон, без кластера)

Набор гоняет `rollback.sh` с подставным `kubectl` (записывает argv каждого вызова, проигрывает коды/вывод/задержки):

| Сценарий | Ожидание | Тест |
|---|---|---|
| успех | exit 0, порядок `undo → status → get → delete`, `VERDICT=PASS`, `secret=absent` | `test_success_removes_secret_after_verification` |
| успех + `--keep-secret` | exit 0, delete не вызывается, `secret=kept-by-flag` | `test_success_with_keep_secret_flag` |
| undo упал, apply сработал | exit 0, порядок `undo → apply → status → get → delete` | `test_fallback_apply_recovers_and_still_verifies` |
| undo и apply упали | exit 10, Secret цел, вызовов ровно 2 | `test_restore_failure_keeps_secret_and_exits_10` |
| undo упал без pre-manifest | exit 10, apply не вызывается | `test_undo_failure_without_fallback_exits_10` |
| `rollout status` rc=1 | exit 11, Secret цел, «код не скрыт» | `test_wait_failure_keeps_secret_and_exits_11` |
| ожидание дольше бюджета (2 с, stub спит 8 с) | exit 12, Secret цел, длительность < 6 с, `TIMEOUT` в логе | `test_budget_exhaustion_exits_12_and_keeps_secret` |
| бюджет 120 с | exit 17 до любого вызова `kubectl` | `test_budget_above_hard_cap_rejected_before_any_call` |
| нет ожидаемых значений | exit 17, вызовов нет | `test_missing_expectations_exits_17_without_calls` |
| pre-state ссылается на Secret | exit 17, вызовов нет | `test_prestate_referencing_the_secret_is_rejected` |
| образ = digest из #304 | exit 13, Secret цел, digest-строка mismatch | `test_image_mismatch_exits_13` |
| тот же digest, другой тег | exit 13 + явная NOTE | `test_tag_only_drift_exits_13_with_digest_note` |
| шаблон изменён (лишний arg) | exit 14, Secret цел | `test_template_mismatch_exits_14` |
| `imagePullSecrets` появились | exit 16, template=ok, Secret цел | `test_pull_secrets_drift_exits_16` |
| `get deployment` rc=1 | exit 15, Secret цел | `test_state_unreadable_exits_15` |
| удаление Secret rc=1 | exit 20, `secret=may-remain`, последний вызов delete | `test_secret_delete_failure_exits_20` |
| срез `--timeout` из бюджета | `--timeout=N`, N ≤ 45 и < 120 | `test_rollout_status_timeout_is_sliced_from_the_budget` |
| round-trip канонизации | sha из YAML == sha из live-подобного JSON | `test_expected_values_roundtrip_through_live_json` |
| evidence #304 не переписан | git: путь отсутствует как и в `main`, diff по каталогу пуст | `test_historical_304_evidence_is_not_rewritten` |

Фактический прогон: **19/19 OK** (`10-test-run.txt`, sha256 `800ba81b164cab11e2b43c17e6679e04e3910b63ce24347aeaeae7a63094a09f`), `bash -n` rc=0, `shellcheck -S warning` rc=0.

## Границы соблюдены

- Кластер `pak-portal` не адресовался; `kubectl` в тестах — заглушка; мутаций нет.
- `evidence/P8/20261201T0300Z-304-fulcio-image-mutation/` не изменён и не скопирован в новую процедуру: `git diff --name-only main...HEAD -- <каталог>` пуст, путь в этой ветке отсутствует (как и в `main`); blob `rollback.sh` в `e7d7a14b` — sha256 `6a14e238b4555a4f5a9669102255e940731876667ddfebd2efe049d02fcbd166`.
- Сертификаты, CT, OIDC, `trust-anchors`, Portal, CA не затрагивались — задача чисто репозиторная.
- Новая цепочка ревью не открывалась: один проход ревью архитектора (Tier 2), без итераций.

## Известные ограничения

- Канонизация шаблона считает `null` и отсутствие ключа эквивалентными; сравнивается только `spec.template` (без `imagePullSecrets`), аннотации ревизии Deployment не сравниваются.
- Fallback `apply -f <pre-manifest>`: сохранённый манифест содержит `metadata.uid`/`resourceVersion` и может быть отвергнут API-сервером — тогда процедура падает fail-closed (код 10) и Secret остаётся.
- Процедура не проверяет `/healthz` и не подтверждает выдачу сертификатов: после отката это отдельная операция вне #307.

## За владельца

За владельца: (1) исправление оформлено отдельным файлом `ops/fulcio/rollback.sh`, историческое evidence #304 не переписывается — принято как единственный способ не ломать аудит наряда; (2) размещение — `ops/fulcio/` + `tests/fulcio/` (в репозитории нет иного места для операционных процедур P8); (3) бюджет ожидания по умолчанию 90 с при жёстком потолке 119 с; (4) удаление Secret оставлено поведением по умолчанию только для подтверждённого успеха, `--keep-secret` — для случаев, когда Secret нужен дальше; (5) ревью — один проход архитектора (Tier 2), без новой цепочки.