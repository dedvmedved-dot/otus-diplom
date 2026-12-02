# P8C #352 — деривация forward, TTL-учёт Job-ов и эксклюзивность окна

Кодовая ревизия: `6af735c`. Роль: engineer. Наряд [#352](https://git.aiopslab.online/aiopslab/otus-diplom/issues/352).
База — merge `7a7d768e3fdbdc5916ab8f7a00c2580403120dfc` (PR #350, ветка
`architect/338-window`); рабочая ветка `engineer/352-forward-ttl-lock`. Обязательное
решение — `docs/p8/350-architect-decision.md` @
`861f9b9a6c977d9248f113354869f1c9717d586a`.

Этот пакет **не открывает окно, не обращается к кластеру и не пересматривает прошлое**:
исторические evidence и пакет r2 не изменены ни на байт, окно 02.12.2026 не повторялось,
`DRIFT` r2 задним числом в `PASSED`/`FORWARD_STATE` не переобъявлен. Всё ниже получено
офлайн на `fake_kubectl.py`.

## 1. Что исправлено и почему

### 1.1 Офлайн-деривация forward не воспроизводила API-defaulting

Окно #339 дало `PREFLIGHT=DRIFT` (rc 20) при семантически корректном контуре: живой шаблон
получил на CREATE два поля у каждого **добавленного** init-контейнера
(`terminationMessagePath=/dev/termination-log`, `terminationMessagePolicy=File`), а
`expected_forward()` применял JSON-патч буквально (`339-window-result.md` §4.1).

Исправлено в `preflight_prestate.py`:

* `default_added_containers()` заполняет **только отсутствующие** поля у контейнеров,
  которых не было в сохранённом pre-state: `terminationMessagePath`,
  `terminationMessagePolicy`, `imagePullPolicy` (правило API: `Always` только для тега
  `:latest`/без тега, иначе `IfNotPresent`), `resources: {}`;
* live-поля не фильтруются и не переписываются: любое non-default значение остаётся в
  сравнении и даёт `DRIFT`;
* применённые дефолты печатаются строками `DERIVATION:` и попадают в JSON, поэтому
  деривация проверяема, а не «магическая»;
* ожидаемое состояние по-прежнему выводится из committed `limited-fulcio-patch.json` /
  `limited-fulcio-config-merge.json` и сохранённого pre-state — не переписано руками.

Фикстура `fixtures/fulcio-deployment.forward-window-339.json` — побайтная копия живого
объекта окна (`live-fulcio-deployment.json`, sha256 файла `be4fb94a…`, шаблон `1a628dfd…`).
Она — вход регрессии, а не новое «ожидаемое состояние»: тест C0 проверяет её тождество
источнику, C1 — что живой шаблон окна теперь классифицируется как `FORWARD_STATE` (rc 10).

### 1.2 TTL 3600 делал `FORWARD_STATE` ненаблюдаемым через час

`ct_objects_present` включал два Job-а с `ttlSecondsAfterFinished=3600`; после их
самоудаления любая сверка давала второй `DRIFT` (`339-window-result.md` §4.3). Решение
архитектора: TTL оставить 3600, а состояние разделить на этапы.

`preflight_prestate.py`, `--stage created` (сразу после применения пакета):

* обязательны все **12** идентичностей (`CT_ADMITTED`), оба CT-Secret по именам и для
  каждого Job — `metadata.uid`, `Complete=True`, `status.completionTime`,
  `ttlSecondsAfterFinished=3600`;
* доказательство пишется в `--job-evidence-out` (`p8c-job-evidence/1`) вместе с run ID;
  при любом дефекте evidence **не пишется** (частичное доказательство запрещено),
  `JOB-STATE=DRIFT`, rc 20.

`--stage reconcile` (по умолчанию):

* обязательны **10 постоянных** объектов (`PERMANENT_ADMITTED`);
* Job может отсутствовать только если `now >= completionTime + ttl` **этого** Job-а и
  сохранено доказательство UID+успеха **для этого run ID**; иначе — `early loss` → `DRIFT`;
* сохранившийся Job сверяется с доказательством: UID, `Complete`, `completionTime`,
  TTL=3600; несовпадение/`Failed`/TTL≠3600/нет `completionTime` — `DRIFT`;
* нет evidence, evidence другого запуска, `complete != true`, TTL≠3600 — `DRIFT`;
* отсутствие Job-а само по себе **не** расширяет разрешение rollback: без доказательства
  состояние `DRIFT`, откат блокируется.

`rollback_fulcio_ct.py` использует тот же `compare()`: `FORWARD_STATE` теперь включает
TTL-учёт, а post-check после отката остаётся `ROLLED_BACK` (Job-ы удалены откатом, ключ и
дерево сохранены).

### 1.3 Дублирующий запуск окна

`window_lock.py` реализует решение дословно:

* `acquire` публикует lock атомарно (`os.link` полностью записанного temp-файла): либо
  lock есть целиком, либо его нет; конкурирующий процесс получает `FileExistsError` и
  rc 30, содержимое чужого lock не читается как разрешение и не перезаписывается;
* в lock: run ID, владелец, `utc_acquired`, host, pid; **перехвата по возрасту нет** —
  старый lock остаётся блокирующим до явного `release` владельцем;
* `run` = acquire → уникальный OUT (`os.mkdir`, без повторного использования) → запуск
  команды с `P8C_RUN_ID`/`P8C_LOCK_DIR`/`P8C_OUT` → release; проигравший (30) и повтор
  run ID (31) команду **не запускают**;
* `release` принимает только свой run ID (иначе 32);
* `preflight_prestate.py` и `rollback_fulcio_ct.py` **до первого `kubectl`** и до записи
  любого OUT-файла вызывают `window_lock.verify(lock_dir, run_id)`; без своего lock —
  rc 30, ноль вызовов кластера, ноль записей.

Порядок окна: один `window_lock.py run --lock-dir D --out-root E --run-id R -- owner -- …`
на всё окно; внутри — `--stage created` сразу после `apply` (сохраняет доказательство
Job-ов), затем `--stage reconcile --job-evidence E/R/job-evidence.json` с тем же `--run-id`.

## 2. Контракты (стабильные)

| код | preflight | rollback |
|---|---|---|
| 0 | `PRE_STATE` / `CREATED` (этап создания) | dry-run или успешный откат |
| 10 | `FORWARD_STATE` | — |
| 11 | `ROLLED_BACK` | — |
| 20 | `DRIFT` (включая любую ошибку TTL-учёта) | — |
| 1 | ошибка чтения/аргументов | ошибка чтения |
| 2 | — | guard удаления отказал |
| 3 | — | предусловие не `FORWARD_STATE` (в т.ч. ранняя потеря Job) |
| 30 | lock не принадлежит запуску | lock не принадлежит запуску |
| 31/32 | — | — / release не владельцем (в `window_lock.py`) |

## 3. Матрица проверок (офлайн, `fake_kubectl.py`)

Полный прогон — `test_package_327.py` в чистом клоне `6af735c`: `RESULT=PASS checks=405 failed=0`, `verify_327_package.py` — `PACKAGE=PASS checks=505 failed_steps=0`; индекс evidence — `RESULT=PASS listed=12 present=12 unlisted=0`. Логи —
в `evidence/P8/20261202T094324Z-352-forward-ttl-lock/` (`01-test-run.txt`, `02-package-verify.txt`).

| # | проверка | ожидание | факт |
|---|---|---|---|
| C0 | фикстура окна = сохранённый живой объект; шаблон `1a628dfd…` | равно | PASS |
| C1 | живой шаблон окна (с API-дефолтами) | rc 10, `FORWARD_STATE`, `diffs=[]`, `DERIVATION:` есть | PASS |
| C2 | 4 non-default изменения (Policy, Path, imagePullPolicy, удалённый Path) | rc 20, `DRIFT`, `pod_template_sha256` | PASS |
| C3 | создание: 12/12 + оба Job Complete | rc 0, `JOB-STATE=CREATED`, evidence с UID/complete/completionTime/TTL | PASS |
| C3 | создание: Job отсутствует / не подтверждён | rc 20, evidence не пишется | PASS |
| C4 | оба Job присутствуют до TTL | rc 10 | PASS |
| C4 | один Job отсутствует ровно на своём TTL, второй присутствует | rc 10 | PASS |
| C4 | оба Job отсутствуют после своих TTL, evidence есть | rc 10 | PASS |
| C4 | ранняя потеря (до собственного TTL) — один и оба | rc 20, `early loss` | PASS |
| C4 | потеря постоянного объекта (`Service/ctlog`) | rc 20 | PASS |
| C4 | сохранившийся Job: не Complete / Failed / UID≠ / TTL≠3600 | rc 20 | PASS |
| C4 | нет evidence / evidence другого run / TTL 1800 / complete≠true | rc 20 | PASS |
| D1 | два одновременных запуска с общим lock | ровно один rc 0, один rc 30; проигравший без OUT и без команды | PASS |
| D2 | старый lock (2020, mtime 0) | rc 30, lock не изменён, перехвата нет | PASS |
| D3 | повтор run ID/каталога OUT | rc 31, команда не запускается | PASS |
| D4 | preflight без lock | rc 30, ноль `kubectl`, нет JSON-OUT | PASS |
| D5 | rollback без lock | rc 30, ноль `kubectl`, store байт-в-байт | PASS |
| D6 | rollback при `DRIFT` (ранняя потеря) | rc 3, нет `patch/delete/rollout`, store не изменён | PASS |
| D7 | post-TTL отсутствие **без** evidence | rc 3, store не изменён (TTL сам по себе не разрешение) | PASS |
| D8 | post-TTL отсутствие **с** evidence | rc 10; dry-run rc 0 без мутации | PASS |
| D9 | release чужим run ID | rc 32, lock владельца цел | PASS |
| B | guard удаления: 12 уникальных четвёрок, дубликат/чужая ns/нет ns/чужой apiVersion/лишний/Secret | rc 2, ноль `kubectl` | PASS |
| B | откат: восстановление args/initContainers/config, ключ и дерево сохранены | rc 0, `ROLLED_BACK` | PASS |
| B | отказ rollout после restore | rc 5, CT-объекты и ключ не удалены (fail-closed) | PASS |

## 4. Изменённые файлы

| файл | изменение |
|---|---|
| `manifests/sigstore/ct-enable/preflight_prestate.py` | API-defaulting деривации; `--stage created/reconcile`; TTL-учёт; обязательный lock-guard (**run ID + capability**); `--run-id/--lock-dir/--token-file/--job-evidence/--job-evidence-out`; часы — только системные (#355) |
| `manifests/sigstore/ct-enable/rollback_fulcio_ct.py` | lock-guard до guard'а/первого kubectl/OUT; TTL-учёт в предусловии и post-check; `--job-evidence/--run-id/--lock-dir/--token-file`; `--now` удалён (#355) |
| `manifests/sigstore/ct-enable/window_lock.py` | новый: атомарный замок окна, уникальный OUT, capability-токен при захвате, release только своего экземпляра (#355) |
| `manifests/sigstore/ct-enable/test_package_327.py` | секции C (деривация+TTL) и D (замок+fail-closed откат); B переведён на lock и evidence |
| `manifests/sigstore/ct-enable/verify_327_package.py` | статические guard'ы #352 |
| `manifests/sigstore/ct-enable/fixtures/*` | фикстура живого шаблона окна + provenance |
| `manifests/sigstore/ct-enable/README.md` | таблица инструментов и раздел #352 |
| `docs/p8/352-forward-ttl-lock.md` | этот документ |
| `evidence/P8/20261202T094324Z-352-forward-ttl-lock/` | транскрипты прогонов, копии скриптов, INDEX |

Исторические `evidence/P8/**` и пакет r2 не изменялись: ни один файл под
`evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` не тронут (проверяется
`git diff --stat 7a7d768..HEAD -- evidence` в evidence-каталоге).

## 5. Границы

* Кластер не читался и не изменялся; `kubectl` в тестах — только `fake_kubectl.py`.
* Окно не открывалось; TTL 3600, пакет r2 и anchors — без изменений.
* Прошлый `DRIFT` r2 не переобъявлен успехом; `PASS` выдаётся только офлайн-проверкам
  этого пакета.
* Слияние PR — архитектор; откат/доведение прода — отдельный допуск.

## 6. За владельца

- **За владельца: единственный способ исправления — новая версия пакета, а не правка r2.**
  Ожидаемое состояние выводится из committed артефактов; r2 остаётся исторической записью
  и не пересчитывается.
- **За владельца: этапы создание/сверка разделены.** `--stage created` обязателен сразу
  после применения пакета: только там есть UID и `completionTime`, которые потом нельзя
  восстановить. Это делает доказательство частью процедуры окна, а не памяти исполнителя.
- **За владельца: TTL 3600 не меняется.** Учёт ведётся по индивидуальному дедлайну
  каждого Job-а; отсутствие без доказательства — `DRIFT`, а не основание для отката.
- **За владельца: замок без перехвата по возрасту.** «Старый» lock блокирует до явного
  `release` владельцем; автоматическая уборка запрещена, чтобы не вернуть гонку #339.
- **За владельца: r2 → успех задним числом не переобъявляется.** Живой шаблон окна
  используется только как офлайн-фикстура деривации.
- Эскалация владельцу не требуется: деньги, доступы, внешняя DNS и sign-off на мутацию
  не затрагиваются; кластерных операций нет.
## 7. Доводка по решению #354 (наряд #355)

Ревью архитектора `docs/p8/354-architect-review.md` @ `dd9e837b55ea4468a06326f532d867b0e393c377`
отклонило слияние #353 по двум пунктам. Оба исправлены в существующем PR, без нового ревью,
без кластера, без r2, без окна.

### 7.1. Владение замком — capability, а не совпадение строки

Было: `verify`/`release` сравнивали только `run_id`; поле `owner` записывалось, но не
проверялось. `run_id` печатается, коммитится и цитируется в отчётах — его может ввести любой.
Поэтому «проверка владельца» сводилась к проверке атрибута evidence.

Стало (`window_lock.py`, схема `p8c-window-lock/2`):

* `acquire` генерирует случайный 256-битный токен, пишет в замок `instance` (32 hex) и
  `token_sha256 = SHA-256(instance + ":" + token)`; в открытом виде токен не сохраняется;
* `run` держит токен в памяти и передаёт дочернему процессу через `P8C_LOCK_TOKEN`;
  `acquire --token-file` создаёт файл прав 0600 с `O_EXCL` (повторное использование — rc 34),
  поэтому токен не попадает в общий транскрипт;
* `verify(lock_dir, run_id, token)` требует и run ID, и capability: совпал run ID, но нет
  токена или он чужой — rc 32 (NOT_OWNER). Проверка стоит до guard'а списка удаления, до
  первого `kubectl` и до любой записи OUT — и в `preflight_prestate.py`, и в
  `rollback_fulcio_ct.py` (оба принимают `--token-file`, по умолчанию `$P8C_LOCK_TOKEN`);
* `release` — compare-and-delete конкретного экземпляра: после `verify` файл перечитывается,
  `instance` и `token_sha256` должны совпасть, затем сверяется inode; иначе rc 32 и файл
  остаётся. Удалить замок преемника нельзя даже с тем же run ID: дайджест привязан к
  `instance`;
* замок прежней схемы не читается «на глаз»: schema-проверка даёт rc 33 (fail-closed).

### 7.2. Тестовые часы удалены с боевого пути

Было: `--now` принимался `rollback_fulcio_ct.py` и в `--dry-run`, и в `--apply`, поэтому
штатный интерфейс мутаций мог «переставить» время и признать дедлайн отсутствующего Job-а
наступившим.

Стало:

* `--now` удалён из `rollback_fulcio_ct.py` **и** из `preflight_prestate.py`; оба используют
  только `utc_now()` = системные UTC. `rollback --apply --now ...` → rc 2 (argparse), ноль
  вызовов `kubectl`, store байт-в-байт;
* инъекция часов осталась только внутри офлайн-теста: `run_with_clock()` импортирует модуль,
  подменяет `utc_now` в процессе и вызывает `main()`; CLI-флага для этого нет;
* положительный dry-run после **реального** дедлайна сохранён: фикстура с
  `completionTime=2026-12-01T00:00:00Z` и TTL 3600 (дедлайн `01:00:00Z`) при системных часах
  даёт `FORWARD_STATE` rc 10 с evidence и rc 0 на `--dry-run`; без evidence тот же контур —
  rc 3. Отдельная проверка утверждает, что системное время уже за дедлайном, поэтому
  положительный кейс не «пустой».

### 7.3. Новые проверки (все офлайн, `fake_kubectl.py`)

Положительные:

* `acquire` пишет capability-файл 0600, в замке только `SHA-256(instance:token)`, сам токен в
  файле замка отсутствует; `verify` с токеном → 0; `release` владельцем → 0, затем `verify`
  → 30;
* post-deadline контур с per-Job evidence при системных часах → `FORWARD_STATE` 10 и
  `--dry-run` 0 без мутаций.

Отрицательные:

* тот же run ID **без** capability: `rollback --apply` → 32, `preflight` → 32, ноль вызовов
  `kubectl`, ноль OUT-файлов, замок владельца байт-в-байт;
* чужой/поддельный токен → 32 (и для `verify`, и для `release`), замок цел;
* `release` при подменённом `instance` (преемник с тем же run ID) → 32, файл не тронут;
* `rollback --now` (и в `--dry-run`, и в `--apply`) → rc 2 до чтения кластера, store
  неизменен; `--help` обоих инструментов не содержит `--now`;
* повторное использование capability-файла → 34, замок не публикуется;
* прежняя схема замка → 33.

Контроль непустоты: новая матрица прогоняется против кода ревизии `b86f3e4` (до правки).
Там `verify(run_id)` без токена возвращает 0, `release` удаляет подменённый экземпляр,
а `rollback --now 10:01 --apply` **выполняет мутацию** (rc 0) — ровно то, что запретил
архитектор. Транскрипт — `03-prefix-negative-control.txt`.

### 7.4. Прогоны

* `test_package_327.py` в чистом клоне: `RESULT=PASS checks=434 failed=0` (было 405; +29
  проверок #355);
* `verify_327_package.py` в чистом клоне: `PACKAGE=PASS checks=543 failed_steps=0` (было 505;
  +9 статических guard'ов #355, включая запрет `--now` и обязательность capability);
* `evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` не изменён (`git diff --quiet` rc 0);
  кластер не читался, окно не открывалось, Secret не читался, мутаций и допуска нет.

### 7.5. За владельца

- **За владельца: capability-токен, а не подпись/внешний KMS.** Замок локален для хоста окна;
  угроза — случайный дубль запуска и повторное использование run ID, а не сетевой атакующий.
  Токен 256 бит в файле 0600 и `$P8C_LOCK_TOKEN` закрывает именно этот класс.
- **За владельца: схема замка v2 без обратной совместимости.** Старый замок → rc 33; это
  безопаснее, чем «дочитать» его без доказательства владения. Окно следующего запуска
  начинается с нового `acquire`, миграция не нужна.
- **За владельца: `--now` удалён и из read-only preflight.** Единый контракт «часы только
  системные» проще проверять, чем «часы можно там, где не мутирует»; положительный
  post-deadline кейс сохранён фикстурой в прошлом.
- **За владельца: слияние не выполняется.** PR #353 остаётся OPEN; решение о merge — за
  архитектором (#355 → новая review-задача).
