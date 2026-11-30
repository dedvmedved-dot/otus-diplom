# P8C #260 — лист допуска на публикацию и замену Fulcio (sign-off)

Роль: engineer. Наряд #260 (Forgejo issue). Tier 1 — только документ, без ревью.
Исполнитель: hermes-5.187.1.37-engineer.

Вход наряда:
- PR #255 (ветка `engineer/254-fulcio-offline-candidate`), head SHA `55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b`.
- Кандидат manifest digest `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`.
- Протокол #258 (приёмка воспроизводимого кандидата) на commit `c2e52fea933218002901b9f69c1195f2bef298f8` — **закрыт/принят**.

## Назначение документа

Лист допуска фиксирует, ЧТО будет меняться при публикации и замене образа Fulcio,
ОТКУДА взята каждая величина, как проверить доступность кандидата до замены,
при каких условиях замену останавливают и как возвращаются на прежний digest.

> **Граница наряда (неизменна):** настоящий лист НЕ публикует образ, НЕ меняет
> production values/lock, НЕ выполняет apply/dispatch, НЕ выдаёт живой
> сертификат и НЕ выводит секреты. `oidc_trust_confirmed=false`. Сам лист
> **НЕ разрешает мутацию прода** — только готовит допуск.

---

## 1. НАБЛЮДАЕМЫЕ ФАКТЫ (не предложения)

Зафиксированы read-only по репозиторию и кластеру. Каждая величина — с источником.

### 1.1 Текущий (прежний) образ Fulcio — что сейчас в проде

| Поле | Значение | Источник |
|---|---|---|
| registry | `ghcr.io` | (a) кластер; (b) `manifests/sigstore/values.yaml` |
| repository | `sigstore/fulcio` | (a) кластер; (b) `manifests/sigstore/values.yaml` |
| tag | `v1.10.2` | (a) кластер; (b) values.yaml |
| **digest (прежний)** | `sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f` | (a) кластер; (b) values.yaml |
| **Полная прежняя ссылка** | `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f` | сборка из полей выше |

Источники (a)/(b):
- (a) Кластер, read-only: `kubectl get deploy fulcio -n sigstore` → контейнер
  `fulcio`, `image: ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a…`, pod
  `fulcio-85c6d44b4d-5m7ml` (Running, 14h, node-01),
  `imageID: ghcr.io/sigstore/fulcio@sha256:79e6617a…`.
- (b) Репозиторий: `manifests/sigstore/values.yaml`, блок
  `fulcio.server.image` (`registry: ghcr.io`, `repository: sigstore/fulcio`,
  `version: v1.10.2@sha256:79e6617a…`). Ветки с одинаковым значением:
  `engineer/221-live-deploy-sigstore` (разворачивалась в кластер) и
  `architect/225-final-review`.

### 1.2 Workload / container (куда именно пойдёт замена)

| Поле | Значение | Источник |
|---|---|---|
| namespace | `sigstore` | `kubectl get ns` (Active) |
| workload kind | `Deployment` | `kubectl get deploy -n sigstore` |
| workload name | `fulcio` (`server.fullnameOverride: fulcio`) | кластер + values.yaml |
| container | `fulcio` (единственный) | `kubectl get deploy fulcio -n sigstore -o wide` |
| Helm | umbrella `scaffold` v0.6.125, subchart `fulcio` 2.11.7 | label `helm.sh/chart=fulcio-2.11.7`; values.yaml (шапка) |
| pullPolicy | `IfNotPresent` | values.yaml + кластер |
| ConfigMap | `fulcio-config` (namespace `sigstore`), ключ `config.json` | `kubectl get cm fulcio-config -n sigstore` |
| Текущий OIDC-провайдер | `Type: "github-workflow"` (штатный; по §43 НЕ выдаёт требуемый Forgejo SAN) | ConfigMap `fulcio-config` |
| args (serve) | `serve --port=5555 --grpc-port=5554 --ca=fileca --config-path=/etc/fulcio-config/config.json …` | `kubectl get deploy fulcio -n sigstore -o jsonpath={.spec.template.spec.containers[0].args}` |

### 1.3 Кандидат (предлагаемый образ) — ЛОКАЛЬНЫЙ OCI, НЕ опубликован

