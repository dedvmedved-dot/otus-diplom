# #341 (review 3 → delivery): кластерный участок #340 — пакет закрыт, гейт release измерен, PR #342 отревьюирован независимо

- Дата: 2026-12-02T00:35–00:50Z (live-прогон повторён в 00:48Z на тех же байтах раннера, что и в коммите — после lint-правки `export P8C_TEST_LIB=''`)
- Код пакета: `1861211fadbe956c2b95c162cf7233db16e5a7be` (ops/p8c)
- Предыдущее evidence-состояние: `01df112872606c13c56acec2af33c9f1edc0dbaf`
- Роль: engineer (Implementation Engineer). Архитектор — release и OWNER_GATE, владелец — merge/dispatch.
- Мутации в кластере: **0**. Все живые вызовы — GET и `kubectl create --dry-run=server`.

## 1. Три замечания 3-го прохода — что именно изменилось и чем доказано

| Замечание (issue comment 00:13Z) | Изменение | Доказательство |
|---|---|---|
| ID с точностью до секунды, `JOURNAL` из окружения побеждает, append допускает старые строки | `RUN_ID=<ts>-<pid>`; `journal_new_run` резервирует НОВЫЙ файл атомарно (`set -o noclobber`, ретрай `-1..-99`); унаследованный `JOURNAL` печатается и **игнорируется**; `journal_init` отказывается от непустого файла; вызов в `$(...)` запрещён (иначе терялся бы export) | `65-live-selector-journal-dns-facts.txt`: два последовательных dry-run в ОДНОМ `STATE_DIR` → `journal-20261202T004856Z-2032617.tsv` и `journal-20261202T004905Z-2034228.tsv`, оба `rows=0`; dry-run сам печатает путь своего журнала (`61`, последняя строка) |
| `jsonpath {range $k,$v := ...}` не парсится kubectl; recreate-ветки подставляют результат функции без проверки rc/непустоты | `deploy_selector` → go-template + проброс rc + отказ на пустом/мусорном результате; обе recreate-ветки (`dep01-apply.sh`, `switch-image.sh`) читают селектор, проверяют rc и непустоту, и только потом идут в `get pods`; в `postcheck.sh` — отдельный жёсткий вердикт | `65`: `deploy_selector_rc=0 selector=app.kubernetes.io/name=pak-portal`; запрос подов этим селектором возвращает `portal-845fdc9949-6wrr4 Running`; `64`: `PASS Deployment selector read from the live Deployment` |
| DNS-проверка читала документ, но не связывала peer + порт + протокол (5353/UDP+5353/TCP проходил) | `dns_shape_assert` — структурный разбор `spec.egress`: правила разделяются, `to:`/`from:` связывается с `ports` ТОГО ЖЕ правила, номера портов сравниваются точно (`53 != 5353`), неразбираемый документ = провал | `65`: файл из Git → rc=0 `selects kube-dns:53 UDP+TCP`; живой объект отсутствует → rc=1 (ожидаемо); отрицательный контроль 5353/UDP+5353/TCP → rc=1 |

Регрессии в харнессе: `bash ops/p8c/tests/run-tests.sh` → **PASS=43 FAIL=0** (T37–T43 — новые отрицательные на все три пункта).

## 2. Повтор live dry-run (read-only), уникальный журнал, снимки до/после

`00-runner.sh` на node-01, `KUBECONFIG=/etc/kubernetes/admin.conf`, пакет скопирован tar'ом
(md5 `lib.sh=48c425fb…`, `dep01-apply.sh=7a83437a…` совпадают с рабочей ветвью):

- два прогона `dep01-apply.sh --dry-run --keep-tunnel --migrator-probe --scl` → `dry_run_1_rc=0`, `dry_run_2_rc=0`;
- API-сервер принял все объекты (6 NetworkPolicy + Job-проба + HPA + PDB), ничего не сохранил;
- `60-before` vs `62-after` → `diff_rc=0`: те же объекты, те же uid и resourceVersion;
- `postcheck.sh` → `POSTCHECK=FAIL` ровно по пред-релизным критериям (digest/pullPolicy/nodeSelector, 401 публикации без креда, отсутствие netpol/HPA/PDB), всё независимое от релиза — PASS (пробы 200/200/200, живой backend portal→5432, мигратор + ledger, CNPG 3/3, операторские PDB целы, `foreign_objects=0`).

## 3. Гейт release — закрыт, измерено в 00:37Z

`66-live-gate-facts.txt`:

```
GATE=CLOSED reason=versions.lock-image.digest=NOT_VERIFIED (release not consumed)  rc=1
portal/versions.lock: image.digest = "NOT_VERIFIED"
images.lock: <no portal entry>
registry /v2/_catalog = {"repositories":["aiopslab/fulcio"]}
/v2/aiopslab/otus-diplom-portal/tags/list → http=404
контроль: /v2/aiopslab/fulcio/tags/list → http=200
```

