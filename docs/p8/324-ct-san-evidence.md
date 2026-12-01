# P8C #324 — применение 320a/320b вне production и доказательства CT/SCT и SAN

Роль: engineer (`hermes-5.187.1.37-engineer`). Наряд: #323
(`docs/p8/orders/323.md`, commit `564b963b0d7535efdc2ce81af16a509b91ebec10`), задача #324.
Принимает **architect** в этой же задаче, одним проходом. Инженер здесь передаёт факты;
вердикт о готовности инженер не присваивает.

Границы соблюдены: production не мутировался (ни одного `apply/patch/delete/rollout`),
полный исторический рендер не применялся и не откатывался, Secret не читались (только
имена), anchors и verifier не менялись, keyless не обходился, `cosign sign/attest`,
dispatch, публикация, деплой Portal MVP не выполнялись, сертификат для получения
доказательства не выпускался. Всё живое — только `get`/чтение несекретных объектов.

Все артефакты: `evidence/P8/20261201T094338Z-324-ct-san-proof/` (14 файлов + 7 скриптов).

## 1. Исходные SHA, chart и pre-state (до любых изменений)

| Что | Значение |
|---|---|
| ветка/коммит закреплённого комплекта | `engineer/320-p8c-ct-oidc-readiness` @ `08d632e9f2e647fcaab94767248ec9120eb67769` (PR #321 open, base `4a4336a3f34bdce963eeb03593aaae3151df54ac`) |
| `320a-ct-enable.patch` | sha256 `03c40472f945a20a26a305d409340d58c0f04f6bc1df1afe6ce4504f408321dc` |
| `320b-fulcio-forgejo-subject.patch` | sha256 `16d21525799589e458e7ff791414c32a1347a7fbed9be34dcd97d38a2cedbab5` |
| `values-baseline.yaml` | sha256 `4a9106a4ccd0e05eb9b89f164553fa05a6ec123a3573b677e03f177e93808ea4`, blob `37ad5534734a397805143835147c0711531b2ac2`, спека `2dcc9ddcb09b47cf7328bcfd16df2cdb765cae2c` |
| chart | `sigstore/scaffold` **0.6.125**, получен `helm pull`; tree-sha256 `032783af9ea0cd88997149a3281d7344a2bfda549d895e9211a3d2d2c0d3e2a0`; побайтно совпал с ранее использованной распаковкой |
| **verifier ДО изменений** | `RESULT=PASS checks=32 failed=0`, `EXIT=0` — `01-prechange-verify.txt` |

Pre-state живого контура (read-only, `10-live-rollback-anchors.txt`, `08-live-prestate-details.txt`):

| Объект / поле | Pre-state |
|---|---|
| `Deployment/fulcio` revision | `2`, pod-template sha256 `a8bbe6526cd4a08b91e59812d018e17b296858dac70450f3df0e1b1d3e271db4` |
| образ | `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` |
| `imagePullSecrets` | `fulcio-registry-pull` (на pod, не на SA; у SA `fulcio` пусто) |
| args | `... --ct-log-url=` (**пусто**), `--config-path=/etc/fulcio-config/config.json`, `initContainers: []` |
| `ConfigMap/fulcio-config` `config.json` | sha256 `e39bece171465ad30daaef8850c3ee84858be568da2a53f6bd76388fc8d1a145`, `Type: github-workflow`, пинов нет |
| `ConfigMap/trust-anchors` | 5 ключей: `current.json`, `v1.manifest.json`, `v1.fulcio-root.pem`, `v1.fulcio-intermediate.pem`, `v1.rekor.pem` |
| CT-объекты | **нет ни одного**: ни Deployment/Service/Job/CM/Role/RoleBinding/SA с `ctlog`/`ctfe`; Secret `ctlog-secret` отсутствует → ключа журнала не существует |
| Rekor | `treeID=2285622714593126149`, `treeSize=1`, `rootHash=f26b6114…` |

## 2. Репетиция обратного порядка 320b → 320a (`02-reverse-order-rehearsal.txt`)

Временная копия, `git init`, затем: применить 320a, 320b; снять **сначала 320b**, затем 320a.

```
BASE           4a9106a4ccd0e05eb9b89f164553fa05a6ec123a3573b677e03f177e93808ea4
+320a          1ad87aec156ff7a1dfccf7695788923d73edeeab8dc0cfc1d0865234cfa4f997
+320b          3dcd01089e6f453cebdffa8ee36fe35017959565f418a1e6dbeeded7ca9cbda8
−320b (1-й)    1ad87aec156ff7a1dfccf7695788923d73edeeab8dc0cfc1d0865234cfa4f997  == состояние «только 320a»
−320a (2-й)    4a9106a4ccd0e05eb9b89f164553fa05a6ec123a3573b677e03f177e93808ea4  == BASE, побайтно
```

Побайтный возврат подтверждён, расхождения нет → останавливаться и восстанавливать не
потребовалось. Скрипт аварийно завершается при любом ненулевом коде `git apply` (первая
версия молча продолжала после ошибки пути и выдавала ложный PASS — исправлено до прогона,
что видно по `abort`-ветке в `scripts/rehearse_reverse.sh`).

## 3. Применение 320a → 320b в отдельном рабочем дереве (`03`, `04`)

Отдельный `git worktree` от `08d632e` (detached HEAD), в нём материализован только
`manifests/sigstore/values.yaml` из фикстуры. Проверено, что других изменений нет:
`git diff --name-only` = `manifests/sigstore/values.yaml`, новых файлов нет.

**Негативный контроль (до патчей)** — такой рендер принять как готовый нельзя:

- `--ct-log-url=` — **пусто**;
- объектов `ctlog` — **0** (31 документ);
- `Type: github-workflow` — SAN из спецификации не выдаётся.

**Применение:** 320a — чисто; 320b — `Hunk #1 succeeded at 72 (offset 12 lines)`, чисто.
Содержательный diff (`03-diff-applied.patch`): **+43 / −6** строк, один файл
`manifests/sigstore/values.yaml`; результат sha256 `3dcd01089e6f453cebdffa8ee36fe35017959565f418a1e6dbeeded7ca9cbda8`, blob `4444d58886d3e8e509a3ed17c91765c9ae9f09bf`.

**Рендер:** до — 31 документ, после — **43 документа** (`03-render-before.yaml`,
`03-render-after.yaml`; хеш рендера не воспроизводим побайтно, потому что chart генерирует
случайные payload'ы Secret `trillian-mysql` — поэтому в evidence Secret-блоки заменены на
`<redacted>`, а sha256 сырого и редактированного файла зафиксированы в `03-apply-and-render.txt`).

**Проверка именно полученного рендера, независимо от verifier'а** (`scripts/assert_render.py`,
`04-render-assertions.txt`, `RENDER RESULT=PASS checks=42 failed=0`):

