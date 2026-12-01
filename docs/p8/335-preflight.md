# P8 #335 — свежий GET-only preflight CT/Fulcio и запрос допуска на окно 02.12, 09:00–10:00 UTC

Роль: engineer. Наряд [#335](https://git.aiopslab.online/aiopslab/otus-diplom/issues/335), решение
архитектора `94b598e` (`docs/p8/334-window.md`). База — ветка `architect/334-window`; рабочая ветка
`engineer/335-preflight`. Пакет допуска — r2, `evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault`
на `4320ff6` (между `4320ff6` и `94b598e` этот каталог не менялся: `git diff` пуст, менялся только
`docs/p8/334-window.md`).

**Состояние.** Свежее read-only измерение выполнено: `PREFLIGHT=PRE_STATE`, rc 0. Мутаций не было и
нет. Окно 02.12 09:00–10:00 UTC — **заявка**, не бронь и не разрешение: sign-off владельца запрошен
и на момент публикации не получен. Этот наряд не исполняет мутации даже при поступлении sign-off.

Свежий прогон и все байты:
[`evidence/P8/20261201T205259Z-335-preflight-ct-fulcio/INDEX.md`](../../evidence/P8/20261201T205259Z-335-preflight-ct-fulcio/INDEX.md).

## 1. Рамки, контекст и что именно исполнялось

Разрешено нарядом: только GET, только двумя инструментами — `live_targeted_gets.sh` и
`preflight_prestate.py --pre-dir <r2> --package-dir <r2> --expect pre`. Для Secret — только имена.
Запрещено и не выполнялось: `apply`, `patch`, `delete`, `rollout`, `exec`, выпуск сертификата,
подпись, публикация anchors, dispatch/deploy Portal, чтение payload Secret.

| параметр | значение (источник — шапка `01-run-transcript.txt`) |
|---|---|
| узел | `node-01` (Kernel 6.1.158-1-generic) |
| начало / конец (UTC) | `2026-12-01T20:52:59Z` … `2026-12-01T20:53:06Z` |
| kubeconfig | `/etc/kubernetes/admin.conf`, mode `600 root:root` |
| контекст / кластер / пользователь | `kubernetes-admin@pak-portal` / `pak-portal` / `kubernetes-admin` |
| сервер | `https://172.30.140.100:6443` |
| kubectl / Python / PyYAML | v1.36.2 / 3.11.2 / 6.0 |
| rc `live_targeted_gets.sh` | `0` (L142) |
| rc `preflight_prestate.py --expect pre` | `0`, `PREFLIGHT=PRE_STATE` (L160, L161) |

Исполнялись **байт в байт** инструменты r2, прошедшие ревью: `live_targeted_gets.sh`
`166e0fe61e014678…`, `preflight_prestate.py` `b3f113a0b08a0df7…` — те же sha, что в
`…-332-r2-ct-gate-scan-fault/INDEX.md`, и они же пересчитаны на узле перед прогоном (строки 17–24
транскрипта). Входные артефакты на узле: `limited-ct-objects.yaml` `92066b4b…`,
`limited-fulcio-patch.json` `7a49dc13…`, `limited-fulcio-config-merge.json` `e386bc64…`,
`fulcio-deployment.json` `2deefc93…`, `fulcio-config-cm.json` `ba6a4b84…`,
`trust-anchors-cm.json` `8c18a0ea…` — совпадают с индексом r2.

## 2. Фактические наблюдения

Только строки, которых нет ни в одном источнике (категория OBSERVED в
`02-static-vs-observed.txt`; ссылки — номера строк `01-run-transcript.txt`). Заготовленные строки
скрипта в этот раздел не входят.

| адрес из наряда | что реально вернул кластер | строки |
|---|---|---|
| CT-сервис и `get-roots` | три GET дали `Error from server (NotFound): services "ctlog" not found` — Service `ctlog` в `sigstore` отсутствует, адреса для `get-roots` нет | L32, L34, L36 |
| Fulcio `/healthz` | `{"status":"SERVING"}` через apiserver-proxy | L44 |
| `Deployment/fulcio` | revision `2`; образ `…/fulcio:v1.10.2@sha256:f268bfac…`; `imagePullSecrets: ['fulcio-registry-pull']`; `initContainers: []`; в args `--ct-log-url=` пуст; conditions `Available=True, Progressing=True`; ready `1/1` | L46–L52 |
| под Fulcio | `fulcio-557c596478-6bznp` `1/1 Running`, возраст `17h` | L54 |
| `ConfigMap/trust-anchors` | пять ключей; размеры и sha256 по каждому совпадают с PRE_ANCHORS (`current.json` `7f81cd9e…`, `v1.fulcio-root.pem` `f38e7fe6…`, `v1.fulcio-intermediate.pem` `97ee4ce7…`, `v1.manifest.json` `57ecb4c8…`, `v1.rekor.pem` `e5b443f0…`) | L58–L62 |
| разбор публичных ключей | root: `CN=otus-diplom private Sigstore Fulcio Root CA`, self-signed, `notAfter=Nov 26 2036`, `sha256 FP=DD:C5:DB:37:…`; intermediate: `CN=… Intermediate CA`, issuer = root, `notAfter=Nov 28 2031`; rekor: `sha256(SPKI DER)=04b682aa…` | L64–L78 |
| манифест anchors | `version: v1`, `publishedAt: 2026-11-29T00:00:00Z`, роли `['fulcio-intermediate','fulcio-root','rekor']`, `ctlog anchor published: False` | L80–L85 |
| Portal | только CNPG: `Cluster portal/portal-db` `3/3`, `Cluster in healthy state`, svc `portal-db-r/-ro/-rw`; приложения Portal нет | L88–L105 |
| Secret (только имена) | 8 имён: `fulcio-registry-pull`, `fulcio-root-key`, `fulcio-server-secret`, `fulcio-tls`, `rekor-signer`, `rekor-tls`, `trillian-mysql`, `trust-tls`; `ctlog-secret` и `ctlog-public-key` — `ABSENT` | L113–L124 |
| Trillian | `trillian-logserver`, `trillian-logsigner`, `trillian-mysql` — все `1/1`, возраст `46h`; svc `trillian-logserver` порты `8091` и `8090` | L129–L133 |
| Rekor log info | `{"rootHash":"f26b6114…","treeID":"2285622714593126149","treeSize":1,…}` | L135 |
| preflight | `state=PRE_STATE`, `diffs=[]`; live `pod_template_sha256=a8bbe652…`, `config_json_sha256=e39bece1…`, `ct_objects_present=[]`, `ct_secrets_present=[]` — совпадает с сохранённым pre-state и с PRE_ANCHORS | L147–L160 |

JSON прогона — `preflight-live.json` (`e5c9dd70…`): `state=PRE_STATE`, `diffs=[]`, полный срез
live-состояния. Его sha, напечатанный внутри транскрипта (`SHA256_PREFLIGHT_JSON=e5c9dd70…`, L202),
совпадает с sha закоммиченного файла.

Итог: живой контур **тождественен** сохранённому pre-state `fulcio-deployment.json` /
`fulcio-config-cm.json` / `trust-anchors-cm.json`, из которых пакет откатывается; 12 CT-объектов
отсутствуют, ключа журнала нет. Сохранённый pre-state снят живым чтением в #327
(`2026-12-01T10:21Z`), то есть между `10:21Z` и `20:53Z` дрейфа нет (10 ч 32 мин).

## 3. Чего это наблюдение не устанавливает

1. **Состояние CT-дерева в Trillian — UNOBSERVED.** `NotFound` на прокси `svc/ctlog` доказывает
   отсутствие Service, а не отсутствие дерева; admin-поверхности `ListTrees` (gRPC) в контуре нет.
   `treeSize=1` в L135 — это лог **Rekor**, не CT; смешивать их нельзя. Вопрос остаётся открытым и
   не должен закрываться этим preflight.
2. Строка `(no match)` (L38) — STATIC fallback-ветка скрипта, а её конвейер подавляет stderr,
   поэтому сама по себе она не отличает «объектов нет» от «команда не смогла». Отсутствие
   CT-объектов установлено независимо: `NotFound` на Service и 12 явных existence-проверок
   `preflight` (`ct_objects_present: []`).
3. Пустой вывод `get gateway,httproute -n portal` (L105) — тоже при подавленном stderr; это не
   измерение, и на нём ничего не построено.
4. Содержимое Secret не читалось вообще; о ключе журнала известно только то, что его **имени** в
   `sigstore` нет.
5. `preflight_prestate.py` не проверяет Trillian и не может подтвердить отсутствие дерева — его
   область ровно та, что перечислена в §2 порядка #327.

## 4. Отклонения и замечания

| № | замечание | как учтено |
|---|---|---|
| D1 | `live_targeted_gets.sh` печатает заготовленные строки разделов и `## INTERPRETATION:`; по наряду они не являются наблюдениями | 26 STATIC-строк отделены механически (`02`, `classification.json`), в §2 не использованы |
| D2 | `(no match)` и пустой `gateway,httproute` — fallback с подавленным stderr | вынесено в §3 как неизмеряемое, выводы построены на других строках |
| D3 | Отсутствие 12 CT-объектов не видно из одного `get all` | подтверждено `preflight` (12 existence-проверок) + `NotFound` Service |
| D4 | Состояние дерева Trillian не наблюдаемо | прямо обозначено как UNOBSERVED, не додумано |
| D5 | Свежесть: измерение `20:52:59Z–20:53:06Z` 01.12, окно 02.12 `09:00–10:00Z` — на 12 ч позже | по наряду перед первой записью `--expect pre` повторяется; расхождение = NO-GO |
| D6 | Fulcio не перезапускался (`revision 2`, под 17 h), Trillian 46 h | согласуется с pre-state; признаков посторонних изменений нет |
| D7 | preflight сравнивает только поля из §2, а не весь объект `Deployment` | ограничение инструмента r2, не расширялось: правок кода в наряде не разрешено |

## 5. Запрос sign-off (владельцу)

После публикации свежего `PREFLIGHT=PRE_STATE` (rc 0) прошу **явно подтвердить** — в этом наряде
или в отдельном, — что допускаются именно:

1. **SHA пакета r2** (`evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` @ `4320ff6`):
   `limited-ct-objects.yaml` `92066b4b…`, `limited-fulcio-patch.json` `7a49dc13…`,
   `limited-fulcio-config-merge.json` `e386bc64…`; pre-state, из которого откатываются:
   `fulcio-deployment.json` `2deefc93…`, `fulcio-config-cm.json` `ba6a4b84…`,
   `trust-anchors-cm.json` `8c18a0ea…`.
2. **Окно:** 2 декабря 2026 г., `09:00–10:00 UTC`, только namespace `sigstore`.
3. **Применение:** строго по §2 [порядка #327](327-ct-gate-rollback-package.md) — 12 объектов
   `limited-ct-objects.yaml` (Jobs создают ключ журнала и дерево), затем `ConfigMap/fulcio-config`,
   затем admission-гейт, затем `Deployment/fulcio`; патч Deployment запрещён при отказе Jobs или
   CT-гейта.
4. **Ограниченный откат:** только по guard пакета (`rollback_fulcio_ct.py`), ключ журнала и дерево
   сохраняются; частичное состояние фиксируется, ручное расширение отката не допускается.
5. **Не разрешается:** публикация anchors, выпуск сертификата, подпись, dispatch/deploy Portal.
6. **NO-GO:** ошибка чтения, дрейф (`PREFLIGHT != PRE_STATE`), смена SHA, отсутствие sign-off,
   истечение окна.

Подтверждение должно быть явным: этот документ и зелёный preflight — не разрешение. Настоящий
наряд мутаций не исполняет.

## 6. За владельца

- **За владельца: контекст прогона** — `node-01` с `/etc/kubernetes/admin.conf` (единственный
  доверенный контекст, предписанный решением); kubeconfig не копировался на другие хосты.
- **За владельца: методика разделения** — «наблюдение против заготовленного текста» сделано
  инструментом (`classify_transcript.py`), а не на глаз; в отчёт допущены только OBSERVED-строки.
- **За владельца: самопроверяемый индекс** — каталог evidence закрыт `verify_evidence_index.py`
  (`RESULT=PASS listed=10 present=10 … unlisted=0`).
- **За владельца: форма допуска** — окно 02.12 `09:00–10:00 UTC` принимается как заявка; без
  явного sign-off окно не используется, повторный `--expect pre` перед первой записью обязателен.
- **За владельца: границы** — Trillian-дерево оставлено как UNOBSERVED (не выдаётся за
  проверенное), инструменты r2 не правились, объём наряда не расширялся.
- Эскалация владельцу — только за sign-off (§5); остальное решено и зафиксировано здесь.

## 7. Воспроизведение

```
# на узле с kubeconfig, из каталога с пакетом r2:
KUBECONFIG=/etc/kubernetes/admin.conf bash scripts/run_preflight_335.sh <out-dir>
# затем офлайн, в каталоге evidence:
python3 scripts/classify_transcript.py --transcript 01-run-transcript.txt \
    --bash-source scripts/live_targeted_gets.sh --bash-source scripts/run_preflight_335.sh \
    --python-source scripts/preflight_prestate.py --json-out classification.json
python3 scripts/verify_evidence_index.py INDEX.md --allow-unlisted 'INDEX.md'
```
