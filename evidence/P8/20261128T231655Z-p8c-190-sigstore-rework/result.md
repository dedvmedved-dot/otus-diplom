# P8C #190 — rework #184 по review-189.md: результат

Роль: engineer (Hermes). Основание: review #189 (REQUEST_CHANGES по PR #184, head
`b1aea1a2cffc5198f10700e88d4eb081c05b9442`, parent
`199d8af82b78a96204a1769a2a5cc8679374b98e`), наряд #190.
База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.

NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR (этот файл предшествует
своему коммиту и не может содержать собственный SHA).

## Решение по трём пунктам review-189.md

SAN и SCT остаются STOP (без изменений, гейт не ослаблен); live — BLOCKED.

1. **N4a достигает проверки trusted root (точная причина).** `offline_verify.py`
   `_build_artifacts` получил отдельный параметр `tr_ca_uri`: позитивный signing
   config остаётся без изменения (`caUrls[].url == APPROVED_FULCIO_URL`),
   изменяется ТОЛЬКО `certificateAuthorities[].uri` читаемого root. Гейт проходит
   (более раннюю) проверку signing config и отказывает на trusted-root с ТОЧНОЙ
   причиной `trusted root CA URI is not the approved private Fulcio origin` —
   тест утверждает ИМЕННО её (не любой POLICY). Пин root пересчитывается по новым
   байтам. **Blob проверяется ДО запуска**: `git hash-object` гейта должен
   равняться закреплённому `2e425cca17b327c1cbf2d2ca5fd675db7a25aac0`
   (PINNED_TOOLS_SHA `365464c39e9244414a01ce9dd8d1beefd6cadf46`), иначе FAIL.
   **Запрет сети подтверждается**: `_network_denial_prefix` пробует
   `unshare -n`, затем `strace -e inject=socket/connect=EPERM`, и ПОДТВЕРЖДАЕТ
   запрет реальной попыткой connect (должна упасть); без подтверждения запуск
   гейта НЕ засчитывается (SKIP, не PASS).

2. **Имена совпали, HTTPS-маршрут обозначен явным STOP.** `check_render`
   разбирает вывод `helm template` **по kind/name/namespace** (PyYAML
   `safe_load_all`), а не одним regex по всем kinds. Проверяются: порты Service
   (fulcio 80→5555, rekor 80→3000; порта 443/TLS НЕТ), Secret-проекции
   (`fulcio-server-secret` keys `private`/`cert` + env `password`;
   `rekor-signer` key `rekor.key`), args/mounts нужных контейнеров (fileca,
   `--ct-log-url=`, config-path, `/var/run/fulcio-secrets`; file signer +
   `--trillian_log_server.address=trillian-logserver.sigstore`), ВСЕ обращения к
   Trillian в ns `sigstore` (нет `trillian-system`), отсутствие createcerts,
   отсутствие ctlog/tsa/tuf, единый namespace. **HTTPS-маршрут — явный STOP**:
   approved `https://*.svc.cluster.local` требует терминации TLS, которой в
   статическом wiring нет (Service без 443, Ingress `tls: []`); HTTP или смена
   origins не разрешаются. Статический wiring отделён от НЕ исполненной проверки
   TLS (live BLOCKED). STOP задокументирован в `values.yaml` и `README.md`.

3. **Rollback §7 проверяет три Secret по имени.** `rollback.md` §0:
   `NAMED_SECRETS="secret/fulcio-server-secret secret/fulcio-root-key
   secret/rekor-signer"` (с типом `secret/`, не голыми именами) + общий
   `INVENTORY_KINDS` для §3/§7; §3 и §7 сохраняют НАСТОЯЩИЙ rc команды
   (`out=$(...); rc=$?`), а не `$?` после `!`/`grep`; §7 использует
   `--ignore-not-found -o name` (пустой stdout при rc=0 → отсутствует, непустой →
   PRESENT, любой rc≠0 → API_ERROR) и НЕ разбирает stderr по подстроке `NotFound`.
   Каноническая реализация §7 вынесена в `rollback-residue-check.sh` (та же, что
   прогоняется офлайн-проверкой). Офлайн kubectl-заглушка проверяет CLEAN (rc=0),
   одиночный Secret без label (PRESENT, rc≠0), ошибку list и ошибку именованного
   get (API_ERROR, rc≠0).

## Воспроизводимые offline evidence (ОТДЕЛЬНО от BLOCKED live)

`evidence/P8/20261128T231655Z-p8c-190-sigstore-rework/`:

- `offline-verify.txt` — `python3 offline_verify.py --chart-dir <scaffold>
  --gate-path <forgejo_lock_gate.py>` → **47 checks: 46 PASS, 0 FAIL, 0 SKIP,
  1 STOP** (FULCIO_CONFIG×5, ALLOWLIST×3, JSON_EXAMPLES×9, GATE_NEGATIVES×8
  [blob+network+позитив+N4a(EXACT trusted-root)+N4b+N5+SHA+issuer],
  RENDER×17 (16 PASS + 1 STOP), ROLLBACK×4, SECRET_SCAN×1). Exit=0 (статический
  wiring PASS); STOP — HTTPS-маршрут (не TLS-verified).
- `render-summary.txt` — `helm template` scaffold-0.6.125 (digest
  `2f6b5f4da8d699ad57d4ef9604f88026b65f2a239ed0dbd415fa5f48c19da1e6`), разбор по
  kind/name/namespace: Service fulcio/rekor (80→5555/3000), Secret-проекции,
  args/mounts, Trillian в `sigstore`, createcerts/ctlog/tuf/tsa нет, 443/TLS нет.
- `rollback-stub.txt` — kubectl-заглушка, 4 сценария §7: CLEAN / SINGLE_SECRET
  (PRESENT) / LIST_ERROR / NAMED_GET_ERROR (API_ERROR), rc 0/1/2/2.
- `secret-scan.txt` — PEM/JWT/token/паттернов 0; `git diff --check` clean.

Закреплённый gate: `forgejo_lock_gate.py` @ PINNED_TOOLS_SHA
`365464c39e9244414a01ce9dd8d1beefd6cadf46` (blob
`2e425cca17b327c1cbf2d2ca5fd675db7a25aac0`, сверяется до запуска).

## Live evidence

`LIVE TRUST EVIDENCE: NOT VERIFIED — BLOCKED` (нет согласованного контура #162 и
trust anchors). Выдача/N3, TLS на маршруте `.svc.cluster.local`, sign/verify,
attest и откат в кластере не исполнялись этим нарядом. SAN/SCT/HTTPS-TLS —
STOP до решения архитектора.

## Границы (соблюдены)

Без merge/main, dispatch/rerun, bootstrap, выпуска B, изменений инфраструктуры и
публикации материалов доверия. Секреты/JWT/приватные ключи в коммит не входят
(только структуры-примеры и одноразовые fixtures, генерируемые офлайн-проверкой
во временном каталоге).
