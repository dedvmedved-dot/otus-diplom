# P8C #327 — исправленный init-гейт CT и воспроизводимый пакет допуска (ПОДГОТОВЛЕН, НЕ ПРИМЕНЁН)

> **Реворк #330.** Ревью #329 отклонило две части этого пакета: проверку содержимого `get-roots`
> (поиск подстрок вместо разбора) и область отката (guard по `kind+name` + число документов при
> `delete -f`). Обе исправлены в этом же PR; актуальное описание контракта гейта, guard'а отката,
> новый каталог evidence и воспроизведение — `docs/p8/330-rework.md`. Состав пакета применения
> (`limited-ct-objects.yaml`, config-merge) не менялся.

Роль: engineer. Наряд #327 (решение архитектора `73104c7`, `docs/p8/326-architect-verdict.md`).
База: `ebb4c12` (`engineer/324-ct-san-evidence`, сверенный HEAD #324 из #326). Ветка: `engineer/327-ct-initgate-rollback`.

**Состояние: подготовлено и проверено офлайн. В кластер ничего не отправлялось.**
Не выполнялись: `kubectl apply|patch|delete|rollout`, выпуск сертификата, подпись, публикация anchors,
dispatch/deploy, чтение содержимого Secret. Все живые обращения — только `get` (см. `01`, `06`).

## 1. Что было отклонено и что исправлено

Вердикт #326: `15-limited-fulcio-patch.json` ждёт
`until curl --max-time 10 …/get-roots` **без проверки HTTP-статуса или содержимого**;
независимый ответ HTTP 503 давал `curl` exit 0, `continueOnError` отсутствовал, и rollout
мог продолжиться с нерабочим CT.

Причина — не «ошибка в одном файле», а **источник гейта**: chart `scaffold` 0.6.125 рендерит
init-container `check-ctlog-health` с зашитой командой-ожиданием (`curl` без `--fail`),
а `init.enabled: true` в `320a` включал ровно её. Производный ограниченный патч копировал
этот рендер, поэтому дефект переезжал из источника в артефакт применения.

Исправление:

| Что | Где | Чем доказано |
|---|---|---|
| канонический строгий гейт | `manifests/sigstore/ct-enable/ctlog-get-roots-gate.sh` | `02` (негативы/позитив), `03` (побайтное совпадение с рендером) |
| источник (values-патч) включает гейт | `320a-ct-enable.patch` → `fulcio.init.extraInitContainers` | `03` |
| производный ограниченный diff | `limited-fulcio-patch.json` (в каталоге этого evidence) | `03`, `verify_327_package.py` |
| конфиг Fulcio | `limited-fulcio-config-merge.json` | `03` |
| CT-объекты (12) | `limited-ct-objects.yaml` | `03` |

Гейт `verify-ctlog-get-roots` запускается **после** chart-ового ожидания (chart не позволяет
убрать своё `check-ctlog-health` через values — `extraInitContainers` рендерятся только внутри
того же `if init.enabled`) и падает при любом исходе, кроме:

1. HTTP-статус **ровно 200** (`curl -w '%{http_code}'`, сравнение со строкой `200`) и непустое тело;
2. тело — **один целый** JSON-документ (после него нет данных), корень — объект, ровно один ключ
   `certificates` верхнего уровня (дубликат — отказ), значение — массив строк, каждая строка —
   каноническая base64 (`length % 4 == 0`, алфавит, `=` только в конце);
3. каждый элемент **декодируется** (`base64 -d`) в DER SEQUENCE, у которого
   `длина заголовка + объявленная длина контента == фактический размер декодированного файла`
   (indefinite `0x80`, неманимальная длина, заголовок > 4 байт — отказ), контент ≥ 300 байт, и
   первый внутренний элемент — снова SEQUENCE (`TBSCertificate`).

Негативы — по одному на каждую границу контракта (статус, грамматика JSON, размещение и дублирование
ключа, base64-грамматика, форма и длина DER, нижняя граница, сеть): 37 случаев, каждый прогоняется
в rootfs закреплённого образа `curlimages/curl@sha256:935d9100…` (`chroot`), под host `busybox sh`
и под `dash`; проверяется `rc == 1` и собственная диагностика `CT-GATE:`, а не любой не-ноль.
Позитивы: реальный корневой сертификат контура, два сертификата с pretty-print, тело с `\n` на конце,
сертификат ровно на нижней границе. Полная таблица границ — `docs/p8/330-rework.md` §1.

Почему `get-roots`, а не `add-chain`: `add-chain` пишет в журнал, то есть гейт сам мутировал бы
проверяемый объект. Почему непустой `certificates` не даёт ложного отказа: `ctfe`
(`certificate-transparency-go`, `trillian/ctfe/instance.go`) не стартует non-mirror журнал без
`RootsPemFile`, а `get-roots` (`trillian/ctfe/handlers.go`) сериализует ровно эти корни.

## 2. Точный пакет для sign-off

Каталог: `evidence/P8/20261201T102122Z-327-ct-gate-rollback/` (далее `<EV>`).

| артефакт | байт | sha256 |
|---|---|---|
| `limited-fulcio-patch.json` | 6103 | `8433588314e24ca64b105ed8965e53e170017fed830da3e2689b5ee5c85e332e` |
| `limited-fulcio-config-merge.json` | 515 | `e386bc64c002134b050c576d5221f5d56e650c0e7621396ff3fa600f7becf908` |
| `limited-ct-objects.yaml` | 9577 | `92066b4bc66645584ccda02441748cbb13d237f6acb1f25a4752eb8de53d870c` |
| `limited-package.provenance.json` | — | фиксирует chart, baseline, sha гейта, стабильный sha рендера |

Сохранённые объекты pre-state, из которых откатываются (в `<EV>`, байты идентичны `12-*`/`10` #324):
`fulcio-deployment.json` (`2deefc93…`), `fulcio-config-cm.json` (`ba6a4b84…`),
`trust-anchors-cm.json` (`8c18a0ea…`, живое чтение 2026-12-01T10:21Z).

### 2.1 Что именно меняется при применении (и что — нет)

Меняется: `Deployment/fulcio` — только `containers[0].args` и `initContainers`;
`ConfigMap/fulcio-config` — только `data["config.json"]`; создаются 12 CT-объектов
(3×ServiceAccount, ConfigMap `ctlog-config`, 2×Role, 2×RoleBinding, Service, Deployment, 2×Job).
`Job/sigstore-ctlog-createctconfig` создаёт внутри кластера ключ журнала (`ctlog-secret`,
`ctlog-public-key`) и дерево в общем Trillian.

Не меняется: образ Fulcio (`f268bfac…`), `imagePullSecrets: fulcio-registry-pull`,
`ConfigMap/trust-anchors`, Rekor, Trillian-mysql, чужие SA/Role.

### 2.2 Порядок применения (подготовлен, НЕ выполнялся)

```
0) precondition (read-only, обязателен перед окном):
   python3 manifests/sigstore/ct-enable/preflight_prestate.py \
       --pre-dir <EV> --package-dir <EV> --expect pre        # ожидается PREFLIGHT=PRE_STATE, rc 0
1) kubectl apply -f <EV>/limited-ct-objects.yaml
2) kubectl -n sigstore wait --for=condition=complete job/sigstore-ctlog-createctconfig --timeout=10m
   kubectl -n sigstore wait --for=condition=complete job/ctlog-createtree --timeout=10m
3) kubectl -n sigstore patch configmap fulcio-config --type merge -p "$(cat <EV>/limited-fulcio-config-merge.json)"
4) ADMISSION GATE (обязательно, до патча Fulcio): проверка, что CT отвечает по-настоящему —
   тот же скрипт, что попадёт в init container, против живого адреса:
   kubectl -n sigstore port-forward svc/ctlog 6962:80 &   # локальный listen, кластер не меняется
   CT_ROOTS_URL=http://127.0.0.1:6962/ct/v1/get-roots sh <EV>/scripts/ctlog-get-roots-gate.sh
   # ожидается CT-GATE: OK http=200 … ; иначе STOP, откат не нужен — Fulcio ещё не тронут
5) kubectl -n sigstore patch deployment fulcio --type json -p "$(cat <EV>/limited-fulcio-patch.json)"
6) kubectl -n sigstore rollout status deployment/fulcio --timeout=10m
   kubectl -n sigstore get pods -l app.kubernetes.io/name=fulcio     # init-контейнеры прошли → pod Ready
7) preflight после применения: --expect forward → PREFLIGHT=FORWARD_STATE (rc 10)
8) cryptographic check (вне этого пакета): leaf с SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main`
   и embedded SCT, проверенным по доверенному ключу журнала
```

Шаг 4 добавлен намеренно: он проверяет **живой** CT тем же кодом, что и init-гейт, до того как
Fulcio начнёт на него ссылаться; ошибка на этом шаге не требует отката вообще.
Ожидаемая новая revision Fulcio — 3, pod-template hash меняется, образ — нет.

### 2.3 Что НЕ входит в пакет (отдельные допуски)

Публикация якоря `ctlog` в `ConfigMap/trust-anchors` и `docs/architecture/trust-anchors/v1/*`
(сейчас роли `ctlog` нет — `01`, раздел C), правка verifier/tools-пинов, полный Helm upgrade,
выпуск сертификата и подпись Portal, dispatch/deploy.

## 3. Исполнимый откат (`manifests/sigstore/ct-enable/rollback_fulcio_ct.py`)

Откат восстанавливает **сохранённые объекты**, а не переписанные руками значения:

| восстанавливается | источник |
|---|---|
| `args` Fulcio (пустой `--ct-log-url`) | `fulcio-deployment.json` |
| `initContainers` — удаляются | pre-state не имеет их |
| `data["config.json"]` | `fulcio-config-cm.json` (sha `e39bece1…`) |
| 12 CT-объектов — удаляются | `limited-ct-objects.yaml` |

**Никогда не удаляются**: Secret `ctlog-secret`, `ctlog-public-key` (ключ журнала — иначе уже выданные
SCT нечем проверить) и дерево Trillian (часть публичной истории). Полная зачистка — отдельное
решение владельца с предварительной выгрузкой доказательств. Rekor, Trillian, anchors и
`fulcio-registry-pull` не трогаются.

Защитные свойства (каждое проверено тестом, `04`):

1. **Precondition на дрейф.** Перед первой мутацией выполняется read-only сверка: живое состояние
   должно быть ровно тем, что даёт этот пакет (`FORWARD_STATE`), иначе `ROLLBACK=BLOCKED`, rc 3,
   ничего не изменено. `PRE_STATE` (нечего откатывать) и `ROLLED_BACK` (уже откатано) — тоже отказ.
   Ожидаемое forward-состояние не переписано в скрипте: оно вычисляется применением
   `limited-fulcio-patch.json` к сохранённому объекту, поэтому дрейф пакета и дрейф контура ловятся оба.
2. **Порядок fail-closed.** Сначала конфиг, затем pod-template, затем `rollout status`; CT-объекты
   удаляются только после Ready. Если Fulcio не поднялся — CT-объекты остаются (тест `FAKE_ROLLOUT_FAIL=1`: rc 5,
   CT-объекты и ключ на месте), то есть нет половинчатого удаления.
3. **Guard списка удаления — по идентичности, а не по числу.** Файл объектов парсится до мутации и
   должен содержать **ровно** 12 уникальных `(apiVersion, kind, namespace, name)`, по одному разу:
   дубликат, чужой или отсутствующий namespace, другой `apiVersion` при том же `kind/name`,
   пропавший или лишний документ, Secret → `ROLLBACK=REFUSED`, rc 2, и **ноль** вызовов kubectl.
   Удаление адресует эти координаты явно (`delete <Kind>/<name> -n <ns>`), а не `delete -f`:
   ни namespace, ни apiVersion из файла в действие не попадают (`docs/p8/330-rework.md` §2).
4. **Пост-условия.** sha256 pod-template `a8bbe652…`, пустой `--ct-log-url`, отсутствие
   `initContainers`, sha256 `config.json` `e39bece1…`, `Type=github-workflow`, образ `f268bfac…`,
   `fulcio-registry-pull`, 5 якорей без изменений, 0 CT-объектов, ключ **присутствует**.
5. **Нет маскировки rc.** Каждый `kubectl` проверяется; `|| true`, `set +e`, `--ignore-not-found`
   на мутирующих шагах (кроме удаления несуществующего) не используются.

`--dry-run` (по умолчанию без `--apply`) печатает план и ничего не меняет.

## 4. Доверенный контекст: адресные GET (`01`)

Снято с node-01 (`kubectl` v1.36.2, `admin.conf`), только `get`:

| адрес | результат | что это доказывает |
|---|---|---|
| CT `svc/ctlog:80,6962 /ct/v1/get-roots` | `Error from server (NotFound): services "ctlog" not found` | CT-Service отсутствует → адреса для GET нет |
| CT workload (любой `ctlog/ctfe`) | нет ни одного объекта | CT-нагрузки в контуре нет |
| Fulcio `svc/fulcio:http /healthz` | `{"status":"SERVING"}`, pod `1/1 Running` | Fulcio жив, `--ct-log-url=` пуст, `initContainers: []`, revision 2 |
| anchors `ConfigMap/trust-anchors` | 5 ключей, sha256 совпадают с pre-state; роли `fulcio-root`, `fulcio-intermediate`, `rekor`; `ctlog anchor published: False` | якорь `ctlog` не публиковался |
| Portal (`ns portal`) | только CNPG `portal-db` (3/3, healthy) и его сервисы; Deployment/Service приложения нет | адреса Portal-GET не существует; digest приложения сравнивать не с чем |
| Secret (только имена) | `ctlog-secret`, `ctlog-public-key` — ABSENT | ключа журнала в контуре нет; содержимое Secret не читалось |
| Trillian | logserver/logsigner/mysql Running; HTTP admin не публикуется; `ListTrees` не наблюдаем | **существование CT-дерева не установлено** — и не отрицается |

Отдельно, по замечанию #326: `NotFound` от admin-endpoint **не** считается доказательством
отсутствия дерева. Ни один вывод о дереве не делается ни в ту, ни в другую сторону; если дерево
с префиксом `sigstorescaffolding` уже существует, `Job/ctlog-createtree` (`--force=false`) в будущем
окне упадёт — это проверяется на шаге 2 порядка применения, до патча Fulcio.

## 5. Воспроизведение

Чистый клон ветки, chart `scaffold` 0.6.125:

```
python3 manifests/sigstore/ct-enable/verify_327_package.py \
    --evidence evidence/P8/20261201T102122Z-327-ct-gate-rollback --chart /path/to/scaffold
```

Проверяет и агрегирует: рендер и побайтную производность артефактов (`28`), регрессию #320
(`32`), негативы/позитив гейта и офлайн-откат (`63`), полноту двух INDEX (`37 + N`) и статические
guard'ы. Транскрипт чистого клона — `08-clean-clone-verify.txt`: shallow-клон ветки на SHA `21426a0`
(`PACKAGE=PASS checks=131`).

**После реворка #330** команда и числа другие: обязателен `--pinned-rootfs` (гейт-матрица
прогоняется `chroot` в rootfs закреплённого образа), evidence — каталог
`evidence/P8/20261201T110445Z-330-r1-ct-gate-rollback/`, `PACKAGE=PASS checks=264 failed_steps=0`
(рендер/производность `39`, регрессия #320 `32`, гейт-матрица и офлайн-откат `177`, статические
guard'ы `12`, инвентарь applet'ов `4`), полнота индексов `21/21` и `37/37`. Транскрипт чистого
клона — `05-clean-clone-verify.txt` этого каталога. Подробности — `docs/p8/330-rework.md` §4.
Транскрипты: `01` живые GET, `02` гейт, `03` рендер/производность, `04` откат, `05` регрессия #320,
`06` живой preflight + dry-run отката, `07` полнота INDEX #324.

`06` на текущем контуре: `PREFLIGHT=PRE_STATE` (rc 0) и `ROLLBACK=BLOCKED … nothing was changed`
(rc 3) — то есть откат не может сработать случайно, пока пакет не применён.

## 6. Границы и риски для решения о допуске

1. Гейт структурный, не криптографический: он доказывает, что CT отвечает настоящим get-roots,
   но не проверяет ключ журнала и SCT. Это отдельный шаг (п. 2.2, шаг 8).
2. Гейт опрашивает `get-roots` разово; ожидание живой готовности CT — задача chart-ового
   `check-ctlog-health` и kubelet-бэкоффа (падение init-контейнера → повтор пода).
3. Chart-овое ожидание `until curl` остаётся в рендере: values не позволяют его удалить, а форк
   chart'а запрещён границей. Гейт стоит последним и именно он решает допуск.
4. `get-roots` непустого ответа требует сам `ctfe`; если в будущем CT сконфигурируют как mirror
   (без `RootsPemFile`), гейт придётся пересмотреть — сейчас mirror в контуре не используется.
5. Применение и откат требуют окна и отдельного допуска владельца на мутацию production;
   в #327 они не запрашивались и не выполнялись.

## За владельца:

1. Дефект исправляется в **источнике** (values-патч + канонический скрипт), а ограниченный diff
   генерируется из рендера скриптом `build_limited_package.py` и сверяется побайтно — ручное
   дублирование гейта в трёх местах запрещено как класс.
2. Строгий гейт добавлен отдельным init-контейнером `verify-ctlog-get-roots`, а chart-овое
   ожидание `check-ctlog-health` оставлено: удалить его через values нельзя, форк chart'а — вне
   границы; допуск решает последний контейнер.
3. В пакет добавлен шаг 4 (проверка живого CT тем же скриптом через `port-forward`) — чтобы
   недопуск обнаруживался до патча Fulcio и не требовал откат.
4. Откат отказывается работать при дрейфе и восстанавливает сохранённые объекты; ключ журнала и
   дерево Trillian сохраняются, их удаление — отдельное решение владельца.
5. `INDEX` #324 восстановлен коммитом тех же байтов `11-stand-issued-leaf.pem` (`04d960f0…`),
   без нового выпуска сертификата; полнота проверяется механически (`07`). Причина «36 из 37»
   найдена и устранена: правило `*.pem` в `.gitignore` (строка 20) молча не пускало файл в git,
   хотя INDEX его перечисляет. Добавлено **узкое** исключение ровно на этот путь — публичный
   листовой сертификат без `PRIVATE KEY`; частные ключи и ключевой материал CA остаются
   игнорируемыми.
6. Живые GET подтверждают: CT-Service и CT-нагрузки нет, якорь `ctlog` не публиковался,
   Portal-приложения нет. Существование CT-дерева в Trillian **не установлено** и не отрицается.
