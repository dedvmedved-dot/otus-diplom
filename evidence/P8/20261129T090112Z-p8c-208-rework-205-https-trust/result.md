# P8C #208 (rework #205) — безопасный откат, plan/apply и независимая проверка якорей: результат

Роль: engineer (Hermes). Основание: задача #208 (rework отклонённого #205), заключение
`evidence/P8/review-205/decision.md` @ `2e4f6ec57b8a92621ca3cff93544311349bd5b1a`,
спецификация `docs/architecture/P8C_HTTPS_TRUST_200.md` (PR #202 @
`d7f59b3c69114c8e8f3ced6d9817e636bde2243e`).

База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc` (ветка `engineer/201-https-trust-anchors`
@ `90d9211d332f4e96853dc2918bb93a3594ebe4fc`). Рабочая ветка: `engineer/208-rework-205-https-trust-anchors`.

NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR (этот файл предшествует
своему коммиту и не может содержать собственный SHA).

## Что сделано — устранены три блокера (по decision.md), с тестами

### Блокер 1 — rollback.sh (безопасность восстановления)
Было: `rollback.sh:72-95` применял snapshot и затем удалял все 9 фиксированных
ресурсов, включая только что восстановленные; не было проверки владельца/содержимого
snapshot; ошибка kubectl не прерывала скрипт.

Стало (`rollback.py` + тонкий `rollback.sh`):
- **Разность наборов**: восстановление = `apply snapshot`, затем удаляются ТОЛЬКО
  собственные ресурсы, которых НЕТ в исправном snapshot'е (остатки). Восстановленные
  ресурсы повторно НЕ удаляются.
- **Проверка владельца/содержимого**: каждый документ snapshot'а должен быть
  собственным ресурсом пакета (kind/namespace/name из фиксированного набора + label
  `app.kubernetes.io/part-of=sigstore-https-trust`). Чужой объект → STOP (rc=3), snapshot
  не применяется.
- **Fail-closed**: отсутствие snapshot → STOP (rc=3); любая ошибка kubectl прерывает
  откат её кодом возврата.
- Тест со **stub kubectl** (argv, ошибки, чужие объекты) — `ROLLBACK` /
  `ROLLBACK_FOREIGN` / `ROLLBACK_KUBECTL_ERR` в `offline_verify.py`; стенограмма
  `evidence/.../rollback-stub.txt`.

### Блокер 2 — render.py + runbook (fail-closed путь, раздельные артефакты, план изменений)
Было: проверялся `resources` вместо `items` (kubectl List); контекст не привязан к
кластеру; конфликт только hostname Gateway; DNS-документ без kind/apiVersion попадал
в `all.yaml` для kubectl; процедура не применяла/откатывала DNS; ошибка рендера не
запрещала применение старого файла.

Стало (`render.py`, `plan-apply-verify-rollback.md`):
- Читается **`items`** (kubectl List-конверт); конфликт проверяется по **ВСЕМ
  собственным kinds** (Gateway/HTTPRoute/Certificate/Deployment/Service/ConfigMap),
  чужой объект с тем же kind/namespace/name → STOP (rc=3).
- **Привязка к кластеру**: `meta.cluster` + `context.cluster` обязательны; несовпадение/
  отсутствие → STOP (rc=5) — снимок с другого кластера не применяется.
- **Раздельные артефакты**: `all.yaml` (только 9 k8s-ресурсов) и `dns-records.yaml`
  (DNS-документ BIND9, НЕ для kubectl). DNS применяется/откатывается отдельно.
- **План фактических изменений**: `CREATE/UPDATE/NO_CHANGE` по каждому ресурсу;
  повторный `plan` → «no changes» (идемпотентность, тест `PLAN_REPEAT`).
- **Fail-closed apply**: `--apply` рендерит ЗАНОВО и отказывается при
  `meta.state != confirmed` (rc=4); runbook фиксирует `set -euo pipefail`, чтобы ошибка
  рендера прерывала выполнение ДО kubectl.
- Тесты: `PLAN_EMPTY` (rc=2), `PLAN_CONFLICT` (rc=3, вкл. не-Gateway kind),
  `PLAN_CLUSTER` (rc=5), `PLAN_REPEAT` (no changes); стенограмма `negative-tests.txt`.

### Блокер 3 — offline_verify.py + trust-server.yaml.tpl (независимая проверка якорей)
Было: FOREIGN_CA сравнивал строки; MODIFIED_ANCHOR проверял внутренний список ошибок;
`_verify_anchors` сверялся только с соседним manifest; fixture — произвольные байты;
ConfigMap монтировал плоские заглушки.

Стало:
- **Потребительская команда** `verify_anchors.py` (CLI, rc=0/1/2): схема манифеста +
  SHA-256 файлов + DER/SPKI-отпечатки + **сверка с независимым источником**
  (`expected-fingerprints.pinned.json`, no-TOFU).
- `FOREIGN_CA` вызывает **реальный валидатор** `render.check_certificate_issuer()` на
  изменённом Certificate (принимает разрешённый, отвергает чужой).
- `MODIFIED_ANCHOR` / `ANCHORS_PINS_MISSING` / `ANCHORS_PINS_MISMATCH` /
  `ANCHORS_SET_CHANGE` проверяют **код возврата CLI** (не внутренние списки):
  изменение файла → rc≠0; пустые pins → rc≠0; неверный отпечаток → rc≠0; изменение
  файла+manifest согласованно, но pins не изменены → rc≠0.
- **Реальные X.509/SPKI-фикстуры**: синтетические self-signed CA-сертификаты и
  SPKI-ключ генерируются в памяти (cryptography) на время прогона — НЕ коммитятся,
  НЕ реальные production-ключи, НЕ новый bootstrap.
- ConfigMap `trust-anchors` монтирует **дерево версии/current-version**
  (`current-version` + `v1/manifest.json`), а не плоские заглушки.

## Команды и коды возврата

| Команда | Результат | rc |
|---|---|---|
| `python3 manifests/sigstore-https-trust/offline_verify.py` | 18/18 PASS | 0 |
| `python3 render.py --plan` (коммитнутый профиль, BLOCKED) | STOP: пустые DNS/issuer | 2 |
| `python3 render.py --plan --profile fixture` | 9 k8s + 1 DNS, план CREATE | 0 |
| `render.py --plan --context <foreign Gateway/Service>` | conflict | 3 |
| `render.py --plan --context <без cluster>` | контекст не привязан | 5 |
| `render.py --plan --context <rendered>` (повтор) | no changes | 0 |
| `python3 verify_anchors.py --anchors-dir … --pins …` | PASS / FAIL (по сценарию) | 0 / 1 |
| `bash rollback.sh --plan <snapshot>` | apply + delete только остатки | 0 |
| `bash rollback.sh --plan <foreign>` | owner check | 3 |
| `bash rollback.sh <snapshot>` (kubectl exit 42) | прерывается | 42 |

Стенограммы: `offline-verify.txt`, `render-plan-blocked.txt`, `render-plan-fixture.txt`,
`negative-tests.txt`, `verify-anchors.txt`, `rollback-stub.txt`, `secret-scan.txt`.

## Сверка с #207 — одна реализация

Параллельный пакет `manifests/sigstore/https/` (PR #206, review #207) реализует ту же
спецификацию #200. Reworked `manifests/sigstore-https-trust/` — **одна реализация**
(не развёрнуто два пакета). Соответствие критериев #207 → reworked #204:

| Критерий #207 (review #203) | Где в reworked #204 |
|---|---|
| profile render/plan/verify fail-closed (незаданный контур/чужой CA/изменённый якорь) | `render.py` rc=2/3/4/5; `verify_anchors.py` rc=1; `check_certificate_issuer()` |
| Gateway HTTPS-only; fulcio/rekor/trust → Services; trust только /anchors (GET/HEAD) | `RENDER_STRUCT`, `ROUTES` |
| Certificate×3 точные dnsNames + issuerRef владельца; TLS CA ≠ Fulcio CA | `certificates.yaml.tpl`, `FOREIGN_CA` |
| Манифест якорей (роль/имя/формат/версия/SHA-256 + DER); запрет возврата к отозванным | `manifest.schema.json`, `verify_anchors.py`, `anchors/README.md` |
| Независимый источник обязателен (no-TOFU) | `expected-fingerprints.pinned.json`, `ANCHORS_PINS_MISSING` |
| offline-проверка PASS; нет секретов/ключей/JWT в коммите | 18/18 PASS, `SECRET_SCAN` |
| Live evidence отдельно после ответа владельца (#198) | BLOCKED — не выполнялось |

Замена #204 (rejected `90d9211d…`) на reworked SHA: соответствие критериев #205 →
reworked #204 см. выше по трём блокерам; проверяемый SHA — head рабочей ветки
(внешний, см. ниже).

## Границы

Без live, bootstrap, merge/main, dispatch/rerun и выпуска B. Применение к кластеру и
live evidence — BLOCKED до ответа владельца (#162 / PR #198). Реальных корней/ключей/
секретов/JWT/kubeconfig в коммите нет (фикстуры X.509/SPKI — синтетические, в памяти,
не коммитятся). ACCEPT ставит только архитектор по конкретному SHA.
