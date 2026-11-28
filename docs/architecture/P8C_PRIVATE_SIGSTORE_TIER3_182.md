# P8C Tier 3 (#182/#186/#188) — приватный Sigstore (Fulcio/Rekor/TUF) для «Первого B»: конфигурация выдачи + процедуры приватного trust

Роль: engineer (Hermes). База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.
Основание: наряд архитектора #182 (Tier 3), решение владельца #162, передача #181,
rework #186 (по review-185.md), **rework #188 (по review-187.md, пункты 1–5)**.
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

## Что исправлено в rework #186 (по review-185.md) — ИСТОРИЧЕСКАЯ сводка

> Пункт 1 этой таблицы содержал ложное утверждение «SAN выводится из `sub`» —
> опровергнуто по исходному коду в rework #188 (см. таблицу ниже).

| Пункт review | Исправление |
|---|---|
| 1. Точный SAN и граница выдачи | `fulcio-config.yaml`: граница выдачи (issuer/audience/type активны), SAN выводится из `sub`; точный SAN — enforcement на стороне verify гейтом (`identity_is_confirmed`, точное равенство). Fulcio `github-workflow` НЕ имеет per-subject allowlist — при требовании ограничения SAN на выдаче → ARCHITECT DECISION REQUIRED (гейт не ослабляется). |
| 2. Закреплённый Helm render | `values.yaml` переписан под реальный chart **`scaffold` v0.6.125** (имя `sigstore-scaffolding` не существует); chart + subcharts + образы закреплены по digest; офлайн-рендер проверяет фактические services/mounts/config и отсутствие ctlog/tsa/tuf. |
| 3. Секреты и scope | Без изменений (review-185 п.3: совпадений нет); secret-scan повторён на новом HEAD. |
| 4. Оба env SHA-256 + парные attest + N3/N4/N5 | `bootstrap.md` добавляет `PRIVATE_TRUST_ROOT_SHA256` (был пропущен) — оба SHA-256 из `env` шаблона (строки 176/180), содержимое из двух secrets. `trust-verification.md` даёт обе пары create/verify (spdxjson и slsaprovenance, каждая со своим `--predicate`); N3/N4a/N4b/N5 диагностичны без публичной сети. |
| 5. Bootstrap CA/ID + изоляция root key + rollback | `bootstrap.md`: промежуточный CA подписан с явным профилем `v3_ca` + проверка цепочки до тестового leaf; root private key изолирован от рабочего Secret; keyId ≠ treeID ≠ rootHash (keyId = base64(sha256(DER SPKI))). `rollback.md`: убран баг перенаправления `<fulcio-admin-secret>`, полная инвентаризация остатков релиза (PVC/Jobs/…) с проверкой rc API и защитой namespace. |

## Что исправлено в rework #188 (по review-187.md)

| Пункт review | Исправление |
|---|---|
| 1. Выдача и SAN | `fulcio-config.yaml`: снято ложное «SAN выводится из `sub`». По исходному коду Fulcio v1.10.2 (`pkg/identity/github/principal.go` `Embed`) SAN = URI `https://github.com/<job_workflow_ref>`, `sub` — в custom extension. Текущий provider НЕ допускается → **STOP, ARCHITECT DECISION REQUIRED** (кандидаты: кастомный identity provider / webhook / смена контракта identity / иной механизм). Гейт не ослабляется. |
| 2. CT-free | `trust-verification.md` §7: снято утверждение «верификация совместима без CT». По cosign v3.1.3 (`pkg/cosign/verify.go:258–265`) keyless bundle при `IgnoreSCT=false` требует один SCT; пустой `ctlogs`/Rekor этого не отменяют → **STOP, без флагов обхода**, ARCHITECT DECISION REQUIRED. |
| 3. Render wiring | `values.yaml`: имена Service `fulcio`/`rekor` (== approved origins); `createcerts.enabled: false`; Rekor file signer (`signer=/var/run/rekor-signer/rekor.key` + `signerFileSecretOptions`); `rekor.trillian.forceNamespace: sigstore`. `bootstrap.md` §4: Secret keys `private`/`cert`/`password` (ровно как монтирует chart). Сверено структурным рендером (services/mounts/signer/DNS/jobs). |
| 4. Негативные проверки | `offline_verify.py`: N3/N4a/N4b/N5 переписаны с «сравнения констант» на **реальный прогон закреплённого гейта** `forgejo_lock_gate.py keyless-trust-check` (SHA пина 365464c3) на сгенерированных fixtures с запретом сети (`unshare -n`), с разбором конкретной причины (POLICY vs PARSE vs AUTHENTICITY). N3 (выдача) — live BLOCKED. Render без `--chart-dir` — SKIP (не PASS), ненулевой exit. |
| 5. Rollback + env-пины | `rollback.md`: §3 останавливается на ошибке API (rc≠0), §7 различает CLEAN/PRESENT/API_ERROR (rc≠0 в двух последних), проверяются именованные объекты (не только label). `bootstrap.md` §5/§6: материалы — repo secrets, пины SHA-256 — env закреплённого blob (обновление = отдельное утверждение blob); отпечаток Rekor по DER, SHA-256 = 32 байта. |

