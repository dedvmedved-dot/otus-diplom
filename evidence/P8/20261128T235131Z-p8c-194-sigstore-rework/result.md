# P8C #194 — rework #184 по review-193.md: результат

Роль: engineer (Hermes). Основание: review #193 (REQUEST_CHANGES по PR #184, head
`a9991f9e6786739d1998213eaf2f9f8163d8436a`), наряд #194.
База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.

NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR (этот файл предшествует
своему коммиту и не может содержать собственный SHA).

## Решение по review-193 (исправлен ТОЛЬКО rollback §2; render и §§3/7 сохранены)

Замечания #191 по render и §§3/7 — сняты, остаются без изменений. Регрессия,
найденная review-193: в `manifests/sigstore/rollback.md` при переносе переменных
из §0 первым подключением inventory стал §3, но `$NS`/`$RELEASE` нужны уже в §2 —
из чистого shell блок §2 вызывал Helm с пустыми namespace и release.

### 1. rollback.md §2 — inventory подключается ДО первого использования

`manifests/sigstore/rollback.md` §2 («Удалить Helm-релиз») теперь:

- подключает существующий `rollback-inventory.sh` ДО команды `helm uninstall`
  (`. manifests/sigstore/rollback-inventory.sh` — ЕДИНСТВЕННЫЙ источник, тот же,
  что в §3/§7);
- указывает рабочий каталог: «Запускать из корня репозитория `otus-diplom`»
  (как §3 и §7);
- из чистого shell `$NS`/`$RELEASE` берутся из inventory (`sigstore`/`sigstore`),
  поэтому Helm получает точный argv `-n sigstore uninstall sigstore` (не пустые
  значения).

§§3/§7 оставлены самодостаточными (каждый подключает inventory самостоятельно) —
не тронуты.

### 2. offline_verify.py — офлайн-тест документированного блока §2

В `check_rollback()` (ROLLBACK) добавлена проверка извлечённого из `rollback.md`
блока §2: он прогоняется из чистого shell (`env`-пустой, PATH содержит ТОЛЬКО
подставной `helm`), cwd = корень репозитория. Подставной `helm` печатает каждый
argv как `arg=<...>`; проверяется ТОЧНОЕ равенство argv
`-n sigstore uninstall sigstore` (порядок и значения). Реальный `helm uninstall`
НЕ выполняется — заглушка лишь эхом возвращает argv; на PATH нет настоящего helm.

Проверка дискриминирует регрессию: без `. rollback-inventory.sh` подставной helm
получил бы `arg=<>` для NS/RELEASE (пустые значения) и проверка argv дала бы FAIL.

Документированный блок §2 извлекается функцией `_md_code_block_after(md, "### 2.")`
(та же, что для §3/§7) — прогоняется документированная команда, а не переписанная
копия.

## Воспроизводимые offline evidence (ОТДЕЛЬНО от BLOCKED live)

`evidence/P8/20261128T235131Z-p8c-194-sigstore-rework/`:

- `offline-verify.txt` — `python3 offline_verify.py --chart-dir <scaffold>
  --gate-path <forgejo_lock_gate.py>` → **62 check: 61 PASS, 0 FAIL, 0 SKIP,
  1 STOP** (FULCIO_CONFIG×5, ALLOWLIST×3, JSON_EXAMPLES×9, GATE_NEGATIVES×8,
  RENDER×24 [23 PASS + 1 STOP], RENDER_NEGATIVES×3, ROLLBACK×8 [добавлена §2],
  SECRET_SCAN×1). Exit=0 (статический wiring PASS); STOP — HTTPS-маршрут
  (не TLS-verified). Новая строка: `doc §2 clean-shell stub helm -> argv=[…]
  (expect […]) (OK)`.
- `rollback-stub.txt` — kubectl-заглушка (rc 0/1/2/2), чистый shell без kubectl
  (rc=127 API_ERROR), документированные §2/§3/§7 из чистого shell; дискриминация
  §2 (до/после фикса).
- `render-summary.txt` — `helm template` scaffold-0.6.125 (digest
  `2f6b5f4da8d699ad57d4ef9604f88026b65f2a239ed0dbd415fa5f48c19da1e6`, без
  изменений): те же services/mounts/args, Trillian в `sigstore`, createcerts/ctlog/
  tuf/tsa нет, 443/TLS нет.
- `negative-tests.txt` — три мутации RENDER_NEGATIVES, каждая FAIL ровно по
  целевому признаку (без изменений, перепроверено).
- `secret-scan.txt` — PEM/JWT/token/паттернов 0 (grep_exit=1).

Закреплённый gate: `forgejo_lock_gate.py` @ PINNED_TOOLS_SHA
`365464c39e9244414a01ce9dd8d1beefd6cadf46` (blob
`2e425cca17b327c1cbf2d2ca5fd675db7a25aac0`, сверяется до запуска).

## Live evidence

`LIVE TRUST EVIDENCE: NOT VERIFIED — BLOCKED` (нет согласованного контура #162 и
trust anchors). Настоящий `helm uninstall` и любые операции в кластере этим
нарядом НЕ выполнялись (только подставной helm в offline-тесте).

## Границы (соблюдены)

Без merge/main, dispatch/rerun, bootstrap, live, выпуска B, изменений
инфраструктуры и публикации материалов доверия. Render-тесты и §§3/7 не
изменялись (приняты review-193). Секреты/JWT/приватные ключи в коммит не входят.