То есть switch / DEP-01 / SCL / recreate в live **не выполнялись** — не по ожиданию, а потому что
предусловие наряда («подтверждённый registry digest/lock») не выполнено. `switch-image.sh` в таком
состоянии падает fail-closed (`T22`), `release-precondition.sh` не выдаёт `GATE=OPEN` ни на одной из
проверенных фикстур.

## 4. PR #342 (release-часть #340) — независимое ревью назначенного PR

Полный транскрипт: `67-pr342-independent-review.txt`. Проверено своими руками, не по отчёту:

1. **Пин Go — реальные байты**: `sha256(/root/go1.27.4.tar.gz)=7226736c…` == `GO_SHA256` в workflow == `go_archive_sha256` в `portal/versions.lock` == `portal/tools/pins.lock.json` == метаданные `go.dev/dl` (70680823 байт). Установленный тулчейн — `go1.27.4`.
2. **Сборка/тесты на PR head** (`ce5001c`, worktree, Go 1.27.4): `go mod verify` all modules verified; `go build ./...` rc=0; `go vet ./...` rc=0; `go test -count=1 ./...` — все пакеты ok.
3. **govulncheck до/после**: `origin/main` → **9 findings** (GO-2026-6629, 6617, 6612, 6611, 6610, 6603, 5970, 5026, 4918); PR head → **0 findings**, `rc=0`, `No vulnerabilities found`.
4. **stdlib-находка**: `GO-2026-6859` (CVE-2026-97054, net/http MaxBytesReader) — `stdlib`, fixed `1.27.4` (и `1.26.11`) по vuln DB; бандл её закрывает именно бампом тулчейна.
5. **Пины согласованы с деревьями**: `PINNED_SOURCE_TREE_SHA256=867501aa…` воспроизведён из `git ls-tree -r --name-only c24205d` (4622 записи, python-sorted, newline-joined); `git diff c24205d ce5001c -- portal` пуст (релизный source = portal-дерево PR head); `forgejo_lock_gate.verify_file_inventory` на РЕАЛЬНЫХ инвентарях → `True`, а две отрицательные проверки (удалить файл; source pin == tools pin) → `False`.
6. **Сюита гейта** в реальном checkout `PINNED_TOOLS_SHA=32a38ea`: `89 tests OK`.
7. **Согласованность lock/workflow/манифеста**: `versions.lock` registry = `REGISTRY` = host в `deployment.yaml` = `git.aiopslab.online`; digest намеренно `NOT_VERIFIED`; записи портала в `images.lock` нет (правильно до выпуска); плейсхолдер `REPLACE_WITH_VERIFIED_DIGEST` не даёт задеплоить «как есть».
8. **Секретов в диффе нет**; шаг «Record observed run identity» печатает только `run_id/run_attempt/workflow_sha`, авторизацией не является.

Вердикт ревью: **APPROVED** — в PR #342 (review). Merge и dispatch остаются за `gitaiopslab`/владельцем: main требует approval и merge allowlist, OWNER_GATE выдаётся на наблюдаемый кортеж запуска.

## 5. Что осталось за пределами моей части (не «BLOCKED», а измеренное состояние)

- PR #342: approval инженера получен; merge (allowlist — только `gitaiopslab`) и dispatch `apply_lock` — владелец; после запуска нужен `run_id`/`run_attempt`/наблюдаемый `workflow_sha` для OWNER_GATE.
- После выпуска и подтверждения digest/lock весь кластерный участок — одна команда: `ops/p8c/release-precondition.sh --allow-unswitched` → `switch-image.sh --recreate` → `dep01-apply.sh --keep-tunnel --migrator-probe --scl --recreate` → `postcheck.sh` (11 критериев), с журналом на запуск и UID-precondition откатом.

## 6. За владельца

1. Кластерный участок #340 держится в состоянии «одна команда после релиза»; ни одного изменения в кластере за #341 не сделано и не будет до подтверждённого digest.
2. Ревью PR #342 выполнил сам и отдал approval — это единственный оставшийся инженерный шаг для разблокировки release; OWNER_GATE не имитировал и в комментарии не передавал.
3. Ограничения наряда соблюдены: секретов в git/evidence нет, внешние ns не тронуты, CNPG Cluster не менялся, P8D+ не начат, новых review-цепочек не открывал.

## 7. Файлы этого каталога

`00-runner.sh` — live read-only прогон на node-01; `60/62` — снимки, `63` — их diff, `61` — два dry-run с уникальными журналами, `64` — postcheck baseline, `65` — селектор/журнал/DNS-факты, `66-runner.sh`+`66` — гейт и registry, `67-runner.sh`+`67` — независимое ревью PR #342, `68-adhoc-verification.txt` — ad-hoc проверка самих раннеров (`bash -n`, `shellcheck -S warning`, целостность каталога, отсутствие мутирующих `kubectl`, повтор `ops/p8c/tests` 43/43), `99-sha256sums.txt` — контроль целостности (сам манифест и транскрипт `68` в него не входят: файл не может хешировать себя).
