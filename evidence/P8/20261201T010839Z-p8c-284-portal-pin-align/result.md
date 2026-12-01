# P8C #284 — фаза Portal: офлайн diff выравнивания PINNED_SOURCE_SHA / checkout pin (#291)

Роль: engineer (`hermes-5.187.1.37-engineer`). Наряд #291 (из #284). Tier 3, первый проход.
`oidc_trust_confirmed=false`. Read-only: no push/apply/dispatch/live-выдача.

Runid: `20261201T010839Z`. Рабочая ветка: `engineer/291-p8c-284-portal-pin-align`.

## 0. Base / head

| Величина | Значение |
|---|---|
| base | `main` (origin/main) `03a2af14027019803374bc4ed885af0fac8f29ee` |
| head (до commit) | `03a2af1…` (база) → будет зафиксирован после commit |
| головной commit | `EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR` |

Изменён только один файл: `.forgejo/workflows/p8c-portal-forgejo-release.yml` (9 insertions / 9 deletions).

## 1. Фаза A — офлайн diff выравнивания пинов

Цель: привести `PINNED_SOURCE_SHA` и `checkout` pin рабочего процесса к принятой
сборке Portal #236 (source SHA `18d15a28…`) на фактическом ref, без активации
workflow и без слияния.

### 1.1 Сравнение до/после

