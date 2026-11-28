# P8C Tier 3 (#182/#186) — приватный Sigstore (Fulcio/Rekor/TUF) для «Первого B»: конфигурация выдачи + процедуры приватного trust

Роль: engineer (Hermes). База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.
Основание: наряд архитектора #182 (Tier 3), решение владельца #162, передача #181,
**rework #186 по решению архитектора review-185.md (пункты 1–5)**.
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

## Что исправлено в rework #186 (по review-185.md)

| Пункт review | Исправление |
|---|---|
| 1. Точный SAN и граница выдачи | `fulcio-config.yaml`: граница выдачи (issuer/audience/type активны), SAN выводится из `sub`; точный SAN — enforcement на стороне verify гейтом (`identity_is_confirmed`, точное равенство). Fulcio `github-workflow` НЕ имеет per-subject allowlist — при требовании ограничения SAN на выдаче → ARCHITECT DECISION REQUIRED (гейт не ослабляется). |
| 2. Закреплённый Helm render | `values.yaml` переписан под реальный chart **`scaffold` v0.6.125** (имя `sigstore-scaffolding` не существует); chart + subcharts + образы закреплены по digest; офлайн-рендер проверяет фактические services/mounts/config и отсутствие ctlog/tsa/tuf. |
| 3. Секреты и scope | Без изменений (review-185 п.3: совпадений нет); secret-scan повторён на новом HEAD. |
| 4. Оба env SHA-256 + парные attest + N3/N4/N5 | `bootstrap.md` добавляет `PRIVATE_TRUST_ROOT_SHA256` (был пропущен) — оба SHA-256 из `env` шаблона (строки 176/180), содержимое из двух secrets. `trust-verification.md` даёт обе пары create/verify (spdxjson и slsaprovenance, каждая со своим `--predicate`); N3/N4a/N4b/N5 диагностичны без публичной сети. |
| 5. Bootstrap CA/ID + изоляция root key + rollback | `bootstrap.md`: промежуточный CA подписан с явным профилем `v3_ca` + проверка цепочки до тестового leaf; root private key изолирован от рабочего Secret; keyId ≠ treeID ≠ rootHash (keyId = base64(sha256(DER SPKI))). `rollback.md`: убран баг перенаправления `<fulcio-admin-secret>`, полная инвентаризация остатков релиза (PVC/Jobs/…) с проверкой rc API и защитой namespace. |

## Воспроизводимые офлайн-проверки (ОТДЕЛЬНО от BLOCKED live evidence)

`manifests/sigstore/offline_verify.py` (без сети, без кластера, на новом HEAD):

- FULCIO_CONFIG / ALLOWLIST — граница выдачи и точные литералы SAN/issuer/audience (точное равенство).
- JSON_EXAMPLES — mediaType, ровно приватные origins, запрет `*.sigstore.dev`, пустые ctlogs/timestampAuthorities/tsaConfig (совместимость без CT).
- N3/N4a/N4b/N5 — offline-диагностика: чужой audience/identity/issuer, валидный чужой root vs битый root, публичный origin ДО сети.
- RENDER — `helm template` закреплённого `scaffold` chart: fulcio/rekor/trillian присутствуют, ctlog/tsa/tuf отсутствуют, config.json смонтирован, CT отключён, единый namespace.
- SECRET_SCAN — PEM/JWT/token отсутствуют.

Это НЕ live evidence; живая проверка остаётся BLOCKED (см. «Блокеры»).

## Что подготовлено (файлы этого PR)

Всё лежит в `manifests/sigstore/`:

