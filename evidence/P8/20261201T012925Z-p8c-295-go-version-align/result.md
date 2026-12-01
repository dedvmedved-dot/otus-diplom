# P8C #295 — выравнивание версии Go в Portal workflow с принятой сборкой #236 (офлайн)

Роль: engineer (`hermes-5.187.1.37-engineer`). Наряд: #295 (продолжение #284, по находке ревью #293).
Tier 3, проход 1. `oidc_trust_confirmed=false`; digest `NOT_VERIFIED`.

Read-only по отношению к системе: **push ветки + PR** (как в #292), без dispatch/run/apply,
без merge, без подписи, без публикации, без правки release-lock на verified. Новых ревью-цепочек не открывается.

Runid: `20261201T012925Z`. Ветка: `engineer/295-p8c-go-version-align`.

## 0. Base / head

| Величина | Значение |
|---|---|
| base (старт, head PR #292) | `1e35ec2bb05c085ddfe05e2d57db5ce420dfb768` |
| base задачи (main) | `03a2af14027019803374bc4ed885af0fac8f29ee` |
| head | коммит, содержащий этот файл, на ветке `engineer/295-p8c-go-version-align` (SHA зафиксирован в PR и в комментарии к #295) |
| дельта | 1 функциональный файл: `.forgejo/workflows/p8c-portal-forgejo-release.yml` (+6/−2: две записи env + 4 строки комментария) |

**За владельца:** правка ограничена эффективными значениями toolchain в самом
workflow (env `GO_VERSION`/`GO_SHA256`). Копии `portal/*` в рабочем дереве ветки
(template, `pins.lock.json`, `versions.lock`, `README`, mock в `test_route_e2e.py`)
не являются источником toolchain для исполняемого workflow и не читаются им — они
не меняются (см. §2, классификация). Источник эталона — сам принятый source-пин,
а не отдельная константа в harness.

## 1. Источник эталона (reference) — #236

| Что | Значение | Где зафиксировано |
|---|---|---|
| решение по сборке | `FINAL ACCEPTED` для локального кандидата #234; выпуск/dispatch/apply не разрешены | комментарий `hermes-5.187.1.37-a-arch` в [#236](https://git.aiopslab.online/aiopslab/otus-diplom/issues/236) |
| source SHA принятой сборки | `18d15a28ee3d9102e3611a6b540953059d2363d5` | #236 body; он же `PINNED_SOURCE_SHA` в workflow (не менялся) |
| evidence commit #236 | `012bc390fb195fdc24ff7203409e87b26c3996a1` | комментарий в #236 |
| Go version | `1.27.4` | `src@18d15a28:portal/tools/pins.lock.json` → `binaries[id=go].version`; `portal/versions.lock` → `application.go` |
| Go archive sha256 | `7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840` | те же два файла (`pins.lock.json` sha256; `versions.lock` `go_archive_sha256`) |
| URL | `https://go.dev/dl/go1.27.4.linux-amd64.tar.gz` | `pins.lock.json` |

Harness читает эталон **из дерева по `PINNED_SOURCE_SHA`, который объявлен в проверяемом
workflow**, и требует совпадения `pins.lock.json` и `versions.lock` между собой. Подмена
`PINNED_SOURCE_SHA` на другое дерево не «подгонит» эталон: §3 п.13–16 фиксируют пины.

Почему env workflow — единственный эффективный источник toolchain: оба шага установки
(`test`, `release`) вызывают `src/portal/tools/install-verified-go.sh`, а этот скрипт берёт
`GO_VERSION`/`GO_SHA256` из окружения (`: "${GO_VERSION:?}" "${GO_SHA256:?}"`), качает
`https://go.dev/dl/go${GO_VERSION}.linux-amd64.tar.gz`, сверяет sha256 и ставит
`GOTOOLCHAIN=local` (авто-подкачка toolchain запрещена). Пока env говорил `1.27.3`,
сборка фактически скачивала 1.27.3, хотя принятый source-пин объявляет 1.27.4 — это и было
расхождение из ревью #293.

## 2. Инвентарь всех вхождений версии Go (сопоставление с #236)

| # | Файл (рабочее дерево ветки) | Было | Класс | Решение |
|---|---|---|---|---|
| 1 | `.forgejo/workflows/p8c-portal-forgejo-release.yml` `env.GO_VERSION` | `1.27.3` | **эффективное** (исполняемый workflow → install-verified-go.sh) | → `1.27.4` |
| 2 | тот же файл, `env.GO_SHA256` | `65efbc80…` (sha 1.27.3) | **эффективное** | → `7226736c…` (sha 1.27.4) |
| 3 | `portal/tools/p8c-portal-release.yml.template` | `1.27.3` | неэффективное для workflow: шаблон публикации, исполняется вручную/отдельной задачей; workflow его не читает | не меняется (в дереве `18d15a28` он уже `1.27.4`) |
| 4 | `portal/tools/pins.lock.json` (ветка) | `1.27.3` | неэффективное: workflow собирает `src@18d15a28`, где `1.27.4`; локальная копия — для dev/qualification | не меняется |
| 5 | `portal/versions.lock` (ветка) | `1.27.3` | то же (source of truth сборки — версия в пине `18d15a28`: `1.27.4`) | не меняется |
| 6 | `portal/README.md` | `1.27.3` | документация рабочего дерева | не меняется |
| 7 | `portal/tools/test_route_e2e.py` (mock печати `go version`) | `go1.27.3` | тестовая заглушка, не исполняется в workflow; в пине `18d15a28` тоже `1.27.3` | не меняется |
| 8 | `docs/**` (архитектура, ADR, задания) | исторические записи | исторические документы, не toolchain | не меняется |

Итог сопоставления: **эффективных вхождений ровно два (обе — env workflow), оба выровнены на
`1.27.4`/`7226736c…`; других источников версии Go в workflow нет** (`go1.27.x`/`golang:1.x`/
`setup-go` в файле отсутствуют — проверяется п.11). Копии в `portal/*` рабочего дерева не
влияют на исполняемую сборку и остаются как есть; они выравниваются вместе с rebase дерева
`portal/` на принятый source и не входят в этот наряд (#293 фиксировал расхождение именно workflow).

## 3. Diff

`diff-before-after.txt` (полный). Функциональная часть:

```diff
-  GO_VERSION: "1.27.3"
-  GO_SHA256: "65efbc80fdc1fa2cd2631cad5b481777a68e8725f34e89f50fc6ac714e379b40"
+  # Go toolchain = the ACCEPTED #236 build toolchain, taken from the pinned
+  # source tree itself (src@PINNED_SOURCE_SHA portal/tools/pins.lock.json and
+  # portal/versions.lock): 1.27.4 / 7226736c…  Task #295 aligns this env with
+  # that reference; the two values must stay a matched (version, sha256) pair.
+  GO_VERSION: "1.27.4"
+  GO_SHA256: "7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840"
```

Пины `PINNED_SOURCE_SHA` / `PINNED_SOURCE_TREE_SHA256` / `PINNED_TOOLS_SHA` /
`actions/checkout@…` (×6) **не тронуты** (п.13–16 harness).

## 4. Статическая офлайн-проверка и exit codes

Harness: `verify_portal_go_version_align.py` (этот каталог; офлайн, без сети, только git+локальные файлы).

| Прогон | Команда | Итог | exit |
|---|---|---|---|
| A. Исправленный workflow | `python3 verify_portal_go_version_align.py` | 23/23 PASS | **0** |
| B. Исходный workflow (base `1e35ec2`) | `… --workflow <base> --skip-pin-checks` | 4 FAIL (GO_VERSION, GO_SHA256, остаточный `1.27.3`, negatives не выполнялись) | **1** |
| C. Регресс пинов #292 (реальный gate) | `python3 evidence/P8/20261201T010839Z-…/verify_portal_pin_align.py` | 14/14 PASS | **0** |

Отрицательные контроли внутри A (каждый запускается на копии workflow и обязан упасть):

| Подмена | Ожидание | Факт |
|---|---|---|
| `GO_VERSION`/`GO_SHA256` → пара `1.27.3` | FAIL | rc=1, 3 упавших проверки |
| `GO_VERSION=1.27.4` + sha от `1.27.3` (рассинхрон пары) | FAIL | rc=1, 3 упавших проверки |
| `GO_VERSION=1.27.5` (нет в эталоне #236) | FAIL | rc=1, 2 упавших проверки |
| sha256 с одним изменённым hex-символом | FAIL | rc=1, 2 упавших проверки |

Полные выводы: `verify-portal-go-version-align.txt`, `verify-base-negative.txt`, `recheck-292-pin-align.txt`.

## 5. Критерии наряда

| Критерий | Статус |
|---|---|
| указан источник эталона | да — #236 (`18d15a28`, `FINAL ACCEPTED`), значения из `src@18d15a28:portal/tools/pins.lock.json` + `portal/versions.lock` |
| указаны base/head SHA | да — base `1e35ec2bb05c…` (main `03a2af14…`); head — см. §0/PR |
| сопоставлены все эффективные версии Go workflow | да — §2 (2 эффективных, 6 неэффективных классифицированы) |
| минимальный diff | да — 2 значения env (+4 строки комментария-обоснования), пины не тронуты |
| проверка проходит на исправленной версии | да — 23/23, exit 0 |
| проверка отклоняет подмену на `1.27.3` | да — exit 1 (прогон B и negative-контроль) |
| пины source/tree/checkout не изменены | да — п.13–16 harness + прогон C (14/14) |
| `oidc_trust_confirmed=false`, `NOT_VERIFIED` | сохранено |
| не ждать #290 | да — Fulcio/публикация в этом наряде не затрагивались |
| без публикации/активации/запуска workflow, без merge/apply/подписи | соблюдено |

## 6. Что НЕ делалось

Workflow не запускался и не публиковался; dispatch, `apply_lock`, push образа, подпись,
изменения кластера и release-lock отсутствуют. Сборка не пере-аттестовывалась: этот наряд
устраняет расхождение версии toolchain, а не подтверждает digest. `NOT_VERIFIED` остаётся.
