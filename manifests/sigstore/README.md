# Приватный Sigstore (Fulcio/Rekor/TUF) — пакет развёртывания

Роль: engineer. Наряд: #192 (rework #184 по review-191.md). Статус: **подготовка**
(см. `docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`). Развёртывание и живое
trust evidence — **BLOCKED** до admission с оператором по #162.

## Карта файлов

| Файл | Назначение |
|---|---|
| `values.yaml` | Значения Helm для umbrella chart **`scaffold` v0.6.125** — приватный контур, Fulcio/Rekor/Trillian, без CT/TSA/live-TUF; имена Service `fulcio`/`rekor` РАВНЫ approved origins; Rekor — file signer; trillian в `sigstore` |
| `fulcio-config.yaml` | Конфигурация Fulcio: OIDC issuer + audience + граница выдачи + точный SAN; **STOP по выдаче SAN** (github-workflow не выдаёт требуемый SAN) |
| `signing-config.json.example` | Структура `signingconfig.v0.2` (эндпоинты) |
| `trusted-root.json.example` | Структура `trustedroot v0.1` (публичные корни, плейсхолдеры байтов) |
| `bootstrap.md` | Генерация корней (CA-профиль), изоляция root key, Rekor IDs, пиннинг (материалы vs env-пины) |
| `rollback.md` | Процедура отката (fail-closed инвентаризация, CLEAN/PRESENT/API_ERROR, именованные объекты) |
| `rollback-inventory.sh` | **Единственный** исполняемый источник inventory (RELEASE/NS/KUBECTL/LABEL/NAMED_SECRETS/NAMED_OBJECTS/INVENTORY_KINDS); подключается через `.` в §2, §3 и §7 |
| `rollback-residue-check.sh` | Канонический скрипт §7 rollback.md (подтверждение отсутствия остатков), прогоняется офлайн-проверкой с kubectl-заглушкой и в чистом shell |
| `trust-verification.md` | Проверка доверия cosign v3.1.3 (парные sign/attest/verify + матрица P1/N1–N6; STOP по CT) |
| `offline_verify.py` | Воспроизводимая офлайн-проверка пакета, включая прогон ЗАКРЕПЛЁННОГО гейта (см. ниже) |
| `https/` | **Наряд #203 (spec #200)**: HTTPS-маршрут Fulcio/Rekor/trust + публикация публичных якорей `/anchors/<version>/` (снимает STOP «HTTPS-маршрут» ниже); применение BLOCKED до ответа владельца в PR #198 |

## Зафиксированный allowlist (литералы)

- OIDC issuer: `https://git.aiopslab.online/api/actions`
- Audience: `sigstore`
- SAN / identity: `repo:aiopslab/otus-diplom:ref:refs/heads/main`

Граница выдачи: Fulcio `github-workflow` проверяет issuer+audience, но SAN выдаёт
как URI `https://github.com/<job_workflow_ref>` (НЕ требуемый литерал). Точный
SAN enforced на стороне верификации (точное равенство). **Выдача требуемого SAN
стандартным Fulcio невозможна — STOP, ARCHITECT DECISION REQUIRED**
(`fulcio-config.yaml`); гейт не ослабляется.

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

## Wiring (review-187 п.3 — сверено офлайн-рендером)

- Имена Service `fulcio` / `rekor` (namespace `sigstore`) → DNS
  `fulcio.sigstore.svc.cluster.local` / `rekor.sigstore.svc.cluster.local`
  РАВНЫ approved origins из signing-config/trusted-root/гейта.
- Fulcio Secret `fulcio-server-secret` (создаёт bootstrap.md): keys
  `private` (intermediate key), `cert` (chain int+root), `password` — ровно те,
  что монтирует chart. `createcerts` отключён (иначе перезапишет CA).
- Rekor подписывает журнал **file signer** из Secret `rekor-signer`
  (`--rekor_server.signer=/var/run/rekor-signer/rekor.key`), НЕ `memory`.
- Trillian адреса (`init`/`--trillian_log_server.address`/`--admin_server`) в
  namespace `sigstore` (`trillian-logserver.sigstore`), НЕ `trillian-system`.

## Предусловия развёртывания (все — действие оператора/владельца, НЕ инженера)

1. Согласованный контур: namespace `sigstore`, DNS-имена `fulcio.<контур>` /
   `rekor.<контур>`, ingress/LB (envoy-gateway или MetalLB) и TLS (cert-manager).
2. Утверждённая процедура `bootstrap.md` и назначенный держатель приватных ключей
   (root key изолируется от рабочего Secret).
3. Chart + образы закреплены (см. выше); рендер проверен офлайн (`offline_verify.py`).
4. Решение архитектора по STOP (SAN-выдача и CT-free) — см. ниже.

## STOP (review-187 п.1/п.2 + review-189 п.2 — НЕ ослабление политики)

- **SAN-выдача**: стандартный Fulcio `github-workflow` НЕ выдаёт требуемый SAN
  (`repo:aiopslab/otus-diplom:ref:refs/heads/main`), а URI-SAN
  `https://github.com/<job_workflow_ref>`. Verify-only enforcement не ограничивает
  выдачу. → ARCHITECT DECISION REQUIRED.
- **CT-free**: cosign v3.1.3 при keyless bundle и `IgnoreSCT=false` требует SCT;
  пустой `ctlogs` этого не отменяет, Rekor не заменяет. Без CT log штатная
  верификация несовместима; флаги обхода запрещены. → ARCHITECT DECISION REQUIRED.
