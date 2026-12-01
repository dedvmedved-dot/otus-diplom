# CT/SCT + issuer-Fulcio: подготовленный (НЕ применённый) diff для подписи Portal MVP

P8C #320 (наряд #319). Роль: engineer. **Ничего из этого каталога не применено
к кластеру.** Применение — отдельная мутация прода под sign-off (§«Предмет
sign-off»), с готовым откатом.

Разбор готовности: `docs/p8/320-ct-oidc-readiness.md`.

## Что лежит здесь

| Файл | Назначение |
|---|---|
| `320a-ct-enable.patch` | включает CT log (ctfe) и непустой `--ct-log-url` у Fulcio |
| `320b-fulcio-forgejo-subject.patch` | переключает Fulcio на провайдер `forgejo-subject` (требуемый SAN + привязка к workflow) |
| `fulcio-config.forgejo-subject.json` | точный целевой `config.json` ConfigMap `sigstore/fulcio-config` (справочно и для сверки) |
| `verify_ct_enable.sh` | офлайн-проверка: применимость патчей, ожидаемый рендер, откат |
| `verify_ct_enable.py` | реализация проверок (32 утверждения) |
| `values-baseline.yaml` | **фикстура**: байт-в-байт принятая спецификация `manifests/sigstore/values.yaml` (править нельзя, sha256 закреплён в проверке) |
| `values-baseline.provenance.txt` | происхождение фикстуры: commit/blob/sha256 и правила использования |

## База и происхождение

- Файл, который патчи меняют: `manifests/sigstore/values.yaml`.
- Базовая ревизия: commit `2dcc9ddcb09b47cf7328bcfd16df2cdb765cae2c`,
  blob `37ad5534734a397805143835147c0711531b2ac2`,
  sha256 `4a9106a4ccd0e05eb9b89f164553fa05a6ec123a3573b677e03f177e93808ea4`.
- На `main` каталога `manifests/sigstore/**` нет, поэтому патчи оформлены как
  diff к принятой спецификации (см. §9 отчёта, решение «за владельца» №1).
- Chart, под который рассчитан рендер: `sigstore/scaffold` **0.6.125**
  (subcharts `fulcio 2.11.7`, `rekor 1.8.15`, `trillian 0.5.0`, `ctlog 0.2.72`).

## Проверка (офлайн, без кластера)

```
# chart скачивается в temp (нужна сеть до sigstore.github.io) …
bash manifests/sigstore/ct-enable/verify_ct_enable.sh

# … или использовать уже распакованный chart
bash manifests/sigstore/ct-enable/verify_ct_enable.sh /path/to/scaffold
```

Ожидаемый результат: `RESULT=PASS checks=31 failed=0`.

Проверяется, среди прочего: негативный контроль (без патчей рендер даёт
пустой `--ct-log-url=` и ни одного ctlog-объекта), digest-пины образов,
адрес Trillian у createctconfig, fail-closed initContainer, точные литералы
SAN/workflow в `fulcio-config`, и откат (`git apply -R` → файл побайтово равен
базе, рендер структурно равен базовому).

## Что именно применяется (порядок)

Все шаги — один согласованный допуск, порядок важен.

1. **Подготовить базу.** Взять `manifests/sigstore/values.yaml` принятой
   ревизии и применить патчи:
   ```
   git apply manifests/sigstore/ct-enable/320a-ct-enable.patch \
             manifests/sigstore/ct-enable/320b-fulcio-forgejo-subject.patch
   ```
2. **Снять pre-state (обязательно до записи).** Сохранить `Deployment/fulcio`,
   `ConfigMap/fulcio-config`, `ConfigMap/trust-anchors` и список имён
   `Secret` в `sigstore` (значения Secret не читаются).
3. **Применить значения.** `helm upgrade --install scaffold sigstore/scaffold
   --version 0.6.125 -n sigstore -f values.yaml` (или staged-apply
   отрендеренного манифеста). Создаются: `Deployment/ctlog`,
   `Service/ctlog`, `ConfigMap/ctlog-config`, `Job sigstore-ctlog-createctconfig`,
   `Secret/ctlog-secret` (ключ журнала, генерируется Job'ом — Hermes его не
   читает), `Secret/ctlog-public-key`; изменяется `Deployment/fulcio`
   (`--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding`, initContainer
   `check-ctlog-health`) и `ConfigMap/fulcio-config`.