| Пин | ДО | ПОСЛЕ | Основание |
|---|---|---|---|
| `PINNED_SOURCE_SHA` | `4c09d6b4a85e2d021516244988f48b92eade7acf` (#231) | `18d15a28ee3d9102e3611a6b540953059d2363d5` | принятая сборка #236 (PR #235, ветка `engineer/234-p8c-pins-safe-candidate`) |
| `PINNED_SOURCE_TREE_SHA256` | `e273368f01ef242d1fe267647d0c8c1c18f84cfc52e99f9d3974a51bccc13e01` (дерево 4c09d6b4, 4574 файла) | `a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18` (дерево 18d15a28, 4589 файлов) | производная от нового `PINNED_SOURCE_SHA` (full-tree completeness pin, review #58) |
| checkout pin (×6) | `11d5960a326750d5838078e36cf38b85af677262` (устарел) | `11bd71901bbe5b1630ceea73d27597364c9af683` (v4.2.2) | `portal/tools/pins.lock.json` + `portal/versions.lock` (`actions.checkout`) |

Полный diff — `diff-before-after.txt`. Правка коснулась только объявлений env
(строки 64/70), комментария-описания канала сборки (строка 5) и шести строк
`uses: …/actions/checkout@…` (по 2 в jobs test/preflight/release).

### 1.2 Результат статической проверки (офлайн, exit=0)

Исполняемый harness `verify_portal_pin_align.py` (в этом же каталоге). Итог:
**14/14 PASS, exit=0** (полный вывод — `verify-portal-pin-align.txt`).

Ключевые проверки:
- `NEW_SOURCE_SHA` существует и является commit #236 (`P8C #234: bump Go 1.27.3->1.27.4 …`).
- Пересчёт `PINNED_SOURCE_TREE_SHA256` по методу Python `sorted()` (Unicode codepoint order + trailing newline) == `a77b600b…`; sanity-проверка старой пары (4c09d6b4 → e273368f) подтверждает метод.
- checkout pin == `pins.lock.json` и == `portal/versions.lock`.
- В workflow 0 старых ссылок, новые присутствуют (source ×2, tree ×1, checkout ×6).
- YAML корректен (`name`/`on`/`jobs`), `${{ }}` сбалансированы (66/66).
- **Реальный** gate `forgejo_lock_gate.py inventory` (извлечён из пинованного tools-дерева `32a38ea…`) с новыми пинами → `{"inventory": true}` exit 0.

### 1.3 Ожидаемый отказ при подмене SHA (negative tests)

| Подмена | Ожидаемый результат | Факт |
|---|---|---|
| `--source-tree-sha256` подменён старым `e273368f…` | gate inventory FAIL (tamper) | exit 1: «source tree is not the complete pinned tree (missing/extra/substituted files)» |
| `--pinned-source` == `--pinned-tools` (схлопывание пинов) | gate inventory FAIL | exit 1: «source and tools pins must differ (separate immutable pins)» |
| runtime-проверка workflow `test "$(git -C src rev-parse HEAD)" = "$PINNED_SOURCE_SHA"` с подменённым пином `4c09d6b4…` | check FAIL | HEAD=18d15a28… ≠ 4c09d6b4… → exit 1 |

Позитивные контрпримеры тех же проверок проходят (exit 0), т.е. детектор
срабатывает именно на подмене, а не ложно.

## 2. Фаза B — Fulcio: повторная проверка (read-only) и статус публикации

### 2.1 Повторная проверка листа допуска #261 и архива

| Артефакт | Значение | Статус |
|---|---|---|
| Лист допуска #261 (ветка `engineer/260-fulcio-publication-signoff`) | `ba561a00be3e5677724fccc9e53d4c4e26530e7b` | MATCH (HEAD ветки) |
| Архив кандидата `build-1.tar` == `build-2.tar` | `sha256:c43b543d7a7eb26ee02a60fda214f1c88a255f4a94c0bec7877dc3933da722c6` | MATCH (байт-в-байт) |
| Перепроверка архива (offline, stdlib) | **32/32 PASS, exit=0**; manifest `f268bfac…`, config `2db217da…`, 14 слоёв | MATCH (`fulcio-archive-reverify.txt`) |

### 2.2 Отсутствие конфликта в registry (под фактической учётной записью)

Read-only probe (`registry-probe.txt`): пакет `aiopslab/fulcio` — `NAME_UNKNOWN`
404, тег `v1.10.2` — manifest 404. **Конфликта тега нет.**

### 2.3 Статус публикации Fulcio

**Публикация НЕ выполнена — STOP по credentials (STOP G активен).**

Раздельные доступы `write:package` (издатель) и `read:package` (кластерный
читатель) на `aiopslab/fulcio` — предмет #290 (Owner-access). Задача #290
**не закрыта, комментариев 0**, фактической доставки раздельных credential нет.
Текущий engineer-токен (UserID 11) выдаёт registry JWT `Scope:all`, но это НЕ
доказывает `write:package` на `aiopslab/fulcio` (пакет отсутствует; серверная
авторизация не подтверждена). Публикация без подтверждённого издателя = выход
за пределы допуска #15559 (только точная публикация, без замены/выдачи).

Ожидание: доставка раздельных доступов владельцем (gitaiopslab) по #290 →
повторная проверка отсутствия конфликта **под фактическим издателем** → публикация
`git.aiopslab.online/aiopslab/fulcio:v1.10.2` c manifest
`sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`
(без перезаписи тега) → сверка digest из registry и pull по digest со стороны
кластера отдельным reader (без замены workload).

## 3. Блокировки / итог

- `oidc_trust_confirmed=false`; OIDC-цепочка (issuer/audience/SAN/Fulcio/SCT/Rekor) = `NOT_VERIFIED`.
- Lock образа Portal: `portal/versions.lock` `image.digest = NOT_VERIFIED` (не изменён).
- Workflow **не активирован**, PR **не слит**; изменён только файл workflow в рабочей ветке.
- Residual (вне scope наряда, треб. отдельного решения): `GO_VERSION: "1.27.3"` и
  `GO_SHA256: "65efbc80…"` в workflow соответствуют старой сборке (#231), тогда как
  принятая #236 использует Go 1.27.4; а также в tools-дереве `forgejo_lock_gate.py`
  встроен `PINNED_SOURCE_SHA = "4c09d6b4…"` (перекрывается CLI-флагами в рантайме,
  но потребует пере-пина при следующем пере-пине tools).

**Вывод фазы A:** офлайн diff выравнивания пинов подготовлен и статически проверен
(14/14, exit=0), ожидаемый отказ при подмене SHA подтверждён (3 negative-теста).
**Вывод фазы B:** повторная проверка #261/архива/отсутствия конфликта — PASS;
публикация Fulcio — STOP (нет раздельных доступов #290).