| Поле | Значение | Источник |
|---|---|---|
| **manifest digest** | `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` | PR #255: `evidence/P8/20261130T105721Z-p8c-257-fulcio-reproducible/build/digest-comparison.txt` (build-1 == build-2 == f268bfac…), `build-{1,2}-meta.json` |
| config digest | `sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3` | `build-{1,2}-meta.json` (`containerimage.config.digest`) |
| бинарь `fulcio-server` sha256 | `e4c88e6cd641ddc7f54af9d10f9c9b021515065533f12cff54506779d12faa72` | `evidence/…/smoke/binary-sha256.txt`; result.md #257 |
| платформа | `linux/amd64` | `build-meta.json` (`platform.architecture=amd64`, `os=linux`) |
| toolchain | `go1.27.3` (binary GoVersion) | result.md #257 + `smoke/binary-version.txt` |
| исходники | Fulcio `v1.10.2` → commit `e742ea2c686a11848fde01e8294297989117d167` | `build/provenance.txt` (HEAD) |
| принятый патч | `forgejo-subject-fulcio.patch`, staged-diff sha256 `5d9a5cc489eda59eac28c0d323eb92ff78a667f6aef43fa1dc8b19bad103c713` | `build/provenance.txt` |
| builder-образ | `golang:1.27.3-trixie@sha256:af1bfc2614ebb1dbd31af514b78740fd678850e76498762b425ecee4c5c6ea80` | `Containerfile` + result.md #257 |
| runtime-образ | `gcr.io/distroless/static-debian13:nonroot@sha256:aafe993665bf6200db38a02c11a9351e782a84b6a45e7f33b6695638c88e3931` | `Containerfile` + result.md #257 |
| воспроизводимость | 2 чистые `--no-cache` сборки → `DIGESTS MATCH` | `digest-comparison.txt`; протокол #258 |

> **ФАКТ (не считать опубликованным):** кандидат существует только как локальный
> OCI-тарбол (`fulcio-candidate-oci.tar`). Он **НЕ запушен** ни в какой registry.
> На данный момент у него НЕТ `registry/repository` — есть только digest
> `f268bfac…`. Полная ссылка появится лишь после публикации.

### 1.4 Платформенный контекст (влияет на целевой registry)

| Факт | Значение | Источник |
|---|---|---|
| Внутренний OCI-registry в кластере | **отсутствует** (нет namespace/workload `registry`/`harbor`/`distribution`) | `kubectl get ns`, `kubectl get deploy,sts,ds,svc -A` |
| Политика пинов | `images.lock`: `internal_registry: NOT_VERIFIED` (TBD) | `images.lock` (шапка) |
| oidc_trust_confirmed | `false` (живая выдача запрещена) | наряд #260, гейт |

---

## 2. ПРЕДЛАГАЕМЫЕ ИЗМЕНЕНИЯ (не выполнены; что предлагается к sign-off)

### 2.1 Прежняя → предлагаемая ссылка на образ

| | Полная ссылка |
|---|---|
| **Прежняя (текущая в проде)** | `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f` |
| **Предлагаемая (кандидат)** | `<target-registry>/<target-repository>@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` |

