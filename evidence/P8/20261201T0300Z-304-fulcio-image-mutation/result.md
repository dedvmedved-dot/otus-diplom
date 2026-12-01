# #304 — исполнение GO #302: замена образа Fulcio в `pak-portal` (принято, откат не потребовался)

Роль: Implementation Engineer (`hermes-5.187.1.37-engineer`), Tier 3, один проход.
Наряд: [order.md, SHA e6c69a97](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/e6c69a9798d0f5f4c614a84f6c809298d80b2562/evidence/P8/303-fulcio-order/order.md).
GO владельца: [#302, comment 15829](https://git.aiopslab.online/aiopslab/otus-diplom/issues/302#issuecomment-15829).
План: [mutation-plan.md, SHA 35c9c7eb](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/35c9c7ebef9923b5de146a82f1f0bf7a63ef2150/evidence/P8/20261201T0230Z-299-fulcio-cluster-pull/mutation-plan.md).
Задача: [#304](https://git.aiopslab.online/aiopslab/otus-diplom/issues/304).

Итог: **замена выполнена и подтверждена шестью критериями §5** в окне 10 мин.
Откат не применялся. Все обязательные проверки — PASS. SCT — `NOT PROVEN`,
`oidc_trust_confirmed=false`; сертификаты не выдавались, CT не включался.

## 0. Контекст и время (UTC)

| Параметр | Значение |
|---|---|
| Контекст kubectl | `kubernetes-admin@pak-portal` (подтверждён на node-01) |
| Namespace | `sigstore` |
| Окно исполнения | 2026-12-01T02:58:58Z → 03:05:16Z (наблюдение 6 м 18 с) |
| Мутация №1 (Secret) | 03:00:48Z → 03:00:49Z |
| Мутация №2 (patch) | 03:00:56Z |
| `rollout status` success | 03:01:03Z (**7 с**, лимит 300 с) |
| Проверки §5 сняты | 03:01:11Z – 03:01:12Z |
| Повторная стабилизация | 03:05:04Z (Ready, restarts=0) |

## 1. Предпроверки P1–P5 (все read-only, до записи)

| # | Проверка | Результат |
|---|---|---|
| P1 | pull-verify на `node-01` | **PASS** — 23/23 checks, exit 0, 25 374 206 байт стримингом, `pull-node01.txt` |
| P2 | pull-verify на `node-02` и `node-03` | **PASS** — по 23/23, exit 0 на обоих, `pull-node02.txt`, `pull-node03.txt` |
| P3 | Бэкап состояния | `fulcio-deploy-pre.yaml` (6 874 байта, sha256 `57992de570eb0d17c70794ee165a536fe0ee943cbbac5a0a7ec0f2459dd22333`), `secrets-pre.txt` (7 имён), `hashes-pre.json` |
| P4 | Registry-доступность с узлов | **PASS** — анонимный `/v2/` → 401 за 0.159 / 0.158 / 0.155 с на node-01/02/03; TLS `ssl_verify_result=0`, `Verify return code: 0 (ok)`, LE `CN=YE2` |
| P5 | Поды | все 7 подов `sigstore` — `1/1 Running` |

Зафиксированное исходное состояние: `revision=1`, образ
`ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a…e809f`, `imagePullSecrets` — не задан,
`Secret/fulcio-registry-pull` — отсутствует (`NotFound`), `imagePullPolicy: IfNotPresent`,
`runAsNonRoot: true`, `runAsUser: 65533`, args без изменений (`--ct-log-url=` пуст).
Исходный `/healthz` через `svc/fulcio` → **200** `{"status":"SERVING"}`.

Откат подготовлен **до** записи: `/root/299-mut/rollback.sh` (rollout undo → ожидание
→ удаление только своего Secret → fallback `apply -f fulcio-deploy-pre.yaml` → сверка),
копия в evidence как `rollback.sh`.

## 2. Сделанные записи (ровно два объекта, §3)

1. `Secret/sigstore/fulcio-registry-pull`, тип `kubernetes.io/dockerconfigjson`,
   ключ `.dockerconfigjson`, пользователь `gitaiopslab` (read-`package`, из #290).
   Значение сгенерировано скриптом из файла `0600` (`gen_pull_secret.py`), манифест
   Secret — тоже `0600`; токен **не** передавался в argv, не печатался в лог и не
   попадал в Git. Проверено: `created`, type и набор ключей совпадают.
2. Strategic patch `deployment/fulcio`: образ →
   `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`,
   `imagePullSecrets: [{name: fulcio-registry-pull}]`.

Нормализованный diff pre/post (`manifest-diff.txt`) — изменены **только** два поля
спеки и `revision` 1 → 2; остальное — серверные `metadata`/`status`
(`generation`, `resourceVersion`, `observedGeneration`, `lastUpdateTime`, `message`).

## 3. Критерии успеха §5 (окно 10 мин) — 6/6 PASS

| # | Критерий | Факт |
|---|---|---|
| 1 | `rollout status --timeout=300s` → success | **PASS**, 7 с (`deployment "fulcio" successfully rolled out`) |
| 2 | `imageID` = репозиторий + полный digest кандидата | **PASS**, `git.aiopslab.online/aiopslab/fulcio@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` |
| 3 | `/healthz` → HTTP 200 | **PASS**, 200 `{"status":"SERVING"}` через `svc/fulcio` (port-forward, без exec в контейнер — distroless, `/bin/sh` отсутствует) |
| 4 | нет `fatal`/`panic`; слушает 5555/5554/2112 | **PASS**, 0 совпадений в полном логе (58 строк); `listening on http at 0.0.0.0:5555`, `listening on grpc at [::]:5554`, `/metrics` на 2112 → 200 (38 765 байт) |
| 5 | `revision` = 2 | **PASS**, `2` |
| 6 | `trust-anchors` и `fulcio-tls` без изменений | **PASS**, `configmap/trust-anchors` sha256 `7fd24095297b0a264c4d6fe4bcc2e3e95bafad97bbe927ca3660e96ad2b3f4e4`, `secret/fulcio-tls` sha256 `85b34ac57b2cf411af4d804623f78ea537b97b16521ba99de1caa0dc5555c120` — идентичны pre (`hashes-pre.json` = `hashes-post.json`) |

Дополнительно: под `fulcio-557c596478-6bznp` на `node-03` — `Ready`, `restarts=0`
(проверено на 03:01:11Z и повторно на 03:05:04Z), `Image ID` совпадает с digest,
события: `Pulling` → `Pulled … in 5.217s` → `Created` → `Started`; **аутентифицированный
pull прошёл без 401/403** (стоп-условие п.4 наряда не наступило).
Единственное Warning — единственный `Readiness probe failed: connection refused`
в момент старта (до открытия 5555), далее пробы OK; это не CrashLoop/ImagePullBackOff.

## 4. Вне границ наряда — не делалось

Сертификаты (`/api/v1/signingCert`) не выдавались; CT не включался (`--ct-log-url=`
остаётся пустым, `SCT = NOT PROVEN`); Portal, dispatch, CA, `trust-anchors`,
`fulcio-config`, rekor/trillian/trust — не изменялись; других объектов не создавалось
и не удалялось. `Secret/fulcio-registry-pull` **оставлен** в кластере (нужен для
последующих pull; удаляется только по процедуре откатa §6).

## 5. Откат

Не применялся — ни один триггер §6 не сработал (rollout 7 с, ImagePullBackOff
отсутствует, Ready достигнут, `fatal`/`panic` нет, 5xx нет). Процедура и манифест
pre-состояния подготовлены заранее и приложены (`rollback.sh`, `fulcio-deploy-pre.yaml`).

## 6. За владельца

- Решение о **принятии** замены: выполнено по факту 6/6 PASS §5; sign-off владельца
  на точную мутацию уже был выдан в #302 — повторного запроса не делал (Tier 3).
- Решение **не** запускать откат при единичном `Readiness probe failed` на старте:
  критерий §6 говорит о «под не становится Ready», а под стал `Ready` за 6 с и
  удержал `restarts=0`; откат по транзиентной пробе был бы ложным срабатыванием.
- Проверка `/healthz` выполнена через `kubectl port-forward` (read-only), а не exec
  в контейнер: оба образа distroless, `/bin/sh` отсутствует — exec-способ из §5
  технически неприменим, порт-форвард даёт эквивалентное доказательство.
- Порты сверены не только по логу: `/metrics` на 2112 отвечает 200, т.е. все три
  порта живые.
- Значение registry-креденшела не публиковалось; временные файлы с токеном
  (`/root/299-mut/pull.token` и сгенерированный манифест Secret) удалены после
  подтверждения успеха; сам секрет остаётся в кластере.

## 7. Файлы evidence

`pull-node01.txt`, `pull-node02.txt`, `pull-node03.txt` — 23/23 PASS на каждом узле;
`hashes-pre.json`, `hashes-post.json` — контрольные SHA256;
`secrets-pre.txt` — список имён Secret до мутации;
`fulcio-deploy-pre.yaml` — манифест revision 1 (для отката);
`manifest-diff.txt` — нормализованный diff pre/post;
`pod-log-post.txt` — стартовые строки лога и сводка проб;
`rollback.sh`, `verify_registry_pull.py` — воспроизводимые процедуры.

Секретов, токенов, ключей и приватных значений в evidence нет.