4. **Дождаться.** `kubectl -n sigstore rollout status deploy/ctlog` и
   `deploy/fulcio` в бюджете ≤ 5 мин; Job createctconfig → `Complete`.
5. **Опубликовать CT-якорь.** Из `Secret/ctlog-public-key` взять SPKI (публичная
   часть — не секрет), записать `v1.ctlog.pem` и роль `ctlog` в
   `v1/manifest.json` (`sha256`, `derSha256Fingerprint`,
   `logId.keyId = base64(sha256(DER SPKI))`, `baseUrl` одобренного origin),
   обновить CM `trust-anchors`. Две независимые сверки (каталог anchors на
   фиксированном коммите + live CM) — как для v1 (no-TOFU).
6. **Согласовать гейт.** `verify_keyless_trust_config` в tools-пине сейчас
   ЗАПРЕЩАЕТ непустой `ctlogs`; он должен разрешать ровно этот ключ. Это
   отдельное изменение tools-пина (`PINNED_TOOLS_SHA`, `POLICY_WORKFLOW_SHA`)
   и отдельный предмет ревью — не входит в эти патчи.

## Критерии приёмки (после применения)

- `kubectl -n sigstore get deploy ctlog` → 1/1 Ready, restarts=0;
- args `deploy/fulcio` содержат **непустой** `--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding`;
- `GET http://ctlog.sigstore.svc/sigstorescaffolding/ct/v1/get-roots` из pod-сети → 200, отдаёт ровно один root;
- пробный (одноразовый, не Portal) сертификат содержит embedded SCT, проверенный инструментом #271;
- `trust-anchors`: 4 роли, `v1.ctlog.pem` совпадает по sha256 с SPKI из Secret, `logId.keyId` совпадает;
- `fulcio-config` = `fulcio-config.forgejo-subject.json` (сверка по байтам).

## Откат

**320b (SAN):**
```
kubectl -n sigstore create configmap fulcio-config \
  --from-file=config.json=<pre-state>/fulcio-config.json --dry-run=client -o yaml \
  | kubectl apply -f -
kubectl -n sigstore rollout restart deployment/fulcio
```
Проверка: `Type` вернулся в `github-workflow`, пины отсутствуют, `fulcio` Ready,
restarts=0; новые сертификаты не выдаются (выдача и так запрещена).

**320a (CT):**
```
helm upgrade --install scaffold sigstore/scaffold --version 0.6.125 -n sigstore \
  -f <pre-state>/values.yaml            # базовая спецификация без патчей
kubectl -n sigstore delete deploy/ctlog svc/ctlog job/sigstore-ctlog-createctconfig \
  --ignore-not-found
kubectl -n sigstore delete secret/ctlog-secret secret/ctlog-public-key \
  cm/ctlog-config --ignore-not-found
```
Проверка: `--ct-log-url=` снова пуст, ctlog-объектов нет, `deploy/fulcio` Ready,
restarts=0, ролей в `trust-anchors` снова ровно 3. Образ Fulcio не менялся —
возврат образа не требуется.

Офлайн-эквивалент отката проверен в `verify_ct_enable.sh` (шаг 7): обратное
применение патчей даёт побайтово исходный файл и структурно идентичный рендер.

## Предмет sign-off (точный перечень)

Допуск испрашивается ровно на следующее, и ни на что больше:

1. Запись `ConfigMap/sigstore/fulcio-config` с `Type: forgejo-subject` и тремя
   пинами (`Subject`, `Workflow`, `WorkflowRef`) — без смены issuer/audience.
2. Развёртывание CT log в `sigstore` (`ctlog` Deployment/Service/ConfigMap,
   Job'ы createctconfig/createtree) — **создаёт Secret с приватным ключом
   журнала, сгенерированным в кластере**; Hermes его не читает и не переносит.
3. Изменение `Deployment/fulcio`: непустой `--ct-log-url` и initContainer
   health-gate → rollout пода Fulcio (образ НЕ меняется).
4. Публикация CT-якоря: `v1.ctlog.pem` + роль `ctlog` в
   `trust-anchors`/`v1/manifest.json`.
5. (Вне этих патчей, требуется тем же допуском) изменение tools-гейта под
   ровно этот CT-ключ и пересчёт пинов `PINNED_TOOLS_SHA`/`POLICY_WORKFLOW_SHA`.

НЕ входит в предмет: публикация образа Portal, подпись Portal, деплой Portal,
изменение `SecurityPolicy`/`clientCIDRs`, изменение защиты `main`, чтение
любых Secret, генерация ключей вне кластера.