| Требование наряда | Наблюдение |
|---|---|
| непустой CT URL | `--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding`, ровно один, пустого нет, `--disable-ct-log` не передаётся |
| CT Service | `Service/ctlog`, порт `80 → 6962` (`6962-tcp`) |
| CT Job | `Job/sigstore-ctlog-createctconfig` — все 6 аргументов (`--configmap=ctlog-config`, `--secret=ctlog-secret`, `--pubkeysecret=ctlog-public-key`, `--fulcio-url=http://fulcio.sigstore.svc`, `--trillian-server=trillian-logserver.sigstore:8091`, `--log-prefix=sigstorescaffolding`) и `Job/ctlog-createtree` |
| CT Deployment | `Deployment/ctlog`, образ `ghcr.io/sigstore/scaffolding/ct_server:v0.7.40@sha256:b3f5962d…`, `--log_config=/ctfe-keys/config`, ключ/конфиг из Secret `ctlog-secret` |
| согласованность префикса | `--log-prefix=sigstorescaffolding` == путь в CT URL |
| fail-closed health check | `initContainer check-ctlog-health`: `until curl --max-time 10 http://ctlog.sigstore.svc/sigstorescaffolding/ct/v1/get-roots; do … done`, образ `curlimages/curl@sha256:935d9100…`, без `continueOnError`; Fulcio — Deployment, значит rollout блокируется гейтом |
| RBAC, создаваемый вместе с CT | 8 объектов (SA `ctlog`/`ctlog-createtree`/`sigstore-ctlog-createctconfig`, Role+RoleBinding `ctlog-cm-operator`/`ctlog-secret-operator`) |
| forgejo-subject | `Type: forgejo-subject`, единственный issuer |
| точное совпадение Subject / Workflow / WorkflowRef | `Subject=repo:aiopslab/otus-diplom:ref:refs/heads/main`, `Workflow=p8c-portal-forgejo-release.yml`, `WorkflowRef=aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main` — сравнение полным равенством строк **и** проверка, что литерал присутствует в тексте рендера дословно (без усечения шаблонизатором); `IssuerURL`/`ClientID` не изменились |

