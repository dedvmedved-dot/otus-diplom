# P8C #226 — единый кандидат и наряд первого B (без dispatch)

Роль: engineer (Hermes). Основание: наряд архитектора #91 (продолжение), task #226.
База: актуальный `main` @ `03a2af14027019803374bc4ed885af0fac8f29ee` (включая #217/#218).
Использованы: #167 (PR — единый кандидат, консолидирует #165→#179) и принятые
свидетельства #225 (граница доступа + HTTPS read-only приватного Sigstore) / #223.
Review trust НЕ повторяется: корректность SAN/audience/trust-chain уже принята в
#165→#179 (reviews #168/#170/#172/#174/#176/#178/#180) и не пере-доказывается.

Scope: подготовка кандидата + наряд. Без merge в main, без dispatch/rerun, без
записи секретов, без push образа, без sign/attest, без записи lock, без мутации
прода. `apply_lock=false` (check-only) — обязательный вход первого B.

---

## 1. Единый кандидат (точный ref/commit/blob)

| Поле | Значение |
|---|---|
| База | `main` @ `03a2af14027019803374bc4ed885af0fac8f29ee` |
| Ветка кандидата | `engineer/165-first-b-san-pin` (PR #167) |
| Head кандидата | `eefe3c28323d4621a6ad273a622b07406596ff56` |
| merge-base | `53dcd7fc91e53979df687f43578bd75e0ff9c9cc` (main отстаёт от ветки только на docs #217/#218 — конфликта нет) |
| PINNED_SOURCE_SHA | `4c09d6b4a85e2d021516244988f48b92eade7acf` |
| PINNED_TOOLS_SHA | `365464c39e9244414a01ce9dd8d1beefd6cadf46` |
| PINNED_SOURCE_TREE_SHA256 | `e273368f01ef242d1fe267647d0c8c1c18f84cfc52e99f9d3974a51bccc13e01` |
| POLICY_REPOSITORY | `aiopslab/otus-diplom` |
| POLICY_REF | `refs/heads/main` |
| Workflow blob (git) | `100eca2bb34041064d2539e7c5eeeb2ee66840b0` |
| Workflow sha256 | `77451220f6f2e52d912f34e6598fab45631099decbcd22cb6852c61b4edbb9a4` |
| POLICY_WORKFLOW_SHA (secret) | out-of-band; ДОЛЖЕН стать `100eca2bb34041064d2539e7c5eeeb2ee66840b0` (сейчас по #91 = `1805c93d…`, устарел) |

Workflow опубликован байт-идентично шаблону
`portal/tools/p8c-portal-forgejo-release.yml.template` → `.forgejo/workflows/p8c-portal-forgejo-release.yml`
(проверено `diff` → IDENTICAL).

## 2. Проверенные offline pins (не повторение trust — только сверка)

Всё сходится без сети (см. `offline-verification.txt`, `pins.json`):

| Проверка | Результат |
|---|---|
| Source pin — full-tree sha256 (Python `sorted`, trailing `\n`) | MATCH (`e273368f…`) |
| Tools pin реализует все gate-режимы + CUE-роли (`tools-pin-check`) | `{"tools_pin": true}` |
| Template == опубликованный workflow | IDENTICAL |
| IMAGE == `portal/versions.lock:image.registry` (`lock-image-check`) | `{"lock_image_agreed": true}` |
| Workflow syntax (`check_forgejo_workflow_syntax.py`) | VERIFIED (4 jobs, 109 expressions) |
| Forgejo offline suite (gate 89 + integration 38 + owner barrier 50 … = 227) | 227 OK |
| cosign CLI flags + loader runtime v3.1.3 | 17 OK (no skips) |
| Публичные pins (`verify-pins.py --offline`) | go/buildkit/rootlesskit/syft/trivy/cosign + checkout/upload-artifact/login-action + postgres — 10/10 VERIFIED |

Публичные pins (из `portal/tools/pins.lock.json`):
- binaries: go 1.27.3, buildkit v0.34.0, rootlesskit v2.3.1, syft v1.55.0, trivy v0.76.0, cosign v3.1.3 (sha256 по каждой — в pins.lock.json);
- actions: checkout `11bd71901bbe5b1630ceea73d27597364c9af683` (v4.2.2), upload-artifact `65462800…` (v4.3.3), login-action `9780b0c…` (v3.3.0);
- images: postgres `17.10-bookworm@sha256:9b18b78397054fce88a9552e9d5a3ad5bb7fd258c5b3cc1c5028e46373d6ea8f`.

## 3. Допустимость keyless / SAN / CT

Механизм закреплён и fail-closed (review #95/#162/#168/#170/#189), НЕ ослаблен:

- **SAN** — буквальный `repo:aiopslab/otus-diplom:ref:refs/heads/main` (точное равенство,
  без regex/диагностики); `--certificate-identity` = этот литерал.
- **Audience** — литерал `sigstore` (`--oidc-client-id`, `OIDC_AUDIENCE`), иной → отказ.
- **Issuer** — точный `https://git.aiopslab.online/api/actions`.
- **CT** — гейт разбирает каждый сертификат/tlog-ключ, отказывает неподтверждённым
  TSA/CT-log additional services; keyless verify требует один SCT (`IgnoreSCT=false`);
  флаги обхода (`--insecure-ignore-sct`) запрещены.
- **Приватный trust chain** — только приватные Fulcio/Rekor/TUF (no public-sigstore
  fallback, enforced в коде); sign/attest через `--signing-config`+`--trusted-root`
  (cosign v3.1.3, `--use-signing-config` default true); verify через `--trusted-root`+`--rekor-url`.

Допустимость НА МОМЕНТ ПОДГОТОВКИ (по принятым #189 и #223):

| Аспект | Статус |
|---|---|
| Приватный Sigstore развёрнут live | ДА (#221/#223; якоря: fulcio-root `ddc5db37…`, fulcio-int `82ec9c20…`, rekor SPKI `04b682aa…`, keyId `BLaCqgvJHQ/DJhS4A/E6q8BP2sMYQNOeZkeU+bGXnhA=`) |
| SAN-выдача приватным Fulcio | **ARCHITECT DECISION REQUIRED** — Fulcio v1.10.2 `github-workflow` provider выдаёт SAN `https://github.com/<job_workflow_ref>` (GitHub-специфичен); Forgejo `sub` в custom extension, `--certificate-identity` его не проверяет (#189). Нужен кастомный identity provider / webhook / смена контракта. |
| CT (SCT) при keyless | **ARCHITECT DECISION REQUIRED** — keyless bundle требует один SCT; пустой `ctlogs`/Rekor это не отменяют (#189). |
| Keyless-выдача (N3) | live BLOCKED — требует OIDC-токен Forgejo Actions; тест без токена не выполнялся (#223). |

Итог: **первый B keyless НЕ допускается до разрешения SAN-выдачи и CT** — `oidc_trust_confirmed`
остаётся `false`, release job откажет fail-closed ДО build/push/sign. Кандидат предъявлен,
механизм цел, выдача ожидает ARCHITECT DECISION (отдельный наряд).

## 4. Эксклюзивный барьер до выдачи release job

Workflow `jobs.admission` (job (0)) на выделенном owner-контролируемом label
`otus-diplom-admission` (нет иного подходящего runner). Порядок:

1. ДО dispatch владелец **закрывает выдачу** по label `otus-diplom-admission` и
   подтверждает отсутствие активных/конкурирующих release-запусков.
2. Dispatch возвращает **201 + server `run_id`**; владелец формирует gate
   (`run_id` / `attempt=1`) и **PUT-ит** его (OWNER_GATE secret).
3. Только после подтверждённого PUT (201/204) владелец **снова открывает** выдачу.
4. `admission` job: `inputs.admission_confirmed == "true"`, иначе STOP.

`preflight` (и snapshot секрета OWNER_GATE) не может стартовать до прохождения
`admission` — барьер предшествует PickTask.

## 5. Порядок авторизованного запуска (точный, без угадывания ID)

Входы dispatch (workflow_dispatch):

- `apply_lock` = **false** (первый B — check-only; запись `images.lock` только в
  отдельном C-run с `reviewed_digest`).
- `admission_confirmed` = true (только после закрытия выдачи label + подтверждения
  «нет конкурирующих runs»).
- `oidc_trust_confirmed` = **false** (пока SAN/CT не разрешены — fail-closed).
- `reviewed_digest` = пусто (это run B, не C).

Привязка gate (одноразовая, строго по #93/#97):

- **`run_id`** — СЕРВЕРНЫЙ `github.run_id`, полученный из 201 ответа dispatch
  (`/api/v1/repos/{owner}/{repo}/actions/workflows/p8c-portal-forgejo-release.yml/dispatches`);
  **НЕ** `run_number` (последовательный счётчик, переиспользуется — не уникален).
- **`attempt=1`** — и `gate.attempt == 1` (int, не bool), и runtime `github.run_attempt == "1"`;
  иначе `single-attempt budget violated` → отказ. `run_attempt`/`GITHUB_RUN_ATTEMPT` обязательны.
- **`workflow_sha`** — НЕ `GITHUB_WORKFLOW_SHA` (в Forgejo 15.0.11 его нет/не тот);
  это OBSERVED blob `100eca2bb34041064d2539e7c5eeeb2ee66840b0`, вычисленный из точного
  dispatch-дерева (`github.sha`) по фиксированному пути
  `.forgejo/workflows/p8c-portal-forgejo-release.yml`. Тройная сверка: policy pin
  (`secrets.POLICY_WORKFLOW_SHA`) == owner document `workflow_sha` == OBSERVED blob.
- **`repository`/`ref`** — тройная сверка: POLICY (`aiopslab/otus-diplom` /
  `refs/heads/main`) == owner document == runtime `github.repository`/`github.ref`.
- **`owner`/`actor`** — `gitaiopslab` == runtime `github.actor` (не самозаявленное имя).
- **`mode=LIVE`**, `issued_at_utc` (не будущее, не истёкшее), `expiry_hours` ∈ [1,24].

При НЕСОВПАДЕНИИ любого значения (workflow_sha, run_id, attempt, repo/ref, actor,
отсутствие/истечение) — **STOP**, без rerun и без ослабления проверок.

## 6. Точный перечень действий авторизованного запуска

1. **Заменить плейсхолдеры** в `portal/tools/p8c-portal-forgejo-release.yml.template`
   и пере-публиковать (новый blob) в `.forgejo/workflows/p8c-portal-forgejo-release.yml`:
   - `<FORGEJO_CHECKOUT_SHA>` → `11bd71901bbe5b1630ceea73d27597364c9af683` (публичный pin, НЕ owner-секрет);
   - `<PRIVATE_FULCIO_URL_OWNER_SUPPLIED>` / `<PRIVATE_REKOR_URL_OWNER_SUPPLIED>` →
     адреса приватных Fulcio/Rekor (из live-контура #221/#223);
   - `<PRIVATE_TRUST_ROOT_SHA256_OWNER_SUPPLIED>` / `<PRIVATE_SIGNING_CONFIG_SHA256_OWNER_SUPPLIED>`
     → sha256 доверенного root-бандла и signing-config (аутентификация ДО применения).
   Пересчитать blob и sha256 рабочего файла; **выставить `POLICY_WORKFLOW_SHA` = новый blob**.
2. **Merge PR #167** (`engineer/165-first-b-san-pin`) в `main` — публикует workflow в
   `refs/heads/main`. (Альтернатива: merge не нужен, если публикация — отдельный commit на main;
   но workflow обязан оказаться в дереве `main`, где `github.sha` = dispatch-commit.)
3. **Секреты** (owner, out-of-band): `REGISTRY_USERNAME`, `REGISTRY_TOKEN`, `OWNER_GATE`,
   `POLICY_WORKFLOW_SHA`, `PRIVATE_TRUST_ROOT`, `PRIVATE_SIGNING_CONFIG`; runner `otus-diplom`
   и `otus-diplom-admission` зарегистрированы и online.
4. **Закрыть выдачу** label `otus-diplom-admission`; подтвердить «нет конкурирующих runs».
5. **Dispatch** `refs/heads/main`, `apply_lock=false`, `admission_confirmed=true`,
   `oidc_trust_confirmed=false`, `reviewed_digest` пуст → получить **201 + server `run_id`**.
6. **Сформировать OWNER_GATE** (одноразовый): `mode=LIVE`, `owner=gitaiopslab`,
   `repository=aiopslab/otus-diplom`, `ref=refs/heads/main`, `package`=IMAGE,
   `source_sha=4c09d6b…`, `tools_sha=365464c3…`, `workflow_sha`=OBSERVED blob,
   `run_id`=<server run_id из п.5> строкой, `attempt=1`, валидные `issued_at_utc`+`expiry_hours`.
   **PUT** в secret OWNER_GATE; подтвердить 201/204; **открыть выдачу**.
7. При любом несовпадении (workflow_sha / run_id / attempt / repo / ref / actor /
   expiry) — **STOP** (fail-closed), без rerun.
8. Результат вернуть: ссылку на run, run_id/attempt, статусы job, digest, доказательства
   sign/attest; секреты не публиковать. `images.lock` не менять (это C).

## 7. Находки (не скрываются)

- **`<FORGEJO_CHECKOUT_SHA>`** в workflow (8 вхождений) НЕ заменён — в отличие от
  `PINNED_TOOLS_SHA` (был `<FORGEJO_TOOLS_SHA>`, заменён в #169→#179). Это публичный pin,
  не owner-секрет; замена обязательна ДО первого run (п.6.1). Найдено сверкой, не изменялось
  (не менять blob кандидата без решения архитектора — см. §8).
- **POLICY_WORKFLOW_SHA устарел**: по #91 = `1805c93d…` (workflow #89 в main); кандидат
  несёт blob `100eca2bb…`. Требует обновления секрета при публикации.
- Rekor treeSize=1 (тестовая key-based подпись #221); в этом наряде запись не создавалась.

## 8. Границы (соблюдены)

- Без merge в main, dispatch/rerun, записи секретов, push образа, sign/attest, записи lock,
  мутации прода. Review trust (#165→#179) не повторялся.
- Операционный admission-барьер не помечен выполненным; keyless (oidc_trust_confirmed) = false.
- Кандидат-ветка (PR #167) и её workflow НЕ изменялись — зафиксирован blob
  `100eca2bb34041064d2539e7c5eeeb2ee66840b0`; подстановка плейсхолдеров (п.6.1) вынесена
  в наряд как действие авторизованного запуска и требует отдельной сверки blob после подстановки.

## 9. За владельца

- Единый кандидат первого B = PR #167 (`engineer/165-first-b-san-pin` @ `eefe3c28…`),
  консолидирующий #165→#179, на базе `main` @ `03a2af14…`; trust не пере-ревьюится.
- Публичные pins 10/10 VERIFIED; source/tools/policy/работый blob сверены (см. §2).
- `apply_lock=false`, серверный `run_id` (не `run_number`), `attempt=1`, одноразовый
  OWNER_GATE на `workflow_sha`+`run_id`; при несовпадении — STOP.
- Первый B keyless НЕ допускается до ARCHITECT DECISION по SAN-выдаче и CT (Fulcio
  github-workflow provider + SCT) — эскалация архитектору, не владельцу.

Raw transcript: `offline-verification.txt`; машиночитаемый кандидат: `pins.json`;
воспроизводимый прогон: `run-offline-verification.sh` (тот же каталог).
