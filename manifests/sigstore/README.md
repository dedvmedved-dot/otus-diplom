# Приватный Sigstore (Fulcio/Rekor/TUF) — пакет развёртывания

Роль: engineer. Наряд: #186 (rework #184 по review-185.md). Статус: **подготовка**
(см. `docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`). Развёртывание и живое
trust evidence — **BLOCKED** до admission с оператором по #162.

## Карта файлов

| Файл | Назначение |
|---|---|
| `values.yaml` | Значения Helm для umbrella chart **`scaffold` v0.6.125** (sigstore-scaffolding не существует) — приватный контур, Fulcio/Rekor/Trillian, без CT/TSA/live-TUF |
| `fulcio-config.yaml` | Конфигурация Fulcio: OIDC issuer + audience + граница выдачи + точный SAN |
| `signing-config.json.example` | Структура `signingconfig.v0.2` (эндпоинты) |
| `trusted-root.json.example` | Структура `trustedroot v0.1` (публичные корни, плейсхолдеры байтов) |
| `bootstrap.md` | Генерация корней (CA-профиль), изоляция root key, Rekor IDs, пиннинг ОБОИХ SHA-256 |
| `rollback.md` | Процедура отката (полная инвентаризация остатков, PVC/Jobs) |
| `trust-verification.md` | Проверка доверия cosign v3.1.3 (парные sign/attest/verify + N3/N4/N5) |
| `offline_verify.py` | Воспроизводимая офлайн-проверка пакета (см. ниже) |

## Зафиксированный allowlist (литералы)

- OIDC issuer: `https://git.aiopslab.online/api/actions`
- Audience: `sigstore`
- SAN / identity: `repo:aiopslab/otus-diplom:ref:refs/heads/main`

Граница выдачи: Fulcio `github-workflow` проверяет issuer+audience и выводит SAN из
`sub`; точный SAN накладывается гейтом на стороне ВЕРИФИКАЦИИ (точное равенство).
Подробности и решение архитектора при несовместимости — `fulcio-config.yaml`.

## Закреплённый chart и образы (НЕ «resolve at deploy time»)

- Chart: `scaffold` **0.6.125** (sigstore.github.io/helm-charts), digest
  `sha256:2f6b5f4da8d699ad57d4ef9604f88026b65f2a239ed0dbd415fa5f48c19da1e6`
- Subcharts: fulcio 2.11.7, rekor 1.8.15, trillian 0.5.0
- Образы (по digest) закреплены в `values.yaml`; офлайн-рендер проверяет
  фактические services/mounts/config и отсутствие ctlog/tsa/tuf.

## Состав (минимальный, без лишних сервисов)

- Fulcio (CA, короткоживущие сертификаты из OIDC-токена Forgejo Actions)
- Rekor (прозрачный журнал) + Trillian (бэкенд журнала)
- TUF — только корневой материал, распространяется статически (`trusted-root.json`)
- НЕ разворачивается: CT log, Timestamp Authority, живой TUF-сервер

## Предусловия развёртывания (все — действие оператора/владельца, НЕ инженера)

1. Согласованный контур: namespace `sigstore`, DNS-имена `fulcio.<контур>` /
   `rekor.<контур>`, ingress/LB (envoy-gateway или MetalLB) и TLS (cert-manager).
2. Утверждённая процедура `bootstrap.md` и назначенный держатель приватных ключей
   (root key изолируется от рабочего Secret).
3. Chart + образы закреплены (см. выше); рендер проверен офлайн (`offline_verify.py`).

## Порядок развёртывания (исполняет оператор после admission, НЕ этим нарядом)

1. Bootstrap корней (`bootstrap.md`) → приватные ключи (root — отдельно) +
   `trusted-root.json` + `signing-config.json`.
2. `helm upgrade --install sigstore sigstore/scaffold --version 0.6.125 -n sigstore -f values.yaml`
   (chart version + image digests закреплены).
3. Внеполосно зафиксировать repo secrets: `PRIVATE_TRUST_ROOT`,
   `PRIVATE_SIGNING_CONFIG`, `PRIVATE_TRUST_ROOT_SHA256`,
   `PRIVATE_SIGNING_CONFIG_SHA256`, `POLICY_WORKFLOW_SHA`.
4. Живая проверка доверия по `trust-verification.md` (позитив + отказ).

## Офлайн-проверка пакета (воспроизводимая)

`python3 offline_verify.py` в этом каталоге проверяет на текущем HEAD (без сети,
без кластера):

1. Рендер закреплённого chart (`helm template`, если chart доступен) → Fulcio/Rekor/
   Trillian присутствуют, ctlog/tsa/tuf отсутствуют, config/mounts корректны.
2. `fulcio-config.yaml` — граница выдачи (issuer/audience/type активны) и точный
   SAN-литерал как enforcement.
3. JSON-примеры — mediaType, ровно приватные origins, запрет `*.sigstore.dev`,
   пустые ctlogs/timestampAuthorities/tsaConfig (совместимость без CT).
4. Диагностика N3/N4a/N4b/N5 (offline): audience/identity/issuer точное сравнение,
   чужой-валидный root vs битый root, публичный origin ДО сети.
5. Secret-scan пакета (PEM/JWT/token) + `git diff --check`.

Это — НЕ live evidence (BLOCKED отдельно).

## Чего здесь НЕТ (намеренно)

- Приватных ключей, секретов, JWT, токенов, реальных корней/сертификатов.
- Копии шаблона workflow (`p8c-portal-forgejo-release.yml.template`) — не
  копируется и не считается активным.
- Публичных эндпоинтов `*.sigstore.dev` (fallback исключён).
