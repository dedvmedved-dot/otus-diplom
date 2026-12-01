# P8C #320 — готовность CT/SCT и OIDC к первой подписи Portal MVP

Роль: engineer (`hermes-5.187.1.37-engineer`). Наряд: #319
(`docs/p8/orders/319.md`, commit `e13c3f0ccc1548ef29a8d5bad8f3e6a4533867c3`), задача #320.
Шаг 2 из #284, выполнен НЕЗАВИСИМО от слияния #308.

Границы соблюдены: читались только несекретные объекты кластера (Deployment,
ConfigMap, Service, Gateway/HTTPRoute, SecurityPolicy) и репозиторий на
зафиксированных SHA. Secret не читались, сертификат не выдавался, подпись не
выполнялась, workflow не запускался, образ не публиковался, деплой/apply не
выполнялись. Подготовленный diff **не применён**.

## 1. Итоговый вердикт

**NOT_READY** — первая подпись Portal MVP невозможна в текущем состоянии
контура. Причин две, они независимы:

- **B1 «CT отсутствует»**: Fulcio запущен с пустым `--ct-log-url=`, в контуре
  нет ни одного workload/Service CT log, в опубликованных якорях нет роли
  `ctlog`. Сертификат будет выдан **без SCT**, а штатная keyless-верификация
  cosign v3.1.3 (`IgnoreSCT=false`) без SCT отказывает. Флаги обхода
  (`--insecure-ignore-sct`) запрещены.