**Verifier после применения, из чистой копии закреплённого комплекта** (`05-fresh-clone-verify.txt`):
свежий `--depth 1 --single-branch` клон `08d632e`, файлы комплекта не тронуты →
`RESULT=PASS checks=32 failed=0`, `EXIT=0`. Оба прогона (до и после) — 32/32.

## 4. Сверка с живым контуром: конфигурация ≠ доказанная выдача

`06`–`13`. Ниже — что именно установлено живыми объектами.

| Свойство | Живой факт | Источник |
|---|---|---|
| CT log существует | **нет**: ни одного workload/Service/CM/Role; `grep -i ctlog` по `all,cm,role,rolebinding,sa -A` пуст | 06 |
| Ключ журнала | **нет**: Secret `ctlog-secret` в ns `sigstore` отсутствует (перечислены только `fulcio-registry-pull`, `fulcio-root-key`, `fulcio-server-secret`, `fulcio-tls`, `rekor-signer`, `rekor-tls`, `trillian-mysql`, `trust-tls`) | 10 |
| Fulcio → CT | `--ct-log-url=` пусто, revision 2, `initContainers: []` | 08, 13 |
| SAN-конфигурация | `Type: github-workflow`, без `Subject/Workflow/WorkflowRef` | 06 |
| CT в anchors | **нет**: роли только `fulcio-root`, `fulcio-intermediate`, `rekor`; вхождений `ctlog/ctfe/sct/certificate-transparency` в `trust-anchors` — 0 | 07 |
| Байты опубликованных якорей | промежуточный DER sha256 `82ec9c20…` и корневой `ddc5db37…` совпадают с `derSha256Fingerprint` в `v1.manifest.json` — механизм публикации исправен | 07, 11 |
| Доступный сертификат контура | **нет**: Rekor `treeSize=1`, единственная запись — `hashedrekord` с **сырым ключом** (`publicKey.content`, 178 байт = SPKI rekor), `has_x509CertificateChain=False`, `logID 04b682aa…` = отпечаток якоря `rekor` | 09, 10 |
| Portal digest | **NOT_VERIFIED**: в ns `portal` только CNPG `portal-db-1..3`, ни одного Deployment приложения Portal во всём кластере | 06 |

**Факты о SCT и фактическом SAN по уже доступному сертификату** (`11-cert-sct-san-analysis.txt`):

- Единственный доступный leaf — стендовый сертификат #248 (`11-stand-issued-leaf.pem`,
  DER sha256 `0b3cd8a51723fbf85f7aaca090f0e3133e1bf3bff60944cdee74bf2182068999`).
  `SAN othername 1.3.6.1.4.1.57264.1.7 = repo:aiopslab/otus-diplom:ref:refs/heads/main` —
  **точное совпадение со спецификацией** (провайдер `forgejo-subject` умеет ставить нужный SAN).
  Но это стенд: issuer `CN=forgejo-intermediate-stand`, срок 10 минут 2026-11-30, и
  **embedded SCT отсутствует** (нет OID `1.3.6.1.4.1.11129.2.4.2`, вхождений «Signed
  Certificate Timestamp» — 0). Значит о выдаче SCT он не доказывает ничего.
- Опубликованные CA-сертификаты контура SCT не содержат и содержать не могут (это CA).
- Сертификата, выданного **контуром**, не существует → ни cryptographically verified
  embedded SCT, ни SAN «по факту выдачи» получить не из чего. Выпуск сертификата ради
  доказательства запрещён нарядом и не выполнялся.

**Разрыв «офлайн-рендер ↔ live»** (`13-render-vs-live-divergence.txt`): из 15 сверенных
полей Deployment/fulcio различаются 5 — два из них критические и **не** относятся к
предмету комплекта:

| Поле | live | рендер из фикстуры | оценка |
|---|---|---|---|
| `container.image` | `git.aiopslab.online/aiopslab/fulcio@f268bfac…` | `ghcr.io/sigstore/fulcio@79e6617a…` | **CRITICAL**: полный upgrade подменил бы образ, единственный несущий провайдер `forgejo-subject` |
| `pod.imagePullSecrets` | `fulcio-registry-pull` | отсутствует | **CRITICAL**: upgrade снял бы pull-креденшл приватного registry; SA его не восстанавливает |
| `spec.strategy` | RollingUpdate 25%/25% | `null` | дрейф, к предмету не относится |
| `container.args` | `--ct-log-url=` | `--ct-log-url=http://…/sigstorescaffolding` | **целевое изменение** |
| `pod.initContainers` | `[]` | `[check-ctlog-health]` | **целевое изменение** |

