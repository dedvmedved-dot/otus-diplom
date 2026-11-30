# P8C #284 — read-only preflight + узкий запрос допуска (Fulcio publication)

Роль: engineer (`hermes-5.187.1.37-engineer`). Наряд #284 (issue #286). Tier 3 —
первый проход, read-only. `oidc_trust_confirmed=false` (не меняется).

Runid: `20261130T235746Z`. Base: `main 03a2af14027019803374bc4ed885af0fac8f29ee`.
Ветка: `engineer/286-p8c-284-preflight-signoff`.

> **Граница этого шага (по наряду):** «Первый шаг сейчас — read-only preflight и
> запрос узкого допуска, не push.» Ничего не публикуется, не применяется, не
> выдаётся. Настоящий отчёт **не является разрешением на прод** и не выполняет
> ни одну из четырёх фаз наряда — он фиксирует факты и запрашивает первый
> узкий sign-off.

---

## 0. Сверка входных артефактов наряда

| Артефакт | Ожидаемый SHA | Факт | MATCH |
|---|---|---|---|
| Лист допуска #261 (STOP A–G) | `ba561a00be3e5677724fccc9e53d4c4e26530e7b` | HEAD ветки `engineer/260-fulcio-publication-signoff`, прочитан | ✓ |
| PR #282 (передача #281/#283) | `c0fd4160df9ba7b1387617443623695cf1e5b800` | head.sha PR #282 = `c0fd4160…` (base main) | ✓ |
| Архив кандидата | `sha256:c43b543d7a7eb26ee02a60fda214f1c88a255f4a94c0bec7877dc3933da722c6` | пересчитан, см. §1.3 | ✓ |
| Наряд PR #285 | `a7ee5a8622ee816b03d90e78c1259e87537e0eb0` | head.sha PR #285 = `a7ee5a86…` (base main) | ✓ |
| Portal сборка source (#236) | `18d15a28ee3d9102e3611a6b540953059d2363d5` | commit на ветке `engineer/234-p8c-pins-safe-candidate` | ✓ |
| Portal OCI manifest | `sha256:8c739562a2dd6417953d9d454f7a63be3737c705565e6372ec70c1d235d948d4` | `15-image-digests.json` (PR #235) | ✓ |

---

## 1. Фаза 1 — Fulcio (публикация)

### 1.1 Текущее состояние кластера (read-only, node-01)

- Namespace `sigstore` Active (25h). Deployment `fulcio` →
  `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f`
  (прежний образ; pod `fulcio-85c6d44b4d-5m7ml` Running, imageID
  `ghcr.io/sigstore/fulcio@sha256:79e6617a…`).
- sigstore: `rekor`, `rekor-redis`, `trillian-logserver`, `trillian-logsigner`,
  `trillian-mysql`, `trust` — все Running (25h).
- Подтверждает §1.1 листа #261: прежний digest `79e6617a…` — в проде.

### 1.2 Маршрут и пакет в Forgejo Container Registry

| Факт | Значение | Источник |
|---|---|---|
| Endpoint | `git.aiopslab.online` `/v2/` | анонимно HTTP 401; token-endpoint отвечает |
| Пакет `aiopslab/fulcio` | **отсутствует** (`NAME_UNKNOWN` 404) | bearer-запрос `tags/list` |
| Конфликт тега `v1.10.2` | **нет** (пакета нет) | `manifests/v1.10.2` → `MANIFEST_UNKNOWN` 404 |
| Права моего токена (id 11) | registry token `Scope=all`, но пакет недоступен | decode JWT payload (без значения токена) |
| Пакет `aiopslab/portal` / `aiopslab/otus-diplom-portal` | оба отсутствуют (`NAME_UNKNOWN` 404) | bearer `tags/list` |

Полный сырой вывод: `registry-preflight.txt`.

### 1.3 Независимая перепроверка архива кандидата (offline, stdlib, exit=0)

`python3 verify_fulcio_candidate.py /tmp/fulcio-257/build-1.tar /tmp/fulcio-257/build-2.tar`
→ **32/32 PASS, exit=0** (полный вывод: `fulcio-candidate-verify.txt`):

- archive sha256 (оба файла) == `c43b543d…` ✓
- `build-1.tar` == `build-2.tar` (байт-в-байт) ✓
- index.json manifest digest == `f268bfac…` (size 4130) ✓
- manifest config digest == `2db217da…` (size 3023) ✓
- все 14 слоёв замкнуты по digest+size ✓
- `config.rootfs.diff_ids` count == 14 ✓

Корроборация бинаря `fulcio-server` (`e4c88e6c…`) — из committed evidence #281
(`artifacts.txt`); отдельная независимая распаковка не выполнялась (бинарь лежит
в слое 13, `81e4fc…`, размер 24 494 895).

### 1.4 Оценка STOP A–G (лист #261 §4)

| STOP | Состояние | Комментарий |
|---|---|---|
| A — registry/repo недоступен | не оценивается | пакет ещё не опубликован; публикация и есть предпосылка |
| B — digest ≠ f268bfac | OK (совпадает) | §1.3 |
| C — бинарь ≠ e4c88e6c | OK (корроборация #281) | §1.3 |
| D — smoke не 11/11 | не выполняется | требует опубликованного образа |
| E — oidc_trust_confirmed=false | УДЕРЖИВАЕТСЯ | не меняется этим шагом |
| F — регрессия выдачи | N/A | нет прокатки |
| **G — права на пакет не подтверждены** | **АКТИВЕН** | пакет отсутствует, `write:package`/`read:package` на `aiopslab/fulcio` не подтверждены |

### 1.5 Блокирующая предпосылка (владелец)

Для публикации требуется **credential издателя** `write:package`, scoped на
`aiopslab/fulcio` (значение не в git/чате/задаче — выдаёт владелец), и отдельный
credential кластера `read:package` (imagePullSecrets). Мой текущий Forgejo-токен
(user id 11) доступа к пакету не имеет.

---

## 2. Фаза 2 — Portal (верификация сборки #236)

### 2.1 Принятая сборка (не старая #232)

Старая сборка #232 (`286381058803c4a64a935ab90bb027682089b702`) — **решение, не
исходник**; не используется. Принятая сборка — #236 (PR #235, ветка
`engineer/234-p8c-pins-safe-candidate`), полный source SHA
`18d15a28ee3d9102e3611a6b540953059d2363d5` — сверено (commit на ветке).

Из committed evidence `evidence/P8/20261130T002231Z-task-p8c-r1-portal-mvp-pins/`
(PR #235, accepted #236):

| Поле | Значение | Сверка с нарядом |
|---|---|---|
| OCI manifest digest | `sha256:8c739562…d948d4` | ✓ |
| config digest | `sha256:3eebd7ee…18a9e` (User 65532:65532, scratch) | — |
| бинарь | `sha256:64d2d54a…` (go1.27.4) | — |
| pins | Go 1.27.4, x/net v0.62.0, x/text v0.43.0, client-go v0.36.2 (unchanged) | ✓ |
| trivy 0.76.0 | 0 CRITICAL/HIGH/MEDIUM/LOW/UNKNOWN | ✓ |
| govulncheck | No vulnerabilities found | ✓ |
| SBOM | SPDX (syft 1.55.0, 46 pkgs) | ✓ |
| ledger | 18 ID закрыты, вкл. CVE-2026-46600 | ✓ |
| image ref | `git.aiopslab.online/aiopslab/otus-diplom-portal` | — |

### 2.2 OIDC-цепочка (issuer/audience/SAN/Fulcio/SCT/Rekor) — NOT_VERIFIED

Сверено по `30-public-params-workflow-pins-san-ct.md` (#236):

| Проверка | Статус | Причина |
|---|---|---|
| issuer `https://git.aiopslab.online/api/actions` | NOT VERIFIED (live) | определён, живая выдача не проверялась |
| audience `sigstore` | NOT VERIFIED (live) | определён |
| SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main` | **NOT PROVEN** | приватный Fulcio `github-workflow` выдаёт GitHub-SAN, не Forgejo sub → решение #189 |
| цепочка Fulcio | частично | trust-anchors существуют, но **не в main** (`engineer/221-live-deploy-sigstore`) |
| embedded SCT по доверенному ключу CT | **NOT PROVEN** | подпись/аттестация не производились; решения #189/#223 |
| включение в Rekor | **NOT PROVEN** | нет подписи |

**Вывод:** `oidc_trust_confirmed=false`, `NOT_VERIFIED` — корректно по наряду
(«Без live evidence — oidc_trust_confirmed=false, NOT_VERIFIED»). Все пункты
§2.2 зависят от (1) замены Fulcio на `forgejo-subject`-сборку и живой выдачи
(фаза 1, отдельный sign-off), (2) решений архитектора #189/#223 по SAN/CT,
(3) публикации trust-anchors в main.

### 2.3 Прочие блокеры выпуска Portal (не инженерные)

- workflow checkout SHA в main устарел (`11d5960a…` vs pinned `11bd7190…`) —
  пере-пин в момент dispatch (Owner-authorized).
- `PINNED_SOURCE_SHA` в workflow = `4c09d6b4…` (#231) → пере-пин на
  `18d15a28…` в момент dispatch.
- `portal/versions.lock` image.digest остаётся `NOT_VERIFIED` (требует
  подписанного digest + аттестаций, которых ещё нет).

---

## 3. Фазы 3–4 — гейты (не исполняются этим шагом)

- Фаза 3 (публикация Portal в registry): требует credential `write:package`
  scoped на `aiopslab/otus-diplom-portal` + разрешение владельца; подпись и
  аттестации — после SAN/CT решений #189/#223. Не исполняется.
- Фаза 4 (apply): требует sign-off на конкретный diff и окно. Текущее состояние
  кластера (read-only): namespace `portal` Active (42d), CNPG `portal-db` 3/3
  healthy (primary `portal-db-2`), services `portal-db-r/ro/rw` (5432);
  Gateway/HTTPRoute в `portal` ещё нет (только `sigstore-gateway` +
  `fulcio`/`rekor`/`trust` HTTPRoutes); GatewayClass `eg` Accepted=True. Diff,
  NetworkPolicy (с учётом работающего CNPG), состояние БД/backup и план отката —
  готовятся только после допуска на публикацию, перед apply.

---

## 4. Запрос узкого допуска у владельца (первый sign-off)

**За владельца:** прошу первый точный sign-off — **только публикация**
`git.aiopslab.online/aiopslab/fulcio:v1.10.2` с manifest
`sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`:
- **без** замены workload (`manifests/sigstore/values.yaml` не трогается),
- **без** живой выдачи (ConfigMap `fulcio-config` не меняется,
  `oidc_trust_confirmed=false`),
- с выдачей владельцем credential издателя `write:package` (scoped на
  `aiopslab/fulcio`) и credential кластера `read:package` (раздельные).

После разрешения: подтвердить digest чтением из registry и pull из кластера;
при расхождении — остановиться.

**За владельца:** замена работающего Fulcio, смена CT и live-выдача/dispatch —
по отдельным явным допускам с планом отката #261. Портал-публикация и apply —
по отдельным допускам (фазы 3–4). Ничего из этого настоящим отчётом не
запрашивается и не исполняется.

---

## 5. Итог (одной строкой)

Read-only preflight выполнен: лист #261 (STOP A–G) применён; архив кандидата
`c43b543d…` и manifest `f268bfac…` перепроверены независимо (32/32, exit=0);
пакет `aiopslab/fulcio` в registry отсутствует (конфликта тега нет), права
издателя/читателя не подтверждены (STOP G активен); сборка Portal #236
(`18d15a28…`, manifest `8c739562…`, 0 уязвимостей) сверена, но OIDC-цепочка
(issuer/audience/SAN/Fulcio/SCT/Rekor) = `NOT_VERIFIED`,
`oidc_trust_confirmed=false`. Push/apply/dispatch/live-выдача не выполнялись;
запрошен первый узкий sign-off (только публикация Fulcio).
