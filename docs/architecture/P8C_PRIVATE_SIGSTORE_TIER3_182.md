# P8C Tier 3 (#182) — приватный Sigstore (Fulcio/Rekor/TUF) для «Первого B»: подготовка конфигурации + trust evidence

Роль: engineer (Hermes). База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.
Основание: наряд архитектора #182 (Tier 3), решение владельца #162, передача #181.
Scope: **подготовить** конфигурацию развёртывания приватного Fulcio/Rekor/TUF,
процедуру отката и проверки доверия для cosign v3.1.3 в отдельной рабочей ветке.
Merge в `main`, dispatch/rerun, операции выпуска B и любые изменения инфраструктуры
— **НЕ выполняются** (не разрешены этим нарядом).

## Статус (честный результат)

Подготовительная часть — выполнена (конфигурация + откат + проверка доверия +
allowlist + исключение публичного fallback, без секретов/ключей/JWT).

Живое trust evidence (отпечатки публичных корней + положительная/отрицательная
проверка доверия против работающего сервиса) — **BLOCKED**, см. «Блокеры» ниже.
Offline-фикстуры (локально сгенерированные корни + прогон cosign офлайн) НЕ являются
доказательством работающего сервиса и в качестве такового не предъявляются.

## Что подготовлено (файлы этого PR)

Всё лежит в `manifests/sigstore/`:

| Файл | Назначение |
|---|---|
| `README.md` | Обзор пакета, карта файлов, порядок развёртывания, предусловия |
| `values.yaml` | Значения Helm (sigstore-scaffolding) — приватный контур, Fulcio/Rekor, без CT/TSA/live-TUF |
| `fulcio-config.yaml` | Конфигурация Fulcio: OIDC-issuer, audience, вывод SAN из `sub` |
| `signing-config.json.example` | Структура `signingconfig.v0.2` (эндпоинты приватных сервисов) |
| `trusted-root.json.example` | Структура `trustedroot v0.1` (публичные корни, плейсхолдеры байтов) |
| `bootstrap.md` | Генерация корней, хранение приватных ключей, пиннинг SHA-256 |
| `rollback.md` | Процедура отката развёртывания |
| `trust-verification.md` | Проверка доверия cosign v3.1.3 (позитив + отказ для неверной identity/issuer) |

Итоговый отчёт архитектора — этот файл (`docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`).

## Зафиксированный allowlist (литералы, без regex и плейсхолдеров)

| Параметр | Значение | Источник |
|---|---|---|
| OIDC issuer | `https://git.aiopslab.online/api/actions` | source-confirmed Forgejo Actions issuer (`forgejo_lock_gate.py:87` `FORGEJO_OIDC_ISSUER`) |
| Audience | `sigstore` | `forgejo_lock_gate.py:104` `OIDC_AUDIENCE`; `--oidc-client-id sigstore` |
| SAN / identity | `repo:aiopslab/otus-diplom:ref:refs/heads/main` | `forgejo_lock_gate.py:99` `WORKFLOW_IDENTITY` (формат `repo:{repository}:ref:{ref}`) |

Эти три значения НЕ параметризуются в конфигурации развёртывания — они вшиты
литералами в `fulcio-config.yaml`, в процедуру проверки доверия и сверяются гейтом
точным равенством (`identity_is_confirmed`, `issuer_is_confirmed`,
`audience_is_confirmed`).

Приватные эндпоинты Fulcio/Rekor — **параметры контура**, значения фиксируются при
admission с оператором (см. «Блокеры»). Плейсхолдеры в примерах —
`https://fulcio.sigstore.svc.cluster.local` / `https://rekor.sigstore.svc.cluster.local`
(внутрикластерные, НЕ публичные), а НЕ значения `*.sigstore.dev`.

## Исключение публичного fallback