Отсюда — ограниченный diff/откат к реальному pre-state: `docs/p8/324-limited-prestate-diff.md`
(подготовлен, **не применён**: 12 объектов CT + JSON-patch Fulcio + порядок откатa с
сохранением ключа и дерева).

## 5. Что доказано, а что нет

Доказано офлайн (воспроизводимо, с кодами возврата): патчи применяются по отдельности и
вместе к фикстуре; обратный порядок 320b → 320a возвращает файл побайтно; рендер с патчами
несёт непустой CT URL, CT Service/Deployment/два Job, fail-closed health-гейт с
digest-пином, ровно три литерала SAN; verifier проходит 32/32 дважды — до и после, второй
раз из чистого клона; pre-state контура закреплён по sha256.

Не доказано и офлайн-тестом не устанавливается: что CT log существует, что ключ журнала
создан, что SCT выпускается и криптографически проверяется, что требуемый SAN получен
**контуром**, что digest Portal существует. Это ровно то, что README комплекта называет
границей допуска.

## За владельца:

1. Базой diff'а остаётся принятая спецификация `2dcc9dd` (на `main` каталога
   `manifests/sigstore/**` нет) — фикстура, не второй источник истины.
2. Доказательства ведутся **на этой ветке** (`engineer/324-ct-san-evidence`), а не отдельным
   репозиторием: SHA и permalink'и должны быть проверяемы architect'ом в том же PR.
3. Chart берётся `helm pull` (0.6.125) и сверяется tree-sha256 с ранее использованной
   распаковкой — внешний артефакт не должен быть непроверяемым.
4. Побайтный возврат фиксируется по sha256, а не «на глаз»; при расхождении — стоп.
5. Живая сверка — только `get`; для «доступного сертификата» взят стендовый leaf #248,
   потому что сертификата контура не существует, а выпускать его ради доказательства запрещено.
6. Разрыв с live фиксируется как факт (5/15 полей), но **не** устраняется: подготовлен
   ограниченный diff и откат, применение — отдельный допуск.
7. Tier 2, один проход ревью: изменения — документы, evidence и неприменённый diff;
   мутаций контура нет.
8. Secret-блоки в сохранённых рендерах заменены на `<redacted>`: chart генерирует их
   случайно при каждом `helm template`, к доказательствам они ничего не добавляют, а
   паролеподобные байты в git не нужны. sha256 сырого и редактированного файла — в
   `03-apply-and-render.txt`; все утверждения о рендере от редактирования не зависят.
9. Хеш самого рендера не выносится в качестве пина: он не воспроизводим побайтно из-за
   случайных Secret-payload'ов. Пинами служат sha256 патчей, фикстуры, chart-tree и
   артефактов evidence (`INDEX.md`).

## Как проверить (для architect)

```
# 1. тот же chart, тот же комплект — оба прогона verifier
helm pull sigstore/scaffold --version 0.6.125 --untar --untardir /tmp/chart324
bash manifests/sigstore/ct-enable/verify_ct_enable.sh /tmp/chart324/scaffold   # RESULT=PASS checks=32 failed=0
# 2. репетиция обратного порядка
bash evidence/P8/20261201T094338Z-324-ct-san-proof/scripts/rehearse_reverse.sh manifests/sigstore/ct-enable
# 3. применение в отдельном дереве + 40 независимых утверждений по рендеру
bash evidence/P8/20261201T094338Z-324-ct-san-proof/scripts/apply_in_worktree.sh $PWD \
     evidence/P8/20261201T094338Z-324-ct-san-proof /tmp/chart324/scaffold
# 4. сверка рендера с живым pre-state
python3 evidence/P8/20261201T094338Z-324-ct-san-proof/scripts/divergence.py \
     evidence/P8/20261201T094338Z-324-ct-san-proof/12-live-fulcio-deployment.json \
     evidence/P8/20261201T094338Z-324-ct-san-proof/03-render-after.yaml /tmp/div.txt
```

Ожидаемые коды возврата: 0 / 0 / 0 (`APPLY RESULT=PASS`, `RENDER RESULT=PASS checks=42`).

## Передача

Факты переданы architect в этой задаче. **NOT_READY** по SCT/SAN и **NOT_VERIFIED** по
digest Portal остаются в силе до появления живого CT log, выданного контуром сертификата с
проверяемым embedded SCT и точным SAN. Итоговый вердикт о готовности фиксирует architect.