- **B2 «выдача требуемого SAN не сконфигурирована»**: в `fulcio-config`
  стоит `Type: github-workflow`, который требует GitHub-специфичные claims
  (в токене Forgejo их нет: `job_workflow_ref` отсутствует) и выдал бы SAN
  `https://github.com/...`, а не требуемый литерал. Провайдер `forgejo-subject`
  **уже находится в развёрнутом образе** (цепочка #248 → #254/#255 → #281 →
  #304), но не активирован конфигурацией.

Дополнительные предусловия (не блокеры конфигурации, но блокеры запуска):
Portal-образ не опубликован (digest `NOT_VERIFIED`), а маршрут к sigstore
origins из позиции запуска не подтверждён (см. §4).

Что **готово** и подтверждено в рабочем контуре: OIDC issuer Forgejo
(discovery 200, точный issuer и набор claims), Fulcio/Rekor/Trillian подняты
и Ready, якоря Fulcio root/intermediate/Rekor опубликованы и их байты сверены
с манифестом (3/3 MATCH), HTTPS-маршруты `fulcio/rekor/trust.demo-pak.test`
приняты Gateway'ем.

`digest` Portal остаётся **NOT_VERIFIED** до фактической подписи и проверки —
этот наряд его не меняет.

## 2. Таблица «ожидание / наблюдение / источник»

| # | Свойство | Ожидание (по принятому контракту) | Наблюдение (факт) | Источник |
|---|---|---|---|---|
| 1 | digest Portal MVP | `git.aiopslab.online/aiopslab/otus-diplom-portal@sha256:83f65aefccd9b6dbbbcef041ed819392e2633abdf6c4369b41229eeef4d36846` — единственный допустимый предмет подписи; в lock — `VERIFIED` только после подписи и двух attestation | `portal/versions.lock: image.digest: NOT_VERIFIED`; `portal/manifests/deployment.yaml` содержит `@sha256:REPLACE_WITH_VERIFIED_DIGEST` (строки 33 и 173); в ns `portal` нет Deployment/StatefulSet приложения Portal (жив только кластер CNPG `portal-db-1..3` с сервисами `portal-db-r/-ro/-rw`); образ в registry не оставлен (#231: throwaway-тег удалён). Анонимный `HEAD /v2/aiopslab/otus-diplom-portal/manifests/{latest,candidate,main}` → **401** (пакет приватный, наличие digest без credentials не наблюдается) | PR#232 head `286381058803c4a64a935ab90bb027682089b702`: `evidence/P8/20261129T235745Z-task-p8c-r1-portal-mvp/15-image-digests.json` (blob `2b148ae89406ac722846d55d4883cb19698ec781`) и `result.md`; live: `evidence/…-320-…/10-live-contour.txt`, `11-live-https-oidc-registry.txt` |
| 2 | issuer (OIDC) | `iss` = `https://git.aiopslab.online/api/actions` (точное равенство), `aud` = `sigstore` | **Совпадает.** Discovery `GET /api/actions/.well-known/openid-configuration` → 200; `issuer=https://git.aiopslab.online/api/actions`, `jwks_uri=…/.well-known/keys`. Fulcio `IssuerURL`/`ClientID` в CM = те же значения | live: `11-live-https-oidc-registry.txt`; CM: `10-live-contour.txt` |
| 3 | SAN сертификата | литерал `repo:aiopslab/otus-diplom:ref:refs/heads/main` (OtherName SAN, без regex и без URI-конструирования), плюс привязка к workflow: `workflow=p8c-portal-forgejo-release.yml`, `workflow_ref=aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main` | **Не выполняется.** В CM `Type: github-workflow`, пины `Subject/Workflow/WorkflowRef` отсутствуют (`pinned Subject=False Workflow=False WorkflowRef=False`). В id_token Forgejo `job_workflow_ref` **отсутствует** (claims: `workflow`, `workflow_ref` — есть), т.е. штатный провайдер выдачу отвергнет | live CM + discovery; контракт: PR#243 head `45fbe2f3e155e1d46c29656396d2714bb7709a7b` (`§43`/`§44`); реализация: PR#249 head `d846a1f311762f908e5faf66c52b139ecc45a204` |
| 4 | Fulcio → CT | непустой `--ct-log-url`; каждый выданный сертификат несёт SCT | **Отсутствует.** Аргумент `--ct-log-url=` (пустой) у Deployment `sigstore/fulcio` (revision 2, образ `…/aiopslab/fulcio:v1.10.2@sha256:f268bfac…45168`, pod Ready, restarts=0) | live: `10-live-contour.txt` (args) |
| 5 | CT log в контуре | развёрнутый ctfe + дерево в Trillian + ключ журнала | **Отсутствует полностью.** 25 workload'ов в 12 namespaces, ни одного с `ctlog`/`ctfe`; в `sigstore` нет Service ctlog; Job createctconfig/createtree не существуют | live: `10-live-contour.txt` (inventory) |
| 6 | открытый ключ CT (якорь) | роль `ctlog` в `trust-anchors` + `v1/manifest.json` (SPKI, `derSha256Fingerprint`, `logId.keyId`, `baseUrl` одобренного origin) | **Отсутствует.** Манифест содержит ровно 3 роли: `fulcio-root`, `fulcio-intermediate`, `rekor`. Байты CM сверены с манифестом: 3/3 MATCH — механизм публикации исправен, но якоря CT нет, потому что нет ключа | live: CM `trust-anchors` (`10-live-contour.txt`) |
| 7 | Rekor | развёрнутый Rekor, ключ заякорен, дерево существует, origin одобрен | **Готов.** Deployment `rekor` `ghcr.io/sigstore/rekor/rekor-server:v1.6.5@sha256:29ee6c1e…5090`, общий Trillian `trillian-logserver.sigstore:8091`, `treeID=2285622714593126149` (CM `rekor-config`), якорь `v1.rekor.pem` = `e5b443f0…` MATCH с манифестом | live: `10-live-contour.txt` |
| 8 | Fulcio CA (выдача) | цепочка root→intermediate, EKU codeSigning на intermediate (иначе cosign не примет leaf) | **Готов.** intermediate: `CN=otus-diplom private Sigstore Fulcio Intermediate CA`, `notBefore=2026-11-29T22:07:34Z`, `notAfter=2031-11-28T22:07:34Z`, `X509v3 Extended Key Usage: Code Signing`; root: до 2036-11-26. Отпечатки = манифест | live: `10-live-contour.txt` (openssl по опубликованным байтам) |
| 9 | маршрут к sigstore API | подписывающая сторона достигает `https://fulcio.demo-pak.test` и `https://rekor.demo-pak.test` | **Не подтверждён.** Gateway `sigstore-gateway` = `172.30.140.110`, HTTPRoute Accepted, но `GET /healthz` с node-01 → **403 `RBAC: access denied`** для всех трёх хостов: `SecurityPolicy sigstore-client-visibility` = default **Deny**, `Allow` только `clientCIDRs: 10.244.0.0/16`. В кластере нет pod'а Forgejo-runner'а → фактическая позиция self-hosted runner'а не наблюдаема | live: `11-live-https-oidc-registry.txt`, `12-live-https-probe.txt` |
| 10 | версия/целостность workflow | активное дерево несёт ту же identity/issuer, что и контракт #242/#245 | **Расхождение.** `origin/main` и PR#232 head: `OIDC_ISSUER: https://git.aiopslab.online`, `WORKFLOW_IDENTITY: https://git.aiopslab.online/aiopslab/otus-diplom/.forgejo/workflows/…@refs/heads/main` (устаревшая URI-форма). Принятая форма (`…/api/actions` + литерал `repo:…`) есть только на ветках PR#243/#249 | `13-repo-pins.txt` |

## 3. Что подтверждено только офлайн (#271) и что — в рабочем контуре

**Только офлайн (не является доказательством наличия CT в контуре):**

- Проверка **встроенного SCT** (RFC 6962 §3.2/§3.3) реализована и проходит на
  одноразовых ключах: `test_sct_embedded.py` 7/7, openssl-кросс-проверка PASS,
  `run.sh` rc=0. PR#271 head `b029c35e8e949d49ef608329fe1d38b5b7380e92`,
  SOURCE_SHA `c1311a7006e64d0d4e17b2cf83fff3e9cd0b543a`,
  evidence `evidence/P8/20261130T144219Z-p8c-264-sct-signature-verify/`.
  Это доказывает, что SCT можно **проверить**, когда он появится; журнала,
  который его **выдаёт**, в контуре нет.
- Контракт `forgejo-subject` и его привязка к workflow доказаны офлайн
  (#242/#245, стенд #248 с одноразовыми ключами); прямой опрос бинаря в
  контуре не выполнялся (distroless, запуск контейнера = отдельная мутация).
- Подготовленный diff и его откат проверены офлайн (§6), 31/31 PASS.

**Подтверждено в рабочем контуре (read-only):** пункты 2, 4, 5, 6, 7, 8, 9
таблицы §2. Пункты 1, 3 и 10 — расхождения/неготовность, зафиксированные по
живым объектам и зафиксированным SHA.

Образ `…/aiopslab/fulcio:v1.10.2@sha256:f268bfac…45168` содержит провайдер
`forgejo-subject` — подтверждено **цепочкой артефактов** (патч
`sha256 5d9a5cc4…`, рецепт сборки с пинами `e742ea2c…`, OCI-кандидат
`f268bfac…`, офлайн-замыкание #281, замена образа #304/PR#305 и pod `imageID`
в контуре). Прямой `strings` по бинарю внутри образа не выполнялся
намеренно (запуск контейнера в контуре — мутация вне допуска).

## 4. Границы, которые остаются за пределами этого наряда

1. **Позиция подписывающей стороны.** `SecurityPolicy` разрешает только
   `10.244.0.0/16`. Подпись из Forgejo-workflow выполняется на self-hosted
   runner'е, чья позиция в кластере не наблюдается; если он вне pod-сети,
   получит 403 (наблюдено с node-01). Расширение списка CIDR — отдельная
   мутация политики, здесь не предлагается и не выполняется.
2. **Публикация образа Portal.** До подписи образ `sha256:83f65aef…` должен
   существовать в registry (сейчас не оставлен), а lock остаётся
   `NOT_VERIFIED`.
3. **Изменение tools-гейта.** `verifier` keyless-доверия запрещает непустой
   `ctlogs`; после появления CT-якоря гейт должен разрешать ровно этот ключ.
   Это изменение tools-пина (`PINNED_TOOLS_SHA`, `POLICY_WORKFLOW_SHA`),
   отдельный предмет допуска, здесь не делается.
4. **Слияние #308** — за оператором `gitaiopslab` (см. `За владельца:` в #319);
   права и защита `main` не менялись, HTTP 405 из #317 не пересматривался.

## 5. Подготовленный минимальный diff (НЕ применён)

Каталог `manifests/sigstore/ct-enable/`. База — принятая спецификация
`manifests/sigstore/values.yaml` из commit `2dcc9ddcb09b47cf7328bcfd16df2cdb765cae2c`
(blob `37ad5534734a397805143835147c0711531b2ac2`,
sha256 `4a9106a4ccd0e05eb9b89f164553fa05a6ec123a3573b677e03f177e93808ea4`).
На `main` файлов `manifests/sigstore/**` нет вообще (0 файлов), поэтому diff
оформлен как патч к принятой ревизии, а не как новая копия спецификации
(копия нарушила бы правило «единственный источник»).

| Файл | Что меняет | Строк |
|---|---|---|
| `320a-ct-enable.patch` | включает ctlog-сабчарт chart `scaffold 0.6.125` в ns `sigstore` (свой namespace не создаётся), направляет createctconfig на общий Trillian `trillian-logserver.sigstore:8091`, снимает `disable_ct_log`, добавляет fail-closed initContainer проверки CT | +36 / −6 |
| `320b-fulcio-forgejo-subject.patch` | переключает issuer `https://git.aiopslab.online/api/actions` на `Type: forgejo-subject` и фиксирует три литерала (`Subject`, `Workflow`, `WorkflowRef`); issuer/audience не меняются | +10 / −1 |
| `fulcio-config.forgejo-subject.json` | точный целевой `config.json` (справочно для CM и для гейта) | 12 |
| `verify_ct_enable.sh` / `.py` | офлайн-проверка подготовленного diff и его откат | — |
| `README.md` | контракт применения, порядок, проверки, откат, предмет sign-off | — |

Оба патча применяются независимо (проверено `git apply --check` по
отдельности и вместе), т.е. допуск можно давать по частям.

## 6. Проверка результата (выполнена офлайн, 31/31 PASS)

```
$ bash manifests/sigstore/ct-enable/verify_ct_enable.sh [chart-dir]
RESULT=PASS checks=32 failed=0
```

Полный протокол — `evidence/…-320-…/20-offline-render-verify.txt`. Проверяется:

1. базовая спецификация = закреплённый sha256;
2. `320a` и `320b` применяются на базу по отдельности и вместе;
3. **негативный контроль**: НЕпатченный рендер действительно даёт пустой
   `--ct-log-url=` и не содержит ни одного ctlog-объекта — живое наблюдение
   воспроизводится из принятой спецификации;
4. после патчей рендерятся: Deployment/Service `ctlog` (образ по digest),
   Secret-объём `ctlog-secret`, Job `sigstore-ctlog-createctconfig` с
   `--trillian-server=trillian-logserver.sigstore:8091`,
   `--log-prefix=sigstorescaffolding`, `--pubkeysecret=ctlog-public-key`;
5. Fulcio получает `--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding`,
   пустого аргумента больше нет, initContainer `check-ctlog-health` на месте;
6. `fulcio-config` рендерится с `Type=forgejo-subject` и тремя точными
   литералами, issuer/audience неизменны;
7. **откат**: `git apply -R` обоих патчей возвращает файл к побайтово
   исходному состоянию, а рендер — к структурно идентичному базовому
   (Secret'ы исключены из сравнения: chart генерирует их случайно).

Чего проверка НЕ доказывает (и не может): реальную выдачу SCT, работоспособность
CT под нагрузкой, приём сертификата cosign'ом — это live-этап после допуска.

## 7. Откат (на случай применения; не выполнялся)

Порядок и критерии — `manifests/sigstore/ct-enable/README.md` §«Откат».
Кратко: (1) снять `320b` — вернуть CM `fulcio-config` к `github-workflow`
и `kubectl rollout restart deployment/fulcio`; (2) снять `320a` — `helm upgrade`
базовой спецификацией и удалить объекты `ctlog*` (Deployment, Service, Job,
Secret `ctlog-secret`, `ctlog-public-key`, ConfigMap `ctlog-config`);
(3) вернуть `trust-anchors` к трём ролям; (4) проверить: `--ct-log-url=` пуст,
ctlog-workload'ов нет, ролей в манифесте ровно 3, `fulcio` Ready, restarts=0.
Откат 320a не возвращает образ Fulcio — образ не менялся.

## 8. Ограниченный запуск подписи (для отдельного допуска, не выполнялся)

Предмет: одна подпись одного digest Portal MVP keyless-путём в приватном
контуре. Не запускать до закрытия B1, B2 и предусловий §4.

Предусловия (все — до первого `cosign sign`):

| P | Условие | Критерий приёмки |
|---|---|---|
| P1 | CT развёрнут (`320a` применён) | `ctlog` Deployment Ready, `GET http://ctlog.sigstore.svc/sigstorescaffolding/ct/v1/get-roots` отвечает 200 изнутри контура |
| P2 | Fulcio отдаёт SCT в тесте | пробный сертификат (одноразовый, не Portal) содержит embedded SCT, проверенный офлайн-инструментом #271 |
| P3 | `320b` применён | CM `fulcio-config` = `fulcio-config.forgejo-subject.json`; `fulcio` перезапущен, Ready |
| P4 | CT-якорь опубликован | в `trust-anchors` 4 роли, `v1.ctlog.pem` = SPKI из Secret `ctlog-public-key`, `derSha256Fingerprint` и `logId.keyId` совпадают с манифестом; повторная сверка двумя источниками |
| P5 | Portal-образ в registry | `HEAD /v2/aiopslab/otus-diplom-portal/manifests/sha256:83f65aef…` → 200, `Docker-Content-Digest` совпадает |
| P6 | позиция подписи допущена политикой | либо запуск из pod-сети `10.244.0.0/16`, либо согласованное расширение `clientCIDRs` (отдельный sign-off) |
| P7 | tools-гейт разрешает ровно этот CT-ключ | `verify_keyless_trust_config` принимает `ctlogs` == 1 закреплённому ключу |

Команда (внутри workflow, единственный вызов подписи):

```
cosign sign --yes \
  --oidc-issuer https://git.aiopslab.online/api/actions --oidc-client-id sigstore \
  -a repo=aiopslab/otus-diplom -a workflow=p8c-portal-forgejo-release \
  -a ref=4c09d6b4a85e2d021516244988f48b92eade7acf \
  git.aiopslab.online/aiopslab/otus-diplom-portal@sha256:83f65aefccd9b6dbbbcef041ed819392e2633abdf6c4369b41229eeef4d36846
```

Проверка после подписи (та же сессия, до любых иных действий):

```
cosign verify --certificate-identity repo:aiopslab/otus-diplom:ref:refs/heads/main \
  --certificate-oidc-issuer https://git.aiopslab.online/api/actions \
  --trusted-root trusted-root.json \
  git.aiopslab.online/aiopslab/otus-diplom-portal@sha256:83f65aef…
```

Стоп-условия (немедленно прекратить, ничего не публиковать): SAN ≠ литерал;
issuer ≠ `…/api/actions`; SCT отсутствует или не проверяется; `fulcio`/`rekor`
отвечают 403/5xx; digest образа после подписи изменился.

Артефакты запуска: `sign.txt`, `signature.json`, `attestation-sbom.jsonl`,
`attestation-provenance.jsonl`, отпечаток leaf-сертификата, logIndex Rekor.
Только после этого `portal/versions.lock: image.digest` может стать `VERIFIED`,
а §8.10 из #233 — снят.

## 9. За владельца: (решения, принятые исполнителем)

1. **База diff'а** — принятая спецификация `2dcc9dd` (blob `37ad5534…`), а не
   новые манифесты: на `main` `manifests/sigstore/**` отсутствует, копия
   нарушила бы правило единственного источника. Решено оформить патчи.
2. **Разделение на два патча** (CT и SAN) — чтобы допуск можно было давать
   по частям и чтобы откат одного не задевал другой.
3. **CT-лог в namespace `sigstore`**, а не в дефолтном `ctlog-system`:
   контур живёт одним NS, отдельный NS добавил бы объекты вне контура.
4. **Fail-closed health-gate** (`init.enabled: true`): с непустым
   `--ct-log-url` Fulcio не должен подниматься при мёртвом CT — иначе подпись
   падала бы позже и неочевидно.
5. **Не менять** защиту `main`, права, `SecurityPolicy`, tools-пины и не
   запрашивать credentials: всё это отдельные предметы допуска (§4).
6. **Tier 2** (один проход ревью) для этого наряда: изменения — документы и
   неприменённый diff, без мутаций контура.

## 10. Ссылки

- Наряд: `docs/p8/orders/319.md` @ `e13c3f0ccc1548ef29a8d5bad8f3e6a4533867c3`
- Задача: https://git.aiopslab.online/aiopslab/otus-diplom/issues/320
- PR этой работы: см. комментарий к #320 (ветка `engineer/320-p8c-ct-oidc-readiness`)
- Спецификация sigstore (база): commit `2dcc9ddcb09b47cf7328bcfd16df2cdb765cae2c`
- Portal MVP build: PR#232 head `286381058803c4a64a935ab90bb027682089b702`,
  `evidence/P8/20261129T235745Z-task-p8c-r1-portal-mvp/`
- Контракт issuer/SAN: PR#243 head `45fbe2f3e155e1d46c29656396d2714bb7709a7b`
- Реализация `forgejo-subject`: PR#249 head `d846a1f311762f908e5faf66c52b139ecc45a204`,
  OCI-кандидат PR#255 head `55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b`
- Замена образа Fulcio: #305 / PR#305 head `e7d7a14b74…`, #304
- Офлайн-SCT: PR#271 head `b029c35e8e949d49ef608329fe1d38b5b7380e92`
- Живые снимки: `evidence/P8/20261201T083122Z-320-p8c-ct-oidc-readiness/`
