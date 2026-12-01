# evidence index — P8C #335: свежий GET-only preflight CT/Fulcio (2026-12-01T20:52:59Z … 20:53:06Z UTC)

Наряд [#335](https://git.aiopslab.online/aiopslab/otus-diplom/issues/335) по решению
архитектора `94b598e` (`docs/p8/334-window.md`). Роль: engineer. Коммит, на котором снят
транскрипт: `94b598e` (ветка `architect/334-window` → рабочая `engineer/335-preflight`).
Пакет r2 — `evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` на `4320ff6`
(этот же каталог, байты не менялись).

**Что это.** Одно живое read-only измерение состояния контура перед предполагаемым окном.
Разрешены были только GET и только двумя инструментами наряда: `live_targeted_gets.sh` и
`preflight_prestate.py --pre-dir <r2> --package-dir <r2> --expect pre`. Содержимое Secret не
читалось — только имена. Ни `apply`, ни `patch`, ни `delete`, ни `rollout`, ни `exec`, ни
выпуска сертификата, ни подписи, ни публикации anchors, ни dispatch/deploy не было.
Этот наряд **не** является бронью окна и **не** является разрешением: он не исполняет мутации
даже при поступлении sign-off.

**Доверенный контекст.** `node-01` (172.30.140.101), `KUBECONFIG=/etc/kubernetes/admin.conf`
(mode 600 root:root), контекст `kubernetes-admin@pak-portal`, кластер `pak-portal`,
сервер `https://172.30.140.100:6443`, kubectl v1.36.2, Python 3.11.2, PyYAML 6.0.
Все значения — из шапки `01-run-transcript.txt`.

**Результат.** `PREFLIGHT=PRE_STATE`, `RC_PREFLIGHT=0`; `RC_LIVE_TARGETED_GETS=0`.
JSON: `preflight-live.json` (`e5c9dd70…`), `state=PRE_STATE`, `diffs=[]`.
SHA этого JSON, напечатанный внутри транскрипта (`SHA256_PREFLIGHT_JSON=e5c9dd70916a2650…`),
совпадает с SHA скопированного файла — файл в каталоге является ровно тем, что произвёл прогон.

**Ключевое наблюдение о разметке.** `live_targeted_gets.sh` печатает заготовленные строки
(разделы и `## INTERPRETATION:`). По требованию наряда они не считаются наблюдениями, поэтому
`02-static-vs-observed.txt` механически делит транскрипт: 26 строк — литералы инструментов
(STATIC), 165 — байты, которых нет ни в одном источнике (OBSERVED). Наблюдениями в отчёте
служат только OBSERVED-строки.

**Чего наблюдение не даёт.** Существование CT-дерева в Trillian из этой позиции **не
наблюдалось**: HTTP-admin поверхности `ListTrees` в контуре нет, а `NotFound` на прокси
`svc/ctlog` доказывает отсутствие Service, а не дерева. Состояние дерева — **UNOBSERVED**.

## Артефакты и транскрипты

| файл | байт | sha256 |
|---|---|---|
| `01-run-transcript.txt` | 12542 | `b376530a9b5304ee0ecec82fb4997dc26fde98dbaf22a68096c90923c7780a19` |
| `02-static-vs-observed.txt` | 25061 | `e9580ec1aed71ef9a6fd4a0f2917a186d794f7f1c569786776ec32773d4f87bf` |
| `classification.json` | 35467 | `d53bd2b9c40fef3564a4a2b4b2f92eba297d2b7b268a19f9f7d2dbc35f95c9ed` |
| `03-index-self-check.txt` | 177 | `4c6c7b4e94415211635eb8d1424c513dcf2cddf5625687a2729b3135cc502281` |
| `preflight-live.json` | 1438 | `e5c9dd70916a2650b9d05ca54319a509f730a2e6b31457f5834264ae5f09f686` |
| `scripts/live_targeted_gets.sh` | 7723 | `166e0fe61e014678579f3379fbd8be93ec5cdc633c4d4c764fc040ee27a4925d` |
| `scripts/preflight_prestate.py` | 17163 | `b3f113a0b08a0df781c663adcfe797da2d3d6c7aa9991895a92023abf249be13` |
| `scripts/run_preflight_335.sh` | 3126 | `9214fbdcb6ce141d83ea98b0b37c877b119495137a551fbda0213bfa2a2bcc1d` |
| `scripts/classify_transcript.py` | 5722 | `afe7a7ae3a4179e15e0461ce66d5fc5fe2e5d6cce3bec0a398773cebff04ee17` |
| `scripts/verify_evidence_index.py` | 3388 | `8ee338849abfd4066ca6581a4c7000d79feb725503e55ca4000c8b04ae75bf54` |

Оба исполняемых инструмента — байт в байт копии из r2: `166e0fe6…` и `b3f113a0…` совпадают
со строками `scripts/live_targeted_gets.sh` / `scripts/preflight_prestate.py` в
`evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault/INDEX.md`, то есть исполнялся ровно
тот код, который прошёл ревью r2, а не локальная правка.

Входные данные, зафиксированные в шапке транскрипта (sha256 на узле перед прогоном) — те же,
что в индексе r2: `limited-ct-objects.yaml` `92066b4b…`, `limited-fulcio-patch.json`
`7a49dc13…`, `limited-fulcio-config-merge.json` `e386bc64…`, `fulcio-deployment.json`
`2deefc93…`, `fulcio-config-cm.json` `ba6a4b84…`, `trust-anchors-cm.json` `8c18a0ea…`.

## Что чем воспроизводится

| доказательство | команда |
|---|---|
| `01-run-transcript.txt` | на узле: `bash scripts/run_preflight_335.sh <out-dir>` при `KUBECONFIG=/etc/kubernetes/admin.conf`; внутри — ровно два нарядных вызова, оба с зафиксированным rc |
| `02-static-vs-observed.txt`, `classification.json` | `python3 scripts/classify_transcript.py --transcript 01-run-transcript.txt --bash-source scripts/live_targeted_gets.sh --bash-source scripts/run_preflight_335.sh --python-source scripts/preflight_prestate.py --json-out classification.json` |
| `03-index-self-check.txt` | `python3 scripts/verify_evidence_index.py INDEX.md --allow-unlisted '03-*' --allow-unlisted 'INDEX.md'` — снят на состоянии индекса, где строки `03` ещё нет (поэтому два послабления) |
| полнота индекса после добавления `03` | `python3 scripts/verify_evidence_index.py INDEX.md --allow-unlisted 'INDEX.md'` (сам индекс не индексируется): на финальном коммите даёт `RESULT=PASS listed=10 present=10 missing_or_mismatch=0 unlisted=0` |

Прогон снят на `node-01` из каталога `/tmp/p8c335pre/…` (пути видны в транскрипте); в git
лежат те же байты. Сеть, кластер и объекты между прогоном и коммитом не менялись — коммит
только добавляет файлы.