## Воспроизводимые офлайн-проверки (ОТДЕЛЬНО от BLOCKED live evidence)

`manifests/sigstore/offline_verify.py` (без сети, без кластера, на новом HEAD;
запуск: `python3 offline_verify.py --chart-dir <scaffold> --gate-path <forgejo_lock_gate.py>`):

- FULCIO_CONFIG / ALLOWLIST — граница выдачи, точные литералы SAN/issuer/audience (точное равенство), наличие STOP.
- JSON_EXAMPLES — mediaType, ровно приватные origins, запрет `*.sigstore.dev`, пустые ctlogs/timestampAuthorities/tsaConfig.
- GATE_NEGATIVES — **реальный прогон закреплённого гейта** `keyless-trust-check` на сгенерированных fixtures (сеть запрещена `unshare -n`): позитив + N4a (POLICY) + N4b (PARSE) + N5 (POLICY) + SHA-mismatch (AUTHENTICITY) + чужой issuer (POLICY). N3 (выдача) — live BLOCKED.
- RENDER — `helm template` закреплённого `scaffold` chart: имена Service == approved origins (`fulcio`/`rekor`), Rekor file signer, trillian в `sigstore`, config.json смонтирован, CT отключён, единый namespace; без `--chart-dir` — SKIP.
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

**Граница выдачи (review-187 п.1):** Fulcio `github-workflow` проверяет на выдаче
(issuer, aud=ClientID, валидность токена), но SAN выдаёт как URI
`https://github.com/<job_workflow_ref>` (НЕ требуемый литерал), а `sub` — в custom
extension. Стандартный Fulcio НЕ выдаёт требуемый точный SAN. Точный SAN enforced
на стороне ВЕРИФИКАЦИИ (точное равенство) и cosign `--certificate-identity`.
Выдача требуемого SAN → **STOP, ARCHITECT DECISION REQUIRED**, гейт не ослабляется.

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

## Несовместимость (STOP — выносится архитектору, гейт НЕ ослабляется)

- **Точный SAN на выдаче (review-187 п.1)**: Fulcio `github-workflow` (v1.10.2)
  выдаёт URI-SAN `https://github.com/<job_workflow_ref>`, а НЕ требуемый литерал
  `repo:aiopslab/otus-diplom:ref:refs/heads/main`. Verify-only enforcement не
  ограничивает выдачу и не делает корректный сертификат возможным. Текущий
  provider НЕ допускается → ARCHITECT DECISION REQUIRED (кастомный identity
  provider / admission webhook / смена контракта identity / иной механизм подписи).
- **CT-free (review-187 п.2)**: cosign v3.1.3 при keyless bundle и
  `IgnoreSCT=false` ТРЕБУЕТ один SCT; пустой `ctlogs` этого не отменяет, Rekor не
  заменяет. Без CT log штатная верификация keyless bundle НЕсовместима; флаги
  обхода (`--insecure-ignore-sct`/`IgnoreSCT=true`) запрещены → ARCHITECT DECISION
  REQUIRED (частный CT log / иной механизм подписи / иной контракт верификации).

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
