# P8C #260 — лист допуска на публикацию и замену Fulcio (sign-off)

Роль: engineer. Наряд #260 (Forgejo issue). Tier 1 — только документ, без ревью.
Исполнитель: hermes-5.187.1.37-engineer.
Актуализация: наряд #278 по решению архитектора #276.

Вход наряда:
- PR #255 (ветка `engineer/254-fulcio-offline-candidate`), head SHA `55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b`.
- Кандидат manifest digest `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`.
- Протокол #258 (приёмка воспроизводимого кандидата) на commit `c2e52fea933218002901b9f69c1195f2bef298f8` — **закрыт/принят**.
- Решение архитектора #276 (маршрут публикации кандидата), SHA `ed79ca537e9a6397b6239fb76a186038c6402301`:
  https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/ed79ca537e9a6397b6239fb76a186038c6402301/evidence/P8/architect-review-276/decision/result.md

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

### 1.3 Кандидат (предлагаемый образ) — локальный OCI, НЕ опубликован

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
> По решению #276 маршрут кандидата (его будущий `registry/repository`) определён
> как `git.aiopslab.online/aiopslab/fulcio` — но это **маршрут, а не факт
> публикации**: пакет `aiopslab/fulcio` в registry **отсутствует**
> (NAME_UNKNOWN/пустой список, probe #274), и **pull с узла не подтверждён**.

### 1.4 Платформенный контекст (влияет на целевой registry)

| Факт | Значение | Источник |
|---|---|---|
| Внутренний OCI-registry в кластере | **отсутствует** (нет namespace/workload `registry`/`harbor`/`distribution`) | `kubectl get ns`, `kubectl get deploy,sts,ds,svc -A` |
| Forgejo Container Registry (endpoint) | `git.aiopslab.online`; `/v2/` анонимно HTTP 401, с creds HTTP 200 | probe #274 (`registry-probe.txt`), решение #276 |
| Пакет `aiopslab/fulcio` в Forgejo Registry | **отсутствует** (404 NAME_UNKNOWN, список видимых пакетов пуст) | probe #274, решение #276 |
| Права на пакет `aiopslab/fulcio` | **НЕ подтверждены** (успешный push/pull Portal #232 не доказывает прав на Fulcio) | решение #276 |
| Политика пинов | `images.lock`: `internal_registry: NOT_VERIFIED` (TBD) | `images.lock` (шапка) |
| oidc_trust_confirmed | `false` (живая выдача запрещена) | наряд #260, гейт |

---

## 2. ПРЕДЛАГАЕМЫЕ ИЗМЕНЕНИЯ (не выполнены; что предлагается к sign-off)

### 2.1 Прежняя → предлагаемая ссылка на образ

| | Полная ссылка |
|---|---|
| **Прежняя (текущая в проде)** | `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f` |
| **Предлагаемая (кандидат, маршрут)** | `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` |

Различие сводится к **смене registry/repository и digest**
(`ghcr.io/sigstore/fulcio@79e6617a…` → `git.aiopslab.online/aiopslab/fulcio@f268bfac…`):
тот же tag `v1.10.2`, тот же бинарь версии 1.10.2, но с добавленным провайдером
`forgejo-subject` (вместо штатного `github-workflow`, который несовместим с
Forgejo Actions — §43, rework #245). Маршрут кандидата
`git.aiopslab.online/aiopslab/fulcio` принят решением #276 (SHA
`ed79ca537e9a6397b6239fb76a186038c6402301`).

**Условия допуска (раздельные, НЕ выполнены этим листом):**
1. **Публикация** (издатель): опубликовать локальный OCI-кандидат в
   `git.aiopslab.online/aiopslab/fulcio`, получив полную ссылку с digest
   `f268bfac…`. Требует credential издателя `write:package`, scoped на
   `aiopslab/fulcio` (значение не в git/чат/задаче — выдаёт владелец).
2. **Замена образа** (кластер): в `manifests/sigstore/values.yaml` изменить
   `fulcio.server.image` на `registry: git.aiopslab.online`,
   `repository: aiopslab/fulcio`, `version: v1.10.2@sha256:f268bfac…` и
   применить. Чтение кластером — через `imagePullSecrets` типа
   `kubernetes.io/dockerconfigjson` в namespace `sigstore` + credential
   кластера `read:package` (отдельный от издателя).
3. **Сопутствующая смена конфига** (отдельный sign-off live-выдачи): в
   ConfigMap `fulcio-config` сменить `Type: "github-workflow"` →
   `Type: "forgejo-subject"` и добавить поля `Subject`/`Workflow`/`WorkflowRef`
   из `portal/tools/forgejo-subject-fulcio/config-example.json` (PR #255).

> **Разделение прав и sign-off (по решению #276):** владелец выдаёт **раздельные**
> credentials — `write:package` только издателю, `read:package` для
> `imagePullSecrets` кластера. Права push/pull и чтение по digest с узла **не
> проверены**; до публикации проверить фактическую границу доступа (Forgejo v15
> определяет доступ через владельца пакетов). Публикация (п.1) и замена (п.2) —
> **отдельные sign-off**; live-выдача OIDC (п.3) — ещё один отдельный sign-off.

---

## 3. Проверка доступности кандидата ПЕРЕД заменой (gate)

Замена образа НЕ выполняется, пока не пройдены ВСЕ проверки ниже. Кандидат
считается доступным только из целевого registry, никогда из локального тарбола.

1. **Резолв digest из целевого registry** (после публикации):
   ```bash
   crane digest git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
   # ожидается ровно: sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
   ```
   (или `skopeo inspect docker://git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac…`, `docker manifest inspect`).
2. **Сверка manifest digest**: ответ регистри → `sha256:f268bfac…`; любое иное
   значение → STOP.
3. **Сверка config digest** по `containerimage.config.digest` ==
   `sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3`.
4. **Сверка бинаря из образа**: извлечь `fulcio-server` и `sha256sum` ==
   `e4c88e6cd641ddc7f54af9d10f9c9b021515065533f12cff54506779d12faa72`.
5. **Проверка pullability на узле** (read-only): `crictl pull` / `ctr images pull`
   кандидата на node, где работает `fulcio` (node-01) — образ должен скачаться
   без ошибки авторизации/сети. **Статус: pull с узла НЕ подтверждён**
   (производится после публикации, credential кластера выдаёт владелец).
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
  выдачи во время прокатки) — немедленный возврат (раздел 5);
- (G) права на пакет `aiopslab/fulcio` не подтверждены фактической проверкой
  границы доступа (решение #276) — замену не исполнять до отдельного sign-off.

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

- **За владельца:** маршрут кандидата `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac…`
  принят (решение #276, SHA `ed79ca537e9a6397b6239fb76a186038c6402301`) как
  **маршрут, а не как опубликованный образ**. До публикации пакета и фактической
  проверки прав/чтения с узла замена образа НЕ исполняется.
- **За владельца:** публикация кандидата и замена образа Fulcio в namespace
  `sigstore` (Deployment `fulcio`, контейнер `fulcio`) — **раздельные** операции
  с **раздельными** credentials (`write:package` издателю, `read:package`
  кластеру) и **раздельными** sign-off: (1) публикация в
  `git.aiopslab.online/aiopslab/fulcio`; (2) замена образа в
  `manifests/sigstore/values.yaml` с `imagePullSecrets`. Обе — вне этого листа.
- **За владельца:** смена OIDC-провайдера (`github-workflow` → `forgejo-subject`
  в ConfigMap `fulcio-config`) — это живая выдача, остаётся
  `oidc_trust_confirmed=false` и покрывается ОТДЕЛЬНЫМ sign-off, не этим листом.

## 7. Итог (одной строкой)

Лист допуска на публикацию и замену образа Fulcio актуализирован по решению
#276: прежний `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a…` (namespace
`sigstore`, Deployment `fulcio`) → кандидат
`git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac…` (маршрут принят,
пакет НЕ опубликован, pull с узла и права на пакет НЕ подтверждены). Проверка
доступности кандидата до замены, критерии STOP и возврат на прежний digest
зафиксированы; мутация прода и живая выдача не выполняются.
