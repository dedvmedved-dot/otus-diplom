# P8C #192 — rework #184 по review-191.md: результат

Роль: engineer (Hermes). Основание: review #191 (REQUEST_CHANGES по PR #184, head
`2dcc9ddcb09b47cf7328bcfd16df2cdb765cae2c`), наряд #192.
База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.

NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR (этот файл предшествует
своему коммиту и не может содержать собственный SHA).

## Решение по review-191 (исправлен CHECKER и rollback §3/§7, НЕ TLS-маршрут)

SAN, SCT и HTTPS-маршрут остаются STOP (без изменений, гейт не ослаблен); live — BLOCKED.

### 1. RENDER — связка mount → volume → источник, точные args/Trillian, kind/ns/name

`offline_verify.py` `check_render` разобран на чистую `_render_checks(raw_text)`
(возвращает `(label, detail, ok)`), которую используют И позитивная проверка
(`check_render`), И отрицательная (`check_render_negatives`) — ОДНА реализация
проверки. Индексация рендера — по **kind/namespace/name** (а не kind/name).

- **Secret/config mounts связаны с конкретными volumes И контейнерами** (а не
  «volume объявлен без mount»): `fulcio-cert`→secret `fulcio-server-secret`
  (keys private/cert) монтируется контейнером `fulcio` в `/var/run/fulcio-secrets`;
  `fulcio-config`→configMap `fulcio-config` монтируется контейнером `fulcio` в
  `/etc/fulcio-config`; `rekor-signer-volume`→secret `rekor-signer` (key
  `rekor.key`) монтируется контейнером `rekor-server` в `/var/run/rekor-signer`.
- **Точные args** (элементное равенство, не подстрока): `--ct-log-url=` (пустое),
  `--config-path=/etc/fulcio-config/config.json`, `--rekor_server.signer=…`,
  ТОЧНЫЕ Trillian-эндпоинты `--trillian_log_server.address=trillian-logserver.sigstore`
  и `--trillian_log_server.port=8091`; Service `trillian-logserver` в ns
  `sigstore` (порт 8091); `trillian-system` отсутствует во всём рендере.
- **RENDER_NEGATIVES**: три мутации рендера подаются в ТУ ЖЕ `_render_checks`
  (parse → mutate → re-serialize → проверка), и КАЖДАЯ даёт FAIL ровно по целевому
  признаку (никакой другой признак не регрессирует):
  (а) удалён mount `rekor-signer-volume` у `rekor-server` → FAIL
      `rekor-server mounts rekor-signer-volume`;
  (б) удалён config-mount у контейнера `fulcio` → FAIL
      `fulcio mounts fulcio-config`;
  (в) `--ct-log-url=` → `--ct-log-url=https://ct.invalid` → FAIL
      `fulcio arg --ct-log-url= empty`.
- HTTPS-маршрут — по-прежнему явный **STOP** (Service без 443, Ingress `tls: []`),
  статический wiring отделён от НЕ исполненной проверки TLS.

### 2. ROLLBACK §3/§7 — единый источник inventory, §7 вызывает канонический скрипт

- **ЕДИНСТВЕННЫЙ исполняемый источник inventory** — новый
  `manifests/sigstore/rollback-inventory.sh` (RELEASE/NS/KUBECTL/LABEL/
  NAMED_SECRETS/NAMED_OBJECTS/INVENTORY_KINDS). Его подключают через `.` и §3, и
  канонический скрипт §7; списки больше нигде не дублируются.
- **§3 самодостаточен и без `exit`**: подключает `rollback-inventory.sh`, цикл
  fail-closed на ошибке API; флаг отказа — через `test "$rc" -eq 0` (НЕ прерывает
  оболочку оператора перед §4–§7). Отсутствие kubectl → `INVENTORY API ERROR`
  rc=127 (не пустое «успех»).
- **§7 вызывает тестируемый скрипт** `rollback-residue-check.sh` (напрямую,
  без inline-копии). Шебанг `#!/bin/sh` (абсолютный) + путь к inventory через
  `${0%/*}` (без внешнего `dirname`) — единственная внешняя зависимость скрипта в
  чистом shell — `kubectl`.
- **Точный rc и чистый shell** в `check_rollback`: CLEAN=0, одиночный Secret
  PRESENT=1, ошибки list/named-get API_ERROR=2; БЕЗ kubectl (`PATH=/nonexistent`)
  → API_ERROR rc=127 (НЕ CLEAN); документированные §3 и §7 команды извлекаются из
  `rollback.md` и прогоняются **по отдельности** из чистого shell — §3 → rc=1
  `INVENTORY API ERROR`, §7 → rc=127 `RELEASE_RESIDUE=API_ERROR`.

## Воспроизводимые offline evidence (ОТДЕЛЬНО от BLOCKED live)

`evidence/P8/20261128T233928Z-p8c-192-sigstore-rework/`:

- `offline-verify.txt` — `python3 offline_verify.py --chart-dir <scaffold>
  --gate-path <forgejo_lock_gate.py>` → **61 check: 60 PASS, 0 FAIL, 0 SKIP,
  1 STOP** (FULCIO_CONFIG×5, ALLOWLIST×3, JSON_EXAMPLES×9, GATE_NEGATIVES×8,
  RENDER×24 [23 PASS + 1 STOP], RENDER_NEGATIVES×3, ROLLBACK×7, SECRET_SCAN×1).
  Exit=0 (статический wiring PASS); STOP — HTTPS-маршрут (не TLS-verified).
- `render-summary.txt` — `helm template` scaffold-0.6.125 (digest
  `2f6b5f4da8d699ad57d4ef9604f88026b65f2a239ed0dbd415fa5f48c19da1e6`): Service по
  kind/ns/name, проекции Secret/config **связанные с volumes И контейнерами**,
  точные args Fulcio/Rekor, Trillian-эндпоинты в `sigstore`, createcerts/ctlog/
  tuf/tsa нет, 443/TLS нет.
- `negative-tests.txt` — три мутации RENDER_NEGATIVES, каждая даёт FAIL ровно по
  целевому признаку (baseline round-trip 24/24 OK).
- `rollback-stub.txt` — ТОЧНЫЙ rc заглушки (0/1/2/2), чистый shell без kubectl
  (rc=127 API_ERROR), документированные §3/§7 из чистого shell.
- `secret-scan.txt` — PEM/JWT/token/паттернов 0.

Закреплённый gate: `forgejo_lock_gate.py` @ PINNED_TOOLS_SHA
`365464c39e9244414a01ce9dd8d1beefd6cadf46` (blob
`2e425cca17b327c1cbf2d2ca5fd675db7a25aac0`, сверяется до запуска).

## Live evidence

`LIVE TRUST EVIDENCE: NOT VERIFIED — BLOCKED` (нет согласованного контура #162 и
trust anchors). Выдача/N3, TLS на маршруте `.svc.cluster.local`, sign/verify,
attest и откат в кластере не исполнялись этим нарядом. SAN/SCT/HTTPS-TLS — STOP
до решения архитектора.

## Границы (соблюдены)

Без merge/main, dispatch/rerun, bootstrap, выпуска B, изменений инфраструктуры и
публикации материалов доверия. Секреты/JWT/приватные ключи в коммит не входят
(только структуры-примеры и одноразовые fixtures во временном каталоге).
