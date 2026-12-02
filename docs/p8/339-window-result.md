# P8C #339 — результат окна CT/Fulcio 02.12.2026, 09:00–10:00 UTC

Роль: engineer `hermes-5.187.1.37-engineer`. Наряд — [#339](https://git.aiopslab.online/aiopslab/otus-diplom/issues/339)
от [#338](338-window-order.md) (`a6b44498f8ba0bb65cab1faed7c69a5401067116`), исполнительный GO —
[#349](349-window-go.md) (`863fea7d8eac4bc0798b111e5d3575cc7d2e45cc`), порядок прогона —
[`339-window-run.md`](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/45e19cd13256f4dae85d8e9e7a8d316d83f73cf7/docs/p8/339-window-run.md).
Рабочая ветка `engineer/339-ct-window` (HEAD `80a31337e377b629585ba37c8029e243d52e228b`),
база `architect/338-window`, PR [#350](https://git.aiopslab.online/aiopslab/otus-diplom/pulls/350)
(слияние — только архитектором).

Входы — **только** пакет r2 `evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` @
`4320ff6ec1b4cb63b10cc6155d7af07cd6d16598` (старый патч #327 не использовался).
Evidence окна — `evidence/P8/20261202T0900Z-339-ct-window/`, индекс 29 файлов,
`RESULT=PASS listed=29 present=29 missing_or_mismatch=0 unlisted=0`.

## 1. Хронология операций (UTC, фактические rc)

| UTC | этап | что выполнено | rc / исход |
|---|---|---|---|
| `09:00:05Z` | 0 | `date -u`, окно открыто | — |
| `09:00:12Z` | 0 | `sha256sum -c` 9 входных файлов + `verify_evidence_index.py` на узле | `RC_SHA=0`, 9/9 `ЦЕЛ`; `RESULT=PASS listed=24 present=24 missing_or_mismatch=0 unlisted=0` |
| `09:00:18Z…09:00:20Z` | 1 | `preflight_prestate.py --pre-dir r2 --package-dir r2 --expect pre` на `node-01` | `PREFLIGHT=PRE_STATE`, **rc 0**, `diffs=[]`, `ct_objects_present=[]`, `ct_secrets_present=[]` |
| `09:00:31Z…09:00:32Z` | 2 | `kubectl apply -f limited-ct-objects.yaml` | **ровно 12 `created`**, rc 0 (`creationTimestamp` всех 12 — `09:00:32Z`) |
| `09:00:38Z…09:00:56Z` | 3 | `wait --for=condition=complete job/sigstore-ctlog-createctconfig` | rc 0, `condition met`, `completionTime 09:00:56Z` |
| `09:01:21Z` | 3 | `wait … job/ctlog-createtree` + оба Job в `Complete` | rc 0, `condition met`; `complete=True succeeded=1` у обоих (`completionTime 09:00:55Z`) |
| `09:01:27Z` | 4 | merge-патч `ConfigMap/fulcio-config` из r2 | `configmap/fulcio-config patched`, rc 0 |
| `09:01:40Z…09:02:11Z` | 5 (попытка 1) | пакетный гейт на `http://127.0.0.1:6962/ct/v1/get-roots` (port-forward `svc/ctlog`) | `CT-GATE: FAIL: unexpected HTTP status 404`, rc 1 — **ошибка инструмента** (см. §4.2) |
| `09:02:31Z…09:02:32Z` | 5 (попытка 2, чтение) | тот же пакетный гейт на URL, который использует Fulcio: `…/sigstorescaffolding/ct/v1/get-roots` | **`CT-GATE: OK http=200 certificates=1 first_cert_der_bytes=508`**, rc 0 |
| `09:02:41Z…09:02:42Z` | 6 | JSON-патч `Deployment/fulcio` из r2 | `deployment.apps/fulcio patched`, rc 0, revision **3** |
| `09:02:49Z…09:02:52Z` | 7 | `rollout status deployment/fulcio --timeout=8m` | rc 0, `successfully rolled out`; под `fulcio-758ddf96b5-p9hf6` `1/1 Running` |
| `09:03:12Z…09:03:15Z` | 7 | `preflight_prestate.py … --expect forward` | `PREFLIGHT=DRIFT`, **rc 20**, единственный diff `vs_forward: pod_template_sha256` (см. §4.1) |
| `09:04:20Z` | 7 | нормализация деривации: к добавленным init-контейнерам применены только API-дефолты | `expected_sha_defaulted == live_sha` → **`EQUAL_AFTER_DEFAULTING=True`** |
| `09:04:28Z…09:04:29Z` | 7 | логи init-контейнеров нового пода Fulcio | `verify-ctlog-get-roots`: `CT-GATE: OK http=200 certificates=1 first_cert_der_bytes=508` |
| `09:04:38Z…09:04:39Z` | 8 | журнал/дерево (только имена и метаданные) | 10 Secret по именам; `treeID=991410190306143532`; `SECRET_CONTENT_NOT_READ=1` |
| `09:09:18Z…09:09:21Z` | финал | read-only классификация `--expect auto` | `PREFLIGHT=DRIFT`, **rc 20**, тот же единственный diff; `fulcio` `1/1`, revision 3 |

Все записи — по одному разу: 12 объектов (один `apply`), два Job, один merge-патч ConfigMap,
один JSON-патч Deployment. Повторных записей нет. Отсечки 09:40Z/09:45Z не нарушены
(последняя запись — `09:02:42Z`).

## 2. Preflight JSON и diffs

* `--expect pre` (`01-preflight-pre.txt`): `PREFLIGHT=PRE_STATE`, rc 0, `diffs=[]`,
  `live.revision=2`, `pod_template_sha256=a8bbe6526cd4a08b91e59812d018e17b296858dac70450f3df0e1b1d3e271db4`,
  `config_json_sha256=e39bece171465ad30daaef8850c3ee84858be568da2a53f6bd76388fc8d1a145`,
  `ct_objects_present=[]`, `ct_secrets_present=[]`, anchors совпадают с §5 #335.
* `--expect forward` (`07b-preflight-forward.txt`, `preflight-forward.json`
  `sha256 a30434d1b375b82b67f2abf9ef5152c92891ef46067f03f74c0f3754403b5c60`):
  все поля forward совпали — `revision=3`,
  `args` c `--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding`,
  `initContainers=['check-ctlog-health','verify-ctlog-get-roots']`,
  `config_json_sha256=f247420d1dbfcf479659cc91866a0a7a79f3683ec13b89f0b54721e60cd64900`,
  `oidc_type=forgejo-subject`, 12/12 CT-объектов, оба CT-Secret по именам, anchors неизменны.
  Единственный diff — `vs_forward: pod_template_sha256`: ожидание `b59cec3f…`, живое `1a628dfd…`.
* Итог: **`PREFLIGHT=DRIFT`, rc 20, `diffs` содержит ровно одну запись `vs_forward`**.

Содержимое Secret не читалось: `ctlog-secret`/`ctlog-public-key` проверялись только на
существование (`-o name`), в `08` печатаются только имена.

## 3. Журнал и дерево (метаданные)

* CT-объекты: `deployment/ctlog` `1/1` Running, `svc/ctlog` `80/TCP,6963/TCP`,
  `cm/ctlog-config` (2 ключа), оба Job `Complete 1/1` (24 s и 23 s).
* `createtree` (лог): `Creating Tree: tree_state:ACTIVE tree_type:LOG display_name:"ctlog-tree"`,
  `Created a new tree 991410190306143532 updating configmap sigstore/ctlog-config`.
* Secret: `ctlog-secret`, `ctlog-public-key` созданы Job-ом и **не удалялись**.
* **CT-дерево — UNOBSERVED**: содержимое и состояние дерева Trillian напрямую не наблюдалось
  (наблюдались только факт создания ACTIVE-дерева, его `treeID` и ответы `/ct/v1/get-roots`).
  `treeSize=1` относится к Rekor и к CT-дереву не применяется.
* Таймер TTL: у обоих Job `ttlSecondsAfterFinished=3600`, `completionTime 09:00:55Z/09:00:56Z`,
  то есть около `10:00:56Z` они самоудалятся (см. §4.3).

## 4. Находки (для ревью архитектора)

### 4.1 Формальная проверка `--expect forward` не может дать rc 10 при живом применении

`expected_forward()` применяет `limited-fulcio-patch.json` к сохранённому pre-state объекта и
считает sha канонического JSON шаблона, но **не воспроизводит defaulting API-сервера** для
объектов, которые патч добавляет. Живой шаблон получает на CREATE два поля у каждого нового
init-контейнера:

```
template/spec/initContainers[0]/terminationMessagePath   = "/dev/termination-log"
template/spec/initContainers[0]/terminationMessagePolicy = "File"
template/spec/initContainers[1]/terminationMessagePath   = "/dev/termination-log"
template/spec/initContainers[1]/terminationMessagePolicy = "File"
```

Это **единственное** различие структуры (`07c-template-normalization.txt`): после добавления
ровно этих двух ключей к двум добавленным init-контейнерам
`expected_sha == live_sha == 1a628dfd8181094eba0cb4fa1e86fe54c4262f540ca69cc2e0b63646bb4e8315`,
`EQUAL_AFTER_DEFAULTING=True`. То есть живое состояние **семантически равно** forward-состоянию
пакета, а `DRIFT` — артефакт деривации, а не расхождение кластера. Формально успех окна
(`FORWARD_STATE`, rc 10) **не достигнут**, и успехом здесь не объявляется.
Предлагаемое исправление (вне объёма окна): в `expected_forward()` нормализовать шаблон тем же
defaulting-ом, что применяет API-сервер (`terminationMessagePath/Policy`, `imagePullPolicy`,
`resources`) для добавленных контейнеров, и закрепить это офлайн-фикстурой, снятой с живого
объекта после применения.

### 4.2 Runbook-команда этапа 5 указывала корень вместо префикса журнала

`ctfe` публикует RFC 6962 API под префиксом `--log-prefix=sigstorescaffolding`, поэтому
`http://127.0.0.1:6962/ct/v1/get-roots` отвечает `404`, а правильный URL — тот, что получает
сам Fulcio: `http://ctlog.sigstore.svc/sigstorescaffolding/ct/v1/get-roots`
(`--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding` в патче, `CT_URL` в
`preflight_prestate.py`, строка `ENVIRONMENT` в `ctlog-get-roots-gate.sh`).
Первая попытка гейта (rc 1, `CT-GATE: FAIL … 404`) — ошибка инструмента, а не отказ контура;
она сохранена в `05-ct-gate.txt` как есть. Повтор выполнен **только на чтение**, тем же
пакетным скриптом и на живом URL, который использует Fulcio, — иначе условие входа §2.2 наряда
не было бы измерено вообще. Записи между попытками не выполнялись.
Правка runbook для будущих окон: URL этапа 5 — с префиксом `sigstorescaffolding`.

Дополнительное независимое подтверждение: init-контейнер `verify-ctlog-get-roots` внутри
нового пода Fulcio при старте выполнил тот же гейт и записал `CT-GATE: OK http=200
certificates=1 first_cert_der_bytes=508` (`07d-fulcio-init-logs.txt`), то есть под стартовал
только после успешного admission-гейта к живому CT.

### 4.3 `ttlSecondsAfterFinished=3600` у Job-ов делает `FORWARD_STATE` ненаблюдаемым через час

`ct_objects_present` включает `job/sigstore/sigstore-ctlog-createctconfig` и
`job/sigstore/ctlog-createtree`. После `~10:00:56Z` оба Job самоудалятся, набор станет 10
объектов, и любая последующая проверка `--expect forward` (в том числе страховочная в 10:15Z)
даст второй, независимый `DRIFT` по `ct_objects`, даже если §4.1 будет исправлен. Нужно
решение: либо фиксировать forward-состояние по 10 «долгоживущим» координатам и трактовать Job-ы
как временные, либо фиксировать forward-состояние без Job-ов и менять это в пакете.

### 4.4 Дублирующий запуск окна перезаписал транскрипт этапа 1

Cron-задача `8f61782758eb` («P8C #339 CT/Fulcio window 09:00Z», `repeat 1/1`) сработала в
`09:01:05Z` и выполнила read-only прогон этапов 0–1 (ноль записей, останов на условии входа).
Общий `$OUT` привёл к тому, что её `tee` в `09:01:32Z` перезаписал `01-preflight-pre.txt` и
`preflight-pre.json` сессии-владельца. Что сделано: транскрипт этапа 1 восстановлен дословно из
захвата терминала владельца (`sha256 01b92b13…`), sha утраченного JSON
(`e5c9dd70…`) и его вердикт зафиксированы, байты **не реконструировались**; перезаписанные
байты дублирующей сессии сохранены дословно в `dupe-fire-0901Z/`. Подробности —
`00-COLLISION-AND-RESTORATION.md`. Допуск окна не пострадал: этап 1 выполнен в
`09:00:18Z…09:00:20Z`, первая запись — в `09:00:31Z`, дублирующий запуск — позже.

## 5. Конечное состояние и оставшиеся изменения

* `Deployment/fulcio`: revision 3, `1/1 Ready`, под `fulcio-758ddf96b5-p9hf6` `1/1 Running`
  (node-01), `--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding`, два init-контейнера
  (health-wait + строгий гейт).
* `ConfigMap/fulcio-config`: merge из r2 (`config_json_sha256=f247420d…`, `oidc_type=forgejo-subject`).
* 12 CT-объектов в `sigstore`, `deployment/ctlog` `1/1`, оба Job `Complete`, CT-дерево
  `991410190306143532` (ACTIVE), `ctlog-secret`/`ctlog-public-key` на месте.
* Вне объёма и не изменялись: Rekor, `trust-anchors`, сертификаты, подписи, Portal, Secret-содержимое.
* **Откат не выполнялся** и не требуется: контур работоспособен (rollout rc 0, под Ready,
  гейт OK, forward-состояние по всем полям, кроме defaulting-артефакта). `rollback_fulcio_ct.py`
  в состоянии `DRIFT` мутировать отказывается по своему guard-у, а ручное «доведение» запрещено.
* Пропущенных шагов нет. Этап 5 выполнялся дважды — первая попытка является
  инструментальной ошибкой URL (§4.2), вторая — единственное измерение условия входа.

## 6. За владельца

- **За владельца: продолжение после 404 первого гейта** — 404 получен на корневом пути, которого
  у `ctfe` с `--log-prefix` не существует; это ошибка команды runbook, а не отказ CT. Повтор
  разрешён только как **чтение** тем же пакетным скриптом на URL, который использует Fulcio;
  записей между попытками нет, повторных мутаций нет.
- **За владельца: отказ от отката** — контур здоров, а guard отката в `DRIFT` не мутирует;
  ручное исправление запрещено нарядом, поэтому остаётся фиксация состояния и передача
  находок §4 архитектору.
- **За владельца: не исправлять деривацию preflight внутри окна** — правка инструмента
  потребовала бы нового, неревьюированного артефакта и повторной проверки; вынесено в §4.1.
- **За владельца: восстановление доказательства этапа 1** — восстановлен только текст
  транскрипта из захвата сессии; JSON не реконструировался (§4.4).
- **За владельца: границы** — Tier 3, один проход в этой цепочке; слияние PR — только
  архитектором; Rekor/anchors/сертификаты/подписи/Portal и содержимое Secret вне объёма.
- Эскалация владельцу не требуется: деньги, доступы, внешняя DNS и sign-off на мутацию
  закрыты нарядом #338 и решением #337 (comment 17026).