Различие сводится к **только digest** (`79e6617a…` → `f268bfac…`): те же tag
`v1.10.2`, тот же бинарь версии 1.10.2, но с добавленным провайдером
`forgejo-subject` (вместо штатного `github-workflow`, который несовместим с
Forgejo Actions — §43, rework #245).

**Незакрытый параметр — целевой `registry/repository` кандидата.** Кандидат
локальный и не опубликован; внутренний registry в кластере отсутствует (п.1.4).
Возможные пути (требуют отдельного решения/наряда, НЕ выполняются этим листом):
1. внутренний OCI-registry (нет; потребуется отдельный наряд на развёртывание);
2. приватный репозиторий на `ghcr.io` (нужны credentials владельца).

### 2.2 Состав предлагаемого изменения (при исполнении)

1. **Публикация** (вне этого листа): опубликовать локальный OCI-кандидат в
   целевой registry под `<target-repository>`, получив полную ссылку с digest
   `f268bfac…`.
2. **Замена образа** (вне этого листа): в `manifests/sigstore/values.yaml`
   изменить `fulcio.server.image.version` на `v1.10.2@sha256:f268bfac…`
   (и, при необходимости, `registry`/`repository` на целевые) и применить
   (`helm upgrade` / apply) в namespace `sigstore`.
3. **Сопутствующая смена конфига** (отдельный sign-off live-выдачи): в
   ConfigMap `fulcio-config` сменить `Type: "github-workflow"` →
   `Type: "forgejo-subject"` и добавить поля `Subject`/`Workflow`/`WorkflowRef`
   из `portal/tools/forgejo-subject-fulcio/config-example.json` (PR #255).

> Пункт 3 — про живую выдачу OIDC, он остаётся `oidc_trust_confirmed=false` и
> НЕ покрывается этим листом (см. §43/#245). Лист #260 допускает только
> публикацию и замену ОБРАЗА (п.1–2).

---

## 3. Проверка доступности кандидата ПЕРЕД заменой (gate)

Замена образа НЕ выполняется, пока не пройдены ВСЕ проверки ниже. Кандидат
считается доступным только из целевого registry, никогда из локального тарбола.

1. **Резолв digest из целевого registry** (после публикации):
   ```bash
   crane digest <target-registry>/<target-repository>@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
   # ожидается ровно: sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
   ```
   (или `skopeo inspect docker://…@sha256:f268bfac…`, `docker manifest inspect`).
2. **Сверка manifest digest**: ответ регистри → `sha256:f268bfac…`; любое иное
   значение → STOP.
3. **Сверка config digest** по `containerimage.config.digest` ==
   `sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3`.
4. **Сверка бинаря из образа**: извлечь `fulcio-server` и `sha256sum` ==
   `e4c88e6cd641ddc7f54af9d10f9c9b021515065533f12cff54506779d12faa72`.
5. **Проверка pullability на узле** (read-only): `crictl pull` / `ctr images pull`
   кандидата на node, где работает `fulcio` (node-01) — образ должен скачаться
   без ошибки авторизации/сети.
6. **Smoke из опубликованного образа** (не из локального тарбола):
   `./portal/tools/forgejo-subject-fulcio/smoke-test.sh <published> …` → 11/11 PASS,
   exit=0 (протокол #258 эталона).

## 4. Критерии остановки (STOP) замены

Замена останавливается немедленно при любом из:
- (A) недоступен целевой registry/repository кандидата (п.3.1/3.5) — кандидат не
  опубликован или не читается с узла;
- (B) manifest/config digest кандидата ≠ `f268bfac…` / `2db217da…` (п.3.2/3.3);
- (C) sha256 бинаря из образа ≠ `e4c88e6c…` (п.3.4);
- (D) smoke кандидата не 11/11 PASS или exit≠0 (п.3.6);
- (E) `oidc_trust_confirmed` остаётся `false` — живая выдача не разрешается
  (лист не меняет этот флаг);
- (F) любой признак того, что прежний Fulcio перестал выдавать (т.е. регрессия
  выдачи во время прокатки) — немедленный возврат (раздел 5).

## 5. Возврат на прежний digest (rollback)

При STOP (раздел 4) или пост-заменной регрессии — вернуть прежний образ:

1. В `manifests/sigstore/values.yaml` вернуть
   `fulcio.server.image.version` = `v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f`
   (`registry: ghcr.io`, `repository: sigstore/fulcio`) и применить (`helm upgrade`
   / apply).
2. Проверить откат: `kubectl get deploy fulcio -n sigstore -o wide` →
   `image == ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a…`; pod `imageID ==
   ghcr.io/sigstore/fulcio@sha256:79e6617a…`; pod `Ready 1/1`.
3. Полный демонтаж приватного Sigstore (если потребуется) — по
   `manifests/sigstore/rollback.md` + `rollback-inventory.sh` (ветка
   `arch/decision-220` / `architect/225-final-review`).

> Прежний digest `79e6617a…` остаётся валидным и подтягиваемым (образ upstream
> `ghcr.io/sigstore/fulcio:v1.10.2`), поэтому возврат не требует повторной
> публикации.

---

## 6. Решение за владельца (автономно, фиксируется)

- **За владельца:** публикация кандидата и замена образа Fulcio в namespace
  `sigstore` (Deployment `fulcio`, контейнер `fulcio`) выполняется по схеме
  разделов 2–5: прежний `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a…` →
  кандидат `…@sha256:f268bfac…` (digest-only замена; tag остаётся `v1.10.2`).
- **За владельца:** поскольку внутренний OCI-registry в кластере отсутствует, а
  кандидат локальный и не опубликован, целевой `registry/repository` кандидата
  объявляется **незакрытым параметром** и выносится в отдельный наряд: либо
  развёртывание внутреннего registry, либо предоставление владельцем credentials
  приватного `ghcr.io`. До этого замена образа НЕ исполняется (gate раздела 3
  fail-closed).
- **За владельца:** смена OIDC-провайдера (`github-workflow` → `forgejo-subject`
  в ConfigMap `fulcio-config`) — это живая выдача, остаётся
  `oidc_trust_confirmed=false` и покрывается ОТДЕЛЬНЫМ sign-off, не этим листом.

## 7. Итог (одной строкой)

Лист допуска на публикацию и замену образа Fulcio подготовлен: прежний
`ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a…` (namespace `sigstore`,
Deployment `fulcio`) → кандидат `@sha256:f268bfac…` (локальный OCI, НЕ
опубликован; целевой registry/repository — отдельный наряд). Проверка
доступности кандидата до замены, критерии STOP и возврат на прежний digest
зафиксированы; мутация прода и живая выдача не выполняются.