Публичный Sigstore исключён тремя независимыми механизмами (наследуется из принятого
workflow #167/#169/#171, воспроизводится здесь на уровне развёртывания):

1. **Эндпоинты**: signing-config и trusted-root указывают ТОЛЬКО на приватные
   Fulcio/OIDC/Rekor. Любой хост `*.sigstore.dev` отбраковывается гейтом
   (`_PUBLIC_SIGSTORE_SUFFIX = ".sigstore.dev"`).
2. **Механизм cosign v3.1.3**: sign/attest используют `--signing-config` +
   `--trusted-root` (без `--fulcio-url`/`--rekor-url`/`--oidc-issuer` — в v3.1.3
   `--use-signing-config` по умолчанию true, и явные URL рядом с signing-config
   отвергаются). verify/verify-attestation используют `--rekor-url` +
   `--trusted-root` + литеральные identity/issuer.
3. **Дополнительные сервисы запрещены**: TSA (`tsaUrls`/`tsaConfig`) и CT log
   (`ctlogs`) отсутствуют/пусты — приватный контур одобряет только Fulcio/OIDC/Rekor.

## Компоненты приватного Sigstore (минимальный состав)

Одобренный состав (без лишних сервисов, в соответствии с решением #172/#174 —
«только Fulcio / OIDC / Rekor»):

- **Fulcio** — CA, выдаёт короткоживущие (≈10 мин) сертификаты подписи из OIDC-токена
  Forgejo Actions; SAN = `sub` токена (`repo:aiopslab/otus-diplom:ref:refs/heads/main`).
- **Rekor** — прозрачный журнал (transparency log); публичный ключ + `logId` входят в
  trusted-root; бэкенд — Trillian (log server + log signer).
- **Trillian** — бэкенд хранения журнала Rekor.
- **TUF** — НЕ разворачивается как живой сервер. Корневой материал TUF генерируется
  на bootstrap (`bootstrap.md`) и распространяется статически как `trusted-root.json`
  (внеполосный секрет `PRIVATE_TRUST_ROOT`), что соответствует принятому workflow.
- **НЕ разворачивается**: CT log, Timestamp Authority, отдельный живой TUF-сервер.

TLS для Fulcio/Rekor — через уже развёрнутый в кластере cert-manager (ns
`cert-manager`, 39d). Ingress — envoy-gateway/MetalLB по контуру (см. «Блокеры»).

## Согласованность с принятым workflow

Конфигурация развёртывания производит ровно те два артефакта, которые уже требует и
проверяет принятый гейт (`verify_keyless_trust_config`, `forgejo_lock_gate.py:1119`):

- `trusted-root.json` — mediaType `application/vnd.dev.sigstore.trustedroot+json;version=0.1`,
  один tlog (baseUrl=приватный Rekor, читаемый публичный ключ PKIX, `logId`) + один CA
  (uri=приватный Fulcio, непустая читаемая цепочка сертификатов); `ctlogs=[]`,
  `timestampAuthorities=[]`.
- `signing-config.json` — mediaType `application/vnd.dev.sigstore.signingconfig.v0.2+json`,
  `caUrls`=[Fulcio], `oidcUrls`=[issuer], `rekorTlogUrls`=[Rekor]; `tsaConfig={}` (без TSA).

Оба пинятся внеполосно (repo secrets `PRIVATE_TRUST_ROOT`, `PRIVATE_SIGNING_CONFIG`,
`PRIVATE_SIGNING_CONFIG_SHA256`, `POLICY_WORKFLOW_SHA`) — в Git попадают только
структуры-примеры с плейсхолдерами байтов, не приватные ключи и не реальные корни.

## Проверка доверия (cosign v3.1.3) — см. `trust-verification.md`

Формат команд (полностью совпадает с принятым workflow, см. `test_cosign_cli_flags.py`):

```
# sign / attest (приватный, без публичного fallback)
cosign sign --signing-config signing-config.json --trusted-root trusted-root.json \
  --new-bundle-format --oidc-client-id sigstore --yes <image@digest>

# verify (приватный, литеральные identity + issuer)
cosign verify \
  --certificate-identity "repo:aiopslab/otus-diplom:ref:refs/heads/main" \
  --certificate-oidc-issuer "https://git.aiopslab.online/api/actions" \
  --rekor-url "https://rekor.sigstore.svc.cluster.local" \
  --trusted-root trusted-root.json <image@digest>
```

Матрица «позитив / отказ» (identity, issuer, audience, trust) — в
`trust-verification.md`. Живой прогон против работающего сервиса — **BLOCKED**.

## Блокеры (требуемое действие владельца/оператора/архитектора)

1. **Нет согласованного с оператором контура.** Развёртывание инфраструктуры этим
   нарядом разрешено «только в согласованном с оператором контуре», а сам контур
   (namespace, DNS-имена Fulcio/Rekor, ingress/адреса) оператором ещё НЕ согласован —
   admission с оператором по #162 выполняет архитектор ОТДЕЛЬНО, после этого PR.
   Требуемое действие: оператор фиксирует контур (namespace `sigstore`, DNS-имена,
   ingress), архитектор подтверждает admission.
2. **Нет trust anchors.** Корни Fulcio (root/intermediate CA), ключ Rekor и, как
   следствие, `trusted-root.json`/`signing-config.json` ещё не сгенерированы, а
   решение о том, КТО генерирует и хранит приватные ключи (CA, Rekor), — владельца.
   Требуемое действие: владелец/оператор утверждает процедуру `bootstrap.md` и
   назначает держателя ключей; отпечатки публичных корней фиксируются ПОСЛЕ bootstrap.
3. **Следствие:** отпечатки публичных корней и живая проверка доверия (позитив/отказ)
   невозможны до снятия блокеров 1–2. Offline-фикстуры доказательством не считаются.

Пока блокеры 1–2 не сняты, `oidc_trust_confirmed` остаётся `false`, и принятый workflow
корректно отказывает fail-closed до push/sign (приватные материалы отсутствуют).

## Границы (соблюдены)

- Без merge в `main`, без dispatch/rerun, без операций выпуска B, без build/push/sign/attest/lock.
- Без изменений инфраструктуры (read-only проверка кластера: контекст
  `kubernetes-admin@pak-portal`, развёртываний Fulcio/Rekor/Trillian/TUF нет — «NONE FOUND»).
- Без копирования шаблона workflow и без трактовки его как активного.
- Секреты/JWT/приватные ключи в коммит не входят (только структуры-примеры с плейсхолдерами).

Head SHA этого PR сообщается внешне в issue для архитектора (этот файл предшествует
своему коммиту).