| Файл | Назначение |
|---|---|
| `README.md` | Обзор пакета, карта файлов, порядок развёртывания, предусловия |
| `values.yaml` | Значения Helm для `scaffold` v0.6.125 — приватный контур, Fulcio/Rekor/Trillian, без CT/TSA/live-TUF |
| `fulcio-config.yaml` | Конфигурация Fulcio: граница выдачи + точный SAN (enforcement на verify) |
| `signing-config.json.example` | Структура `signingconfig.v0.2` (эндпоинты) |
| `trusted-root.json.example` | Структура `trustedroot v0.1` (публичные корни, плейсхолдеры байтов) |
| `bootstrap.md` | Генерация корней (CA-профиль), изоляция root key, Rekor IDs, пиннинг ОБОИХ SHA-256 |
| `rollback.md` | Процедура отката (полная инвентаризация остатков, PVC/Jobs) |
| `trust-verification.md` | Проверка доверия cosign v3.1.3 (парные sign/attest/verify + N3/N4/N5) |
| `offline_verify.py` | Воспроизводимая офлайн-проверка пакета |

## Зафиксированный allowlist (литералы, без regex и плейсхолдеров)

| Параметр | Значение | Источник |
|---|---|---|
| OIDC issuer | `https://git.aiopslab.online/api/actions` | source-confirmed Forgejo Actions issuer (`forgejo_lock_gate.py:87` `FORGEJO_OIDC_ISSUER`) |
| Audience | `sigstore` | `forgejo_lock_gate.py:104` `OIDC_AUDIENCE`; `--oidc-client-id sigstore` |
| SAN / identity | `repo:aiopslab/otus-diplom:ref:refs/heads/main` | `forgejo_lock_gate.py:99` `WORKFLOW_IDENTITY` (формат `repo:{repository}:ref:{ref}`) |

Эти три значения НЕ параметризуются: вшиты литералами в `fulcio-config.yaml`, в
процедуру проверки доверия и сверяются гейтом точным равенством
(`identity_is_confirmed`, `issuer_is_confirmed`, `audience_is_confirmed`).

**Граница выдачи (важно):** Fulcio `github-workflow` проверяет на выдаче только
(issuer, aud=ClientID, валидность токена) и выводит SAN из `sub`; per-subject
allowlist в Fulcio v1.10.2 отсутствует. Точный SAN накладывается гейтом на
стороне ВЕРИФИКАЦИИ (точное равенство) и cosign `--certificate-identity`. Если
требуется ограничение SAN на стороне ВЫДАЧИ — `ARCHITECT DECISION REQUIRED`,
гейт не ослабляется.

## Исключение публичного fallback