- **HTTPS-маршрут** (review-189 п.2): Services `fulcio`/`rekor` рендерятся
  HTTP-only (порт 80 → targetPort 5555/3000), порта 443/TLS нет; Ingress
  `fulcio.<contour>`/`rekor.<contour>` → порт 80, `tls: []`. Approved origins
  `https://*.svc.cluster.local` требуют терминации TLS на `.svc.cluster.local`,
  которая здесь не задана и не проверяется. → ARCHITECT DECISION REQUIRED;
  HTTP или смена origins НЕ разрешаются. Статический wiring сверяется офлайн,
  проверка TLS — отдельно (live BLOCKED).

## Порядок развёртывания (исполняет оператор после admission, НЕ этим нарядом)

1. Bootstrap корней (`bootstrap.md`) → приватные ключи (root — отдельно) +
   `trusted-root.json` + `signing-config.json`.
2. `helm upgrade --install sigstore sigstore/scaffold --version 0.6.125 -n sigstore -f values.yaml`
   (chart version + image digests закреплены).
3. Внеполосно зафиксировать repo secrets (материалы `PRIVATE_TRUST_ROOT`,
   `PRIVATE_SIGNING_CONFIG`) и env-пины blob (`PRIVATE_TRUST_ROOT_SHA256`,
   `PRIVATE_SIGNING_CONFIG_SHA256`) + `POLICY_WORKFLOW_SHA`.
4. Живая проверка доверия по `trust-verification.md` (позитив + отказ).

## Офлайн-проверка пакета (воспроизводимая)

`python3 offline_verify.py --chart-dir <scaffold> --gate-path <forgejo_lock_gate.py>`
проверяет на текущем HEAD (без сети, без кластера):

1. `FULCIO_CONFIG` / `ALLOWLIST` — граница выдачи, точные литералы, наличие STOP.
2. `JSON_EXAMPLES` — mediaType, ровно приватные origins, пустые ctlogs/tsa.
3. `GATE_NEGATIVES` — **прогон ЗАКРЕПЛЁННОГО гейта** `keyless-trust-check`
   (blob `git hash-object` == `2e425cca…` сверяется ДО запуска) на сгенерированных
   fixtures с **подтверждённым** запретом сети (`unshare -n`, иначе
   `strace -e inject=socket/connect=EPERM`; без подтверждения — SKIP, не PASS):
   позитив + N4a (POLICY: чужой **trusted-root CA URI**, signing config остаётся
   положительным → точная причина `trusted root CA URI is not the approved
   private Fulcio origin`), N4b (PARSE: битый cert), N5 (POLICY: публичный
   origin), SHA-mismatch (AUTHENTICITY), чужой issuer (POLICY). N3 (выдача) —
   LIVE BLOCKED, офлайн не проверяется.
4. `RENDER` — `helm template` закреплённого chart, разбор **по kind/namespace/name**:
   имена Service == origins (fulcio/rekor в ns `sigstore`), порты 80→5555/3000,
   Secret/config-проекции **связаны с конкретными volumes И контейнерами**
   (`fulcio-cert`→secret `fulcio-server-secret` (private/cert) монтируется
   контейнером `fulcio` в `/var/run/fulcio-secrets`; `fulcio-config`→configMap
   `fulcio-config` монтируется в `/etc/fulcio-config`; `rekor-signer-volume`→secret
   `rekor-signer` (rekor.key) монтируется контейнером `rekor-server` в
   `/var/run/rekor-signer`), **точные** args (элементное равенство:
   `--ct-log-url=` пустое, `--config-path=…`, `--rekor_server.signer=…`, ТОЧНЫЕ
   Trillian-эндпоинты `--trillian_log_server.address=trillian-logserver.sigstore` и
   `.port=8091`), trillian в `sigstore` (нет `trillian-system`), НЕТ createcerts,
   НЕТ ctlog/tsa/tuf, единый namespace. **HTTPS-маршрут — явный STOP** (порта
   443/TLS нет), отделён от статического wiring. **Без `--chart-dir` — SKIP.**
5. `RENDER_NEGATIVES` — три мутации рендера (удалить mount `rekor-signer-volume` у
   `rekor-server`; удалить config-mount у `fulcio`; заменить `--ct-log-url=` на
   `--ct-log-url=https://ct.invalid`) подаются в ТУ ЖЕ `_render_checks` — каждая
   даёт FAIL ровно по целевому признаку (review-191).
6. `ROLLBACK` — прогон канонического `rollback-residue-check.sh` (§7 rollback.md)
   с kubectl-заглушкой: **точный rc** CLEAN=0 / одиночный Secret PRESENT=1 /
   ошибки list и named-get API_ERROR=2; затем в чистом shell БЕЗ kubectl —
   API_ERROR (rc=127, НЕ CLEAN); и документированные §2/§3/§7 команды из чистого
   shell по отдельности (§2 → точный argv `-n sigstore uninstall sigstore` с
   подставным helm; §3 → INVENTORY API ERROR; §7 → API_ERROR).
7. `SECRET_SCAN` — PEM/JWT/token отсутствуют.

Отсутствие `--chart-dir`/`--gate-path` даёт статус **SKIP** и ненулевой exit
(INCOMPLETE), а НЕ зелёный PASS. Это — НЕ live evidence (BLOCKED отдельно).

## Чего здесь НЕТ (намеренно)

- Приватных ключей, секретов, JWT, токенов, реальных корней/сертификатов.
- Копии шаблона workflow (`p8c-portal-forgejo-release.yml.template`) — не
  копируется и не считается активным.
- Публичных эндпоинтов `*.sigstore.dev` (fallback исключён).
