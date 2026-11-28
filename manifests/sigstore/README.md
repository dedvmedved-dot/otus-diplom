# Приватный Sigstore (Fulcio/Rekor/TUF) — пакет развёртывания

Роль: engineer. Наряд: #182 (Tier 3, «Первый B»). Статус: **подготовка** (см.
`docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`). Развёртывание и живое
trust evidence — **BLOCKED** до admission с оператором по #162.

## Карта файлов

| Файл | Назначение |
|---|---|
| `values.yaml` | Значения Helm (sigstore-scaffolding) для приватного контура |
| `fulcio-config.yaml` | Конфигурация Fulcio: OIDC issuer + audience + вывод SAN |
| `signing-config.json.example` | Структура `signingconfig.v0.2` (эндпоинты) |
| `trusted-root.json.example` | Структура `trustedroot v0.1` (публичные корни, плейсхолдеры) |
| `bootstrap.md` | Генерация корней, хранение ключей, пиннинг SHA-256 |
| `rollback.md` | Процедура отката |
| `trust-verification.md` | Проверка доверия cosign v3.1.3 (позитив/отказ) |

## Зафиксированный allowlist (литералы)

- OIDC issuer: `https://git.aiopslab.online/api/actions`
- Audience: `sigstore`
- SAN / identity: `repo:aiopslab/otus-diplom:ref:refs/heads/main`

## Состав (минимальный, без лишних сервисов)

- Fulcio (CA, короткоживущие сертификаты из OIDC-токена Forgejo Actions)
- Rekor (прозрачный журнал) + Trillian (бэкенд журнала)
- TUF — только корневой материал, распространяется статически (`trusted-root.json`)
- НЕ разворачивается: CT log, Timestamp Authority, живой TUF-сервер

## Предусловия развёртывания (все — действие оператора/владельца, НЕ инженера)

1. Согласованный контур: namespace `sigstore`, DNS-имена `fulcio.<контур>` /
   `rekor.<контур>`, ingress/LB (envoy-gateway или MetalLB) и TLS (cert-manager).
2. Утверждённая процедура `bootstrap.md` и назначенный держатель приватных ключей.
3. Пиннутые образы Fulcio/Rekor/Trillian (версия + digest) — фиксируются при
   deploy из фактического upstream, НЕ «resolve at deploy time».

## Порядок развёртывания (исполняет оператор после admission, НЕ этим нарядом)

1. Bootstrap корней (`bootstrap.md`) → получаем приватные ключи (в Secret/внешний
   хранитель) + `trusted-root.json` + `signing-config.json`.
2. `helm upgrade --install sigstore sigstore/sigstore-scaffolding -n sigstore -f values.yaml`
   (chart version + image digests закреплены на шаге 3 предусловий).
3. Внеполосно зафиксировать repo secrets: `PRIVATE_TRUST_ROOT`,
   `PRIVATE_SIGNING_CONFIG`, `PRIVATE_SIGNING_CONFIG_SHA256`, `POLICY_WORKFLOW_SHA`.
4. Живая проверка доверия по `trust-verification.md` (позитив + отказ).

## Чего здесь НЕТ (намеренно)

- Приватных ключей, секретов, JWT, токенов, реальных корней/сертификатов.
- Копии шаблона workflow (`p8c-portal-forgejo-release.yml.template`) — не
  копируется и не считается активным.
- Публичных эндпоинтов `*.sigstore.dev` (fallback исключён).