Публичный Sigstore исключён тремя независимыми механизмами (наследуется из принятого
workflow #167/#169/#171, воспроизводится здесь на уровне развёртывания):

1. **Эндпоинты**: signing-config и trusted-root указывают ТОЛЬКО на приватные
   Fulcio/OIDC/Rekor. Любой хост `*.sigstore.dev` отбраковывается гейтом
   (`_PUBLIC_SIGSTORE_SUFFIX = ".sigstore.dev"`).
2. **Механизм cosign v3.1.3**: sign/attest используют `--signing-config` +
   `--trusted-root` (без явных URL — в v3.1.3 `--use-signing-config` по умолчанию
   true, и явные URL рядом с signing-config отвергаются). verify/verify-attestation
   используют `--rekor-url` + `--trusted-root` + литеральные identity/issuer.
3. **Дополнительные сервисы запрещены**: TSA (`tsaConfig` пуст) и CT log
   (`ctlogs` пуст, Fulcio `disable_ct_log: true`) — приватный контур одобряет
   только Fulcio/OIDC/Rekor.

## Компоненты приватного Sigstore (минимальный состав)

Одобренный состав (без лишних сервисов, в соответствии с решением #172/#174 —
«только Fulcio / OIDC / Rekor»):

- **Fulcio** — CA, выдаёт короткоживущие (≈10 мин) сертификаты подписи из OIDC-токена
  Forgejo Actions; SAN = `sub` токена (`repo:aiopslab/otus-diplom:ref:refs/heads/main`).
- **Rekor** — прозрачный журнал (transparency log); публичный ключ + `logId` входят в
  trusted-root; бэкенд — Trillian (log server + log signer).
- **Trillian** — бэкенд хранения журнала Rekor.
- **TUF** — НЕ разворачивается как живой сервер. Корневой материал распространяется
  статически как `trusted-root.json` (внеполосный секрет `PRIVATE_TRUST_ROOT`).
- **НЕ разворачивается**: CT log, Timestamp Authority, отдельный живой TUF-сервер.

TLS для Fulcio/Rekor — через уже развёрнутый в кластере cert-manager. Ingress —
envoy-gateway/MetalLB по контуру (см. «Блокеры»).

## Согласованность с принятым workflow

Конфигурация развёртывания производит ровно те два артефакта, которые уже требует и
проверяет принятый гейт (`verify_keyless_trust_config`):

- `trusted-root.json` — mediaType `application/vnd.dev.sigstore.trustedroot+json;version=0.1`,
  один tlog (baseUrl=приватный Rekor, читаемый публичный ключ PKIX, `logId`=base64(sha256(DER SPKI))) + один CA
  (uri=приватный Fulcio, цепочка int+root); `ctlogs=[]`, `timestampAuthorities=[]`.
- `signing-config.json` — mediaType `application/vnd.dev.sigstore.signingconfig.v0.2+json`,
  `caUrls`=[Fulcio], `oidcUrls`=[issuer], `rekorTlogUrls`=[Rekor]; `tsaConfig={}` (без TSA).

Оба пинятся внеполосно: содержимое из repo secrets `PRIVATE_TRUST_ROOT`,
`PRIVATE_SIGNING_CONFIG`; **оба** SHA-256 (`PRIVATE_TRUST_ROOT_SHA256`,
`PRIVATE_SIGNING_CONFIG_SHA256`) из `env` принятого шаблона
(`portal/tools/p8c-portal-forgejo-release.yml.template`, строки 176/180), сверяются
гейтом `--trust-root-sha256` / `--signing-config-sha256` (строки 522/524).
В Git попадают только структуры-примеры с плейсхолдерами байтов.

## Проверка доверия (cosign v3.1.3) — см. `trust-verification.md`

Парные create/verify для ОБЕИХ аттестаций (spdxjson и slsaprovenance, каждая со
своим `--predicate`), plus verify подписи. Матрица P1/N1–N6 с offline-диагностикой
N3/N4a/N4b/N5 — в `trust-verification.md`. Живой прогон — **BLOCKED**.

## Блокеры (требуемое действие владельца/оператора/архитектора)

1. **Нет согласованного с оператором контура.** Развёртывание инфраструктуры этим
   нарядом разрешено «только в согласованном с оператором контуре», а сам контур
   (namespace, DNS-имена Fulcio/Rekor, ingress/адреса) оператором ещё НЕ согласован —
   admission с оператором по #162 выполняет архитектор ОТДЕЛЬНО, после этого PR.
2. **Нет trust anchors.** Корни Fulcio (root/intermediate CA), ключ Rekor и, как
   следствие, `trusted-root.json`/`signing-config.json` ещё не сгенерированы;
   решение о том, КТО генерирует и хранит приватные ключи, — владельца.
3. **Следствие:** отпечатки публичных корней и живая проверка доверия (позитив/отказ)
   невозможны до снятия блокеров 1–2. Offline-фикстуры доказательством не считаются.

## Несовместимость (выносится архитектору, гейт НЕ ослабляется)

- **Точный SAN на выдаче**: Fulcio `github-workflow` (v1.10.2) не поддерживает
  per-subject allowlist; точный SAN enforced на verify. Если требуется ограничение
  на выдаче — `ARCHITECT DECISION REQUIRED`.
- **Требования CT**: приватный контур не разворачивает CT log (Fulcio
  `disable_ct_log`, `ctlogs=[]`). Штатная верификация без CT совместима (см.
  `trust-verification.md` §7). Если архитектор требует обязательный CT — это
  несовместимо с минимальным приватным контуром → `ARCHITECT DECISION REQUIRED`.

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
