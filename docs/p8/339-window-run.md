# P8C #339 — рабочий прогон окна CT/Fulcio 02.12.2026, 09:00–10:00 UTC

Роль: engineer. Наряд [#339](https://git.aiopslab.online/aiopslab/otus-diplom/issues/339) от
[#338](338-window-order.md) (`a6b44498f8ba0bb65cab1faed7c69a5401067116`). База — ветка
`architect/338-window`; рабочая ветка `engineer/339-ct-window`.

Этот документ — **порядок исполнения**, а не отчёт. Отчёт пишется в `docs/p8/339-window-result.md`
после фактического прогона и содержит UTC, rc, JSON и diffs.

## 0. Что зафиксировано до окна (подготовка, записей в кластер нет)

| параметр | значение |
|---|---|
| пакет допуска | r2 — `evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` @ `4320ff6ec1b4cb63b10cc6155d7af07cd6d16598` |
| индекс r2 | `RESULT=PASS listed=24 present=24 missing_or_mismatch=0 unlisted=0` (пересчитан заново и локально, и на узле) |
| staged-каталог на `node-01` | `/root/p8c339/evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` (`<EV>` ниже) |
| пакет = pre-state | `--pre-dir` и `--package-dir` — один и тот же каталог r2 (как в #335) |
| kubeconfig | `/etc/kubernetes/admin.conf`, контекст `kubernetes-admin@pak-portal` |
| допуск на запись | окно подтверждено решением владельца (#337, comment 17026) и нарядом #338; без свежего `PRE_STATE` внутри окна — NO-GO |
| базовое измерение 01.12 21:25Z | `PREFLIGHT=PRE_STATE`, rc 0 (`/root/p8c339/prep-baseline.json`), `rollback --dry-run`: `GUARD OK: 12 tuples`, `ROLLBACK=BLOCKED ... got PRE_STATE` |

### 0.1 Подготовка окружения узлов (файловая, без объектов в кластере)

На `node-01`/`node-02`/`node-03` предзагружены два отсутствовавших закреплённых образа пакета
(`ctr -n k8s.io images pull`, `imagePullPolicy: IfNotPresent`), иначе этапы 2–3 упирались бы в
`ImagePullBackOff` и окно было бы потеряно:

```
ghcr.io/sigstore/scaffolding/ct_server:v0.7.40@sha256:b3f5962d293621c9026b9e81e09a4e32c08cfb79ccce4e933c6d3cc11b415d1d
ghcr.io/sigstore/scaffolding/createctconfig:v0.7.33@sha256:e591f98e3899aa86772a2b033d4a0353ba99db2d17d684970731fb6f829456b6
```

Уже присутствовали на всех узлах: `createtree@sha256:4c845ced…`, `curlimages/curl@sha256:935d9100…`.
Проверено: на каждом узле по обоим sha — 2 совпадения индекса (`ctr -n k8s.io images ls`).

Валидация без сохранения (`kubectl apply --dry-run=server`) дала ровно 12 объектов
`created (server dry run)`, rc 0: объекта с такими именами в `sigstore` нет, схема и admission
пропускают пакет. Persistence не создавался — это не запись в кластер.

Ключевые sha256 staged-пакета (сверены с `INDEX.md` r2 на узле):

```
b3f113a0b08a0df781c663adcfe797da2d3d6c7aa9991895a92023abf249be13  scripts/preflight_prestate.py
b1de494ef7ef689d9fc2890b72ada1f51219bc13674ce8e194f808d07cf34e8f  scripts/rollback_fulcio_ct.py
4bf0cb07396e4ad571e904abcd7f4b02f6d41f77d49e184275fd24e048c7d89d  scripts/ctlog-get-roots-gate.sh
92066b4bc66645584ccda02441748cbb13d237f6acb1f25a4752eb8de53d870c  limited-ct-objects.yaml
7a49dc1307ef176d6aec9b6f91c803aac9db9e4b726994f17cf4973fc545c702  limited-fulcio-patch.json
e386bc64c002134b050c576d5221f5d56e650c0e7621396ff3fa600f7becf908  limited-fulcio-config-merge.json
2deefc9361c557048972bbe8ce684a5e85e1746aaad217f47afb05f7fc5eb9b7  fulcio-deployment.json
ba6a4b84206c719081338c1993015ff1962208dbf1ff30ad36e458bc6233ce3c  fulcio-config-cm.json
8c18a0eab270317dd5fec61dc8dd1ba8c76b9a213e34021a0f19b411cd59c9ed  trust-anchors-cm.json
```

## 1. Бюджет времени и правила остановки

* Окно: `2026-12-02T09:00:00Z` … `2026-12-02T10:00:00Z`. Запись до 09:00 и после 10:00 запрещена.
* Новый мутирующий этап не начинается позже `09:40Z`: должно оставаться время на проверку и
  разрешённый откат. Этап 6 (`patch deployment`) не начинается позже `09:45Z`.
* Каждый этап начинается только при выполнении условия входа предыдущего. Любое расхождение —
  `STOP` без записи (если записей ещё не было) либо фиксация последней подтверждённой операции и
  остановка (если запись была). Повторов нет: каждая операция выполняется **один раз**.
* Отказ Jobs или CT-гейта — `Deployment/fulcio` не патчится; откат не нужен (Fulcio не тронут).
  Оставшиеся изменения (12 CT-объектов, `ConfigMap/fulcio-config`) перечисляются в отчёте.
* Ручных операций с CT-деревом, Rekor, anchors, сертификатами, подписями, Portal нет. `delete -f`
  не используется нигде. Secret не читается (только имена, если нужно для отчёта).

Все команды выполняются на `node-01` (`ssh root@192.168.194.38`), транскрипт каждого этапа —
в `/root/p8c339/out/<NN>-<stage>.txt` через `{ … } 2>&1 | tee …` с фиксацией `rc`.

Ожидающие команды (этапы 3 и 7) запускаются с предельным временем инструмента около 540 с, а
`kubectl --timeout=8m` подобран так, чтобы команда завершалась раньше этого предела: таймаут
инструмента не должен обрывать ожидание, иначе исход Jobs/rollout останется неизмеренным.

## 2. Этапы

Общие переменные на узле:

```bash
export KUBECONFIG=/etc/kubernetes/admin.conf
EV=/root/p8c339/evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault
OUT=/root/p8c339/out; mkdir -p "$OUT"
```

### Этап 0 — тождество входов и времени (read-only)

```bash
date -u +%Y-%m-%dT%H:%M:%SZ
( cd "$EV" && sha256sum -c <<'EOF'
b3f113a0b08a0df781c663adcfe797da2d3d6c7aa9991895a92023abf249be13  scripts/preflight_prestate.py
b1de494ef7ef689d9fc2890b72ada1f51219bc13674ce8e194f808d07cf34e8f  scripts/rollback_fulcio_ct.py
4bf0cb07396e4ad571e904abcd7f4b02f6d41f77d49e184275fd24e048c7d89d  scripts/ctlog-get-roots-gate.sh
92066b4bc66645584ccda02441748cbb13d237f6acb1f25a4752eb8de53d870c  limited-ct-objects.yaml
7a49dc1307ef176d6aec9b6f91c803aac9db9e4b726994f17cf4973fc545c702  limited-fulcio-patch.json
e386bc64c002134b050c576d5221f5d56e650c0e7621396ff3fa600f7becf908  limited-fulcio-config-merge.json
2deefc9361c557048972bbe8ce684a5e85e1746aaad217f47afb05f7fc5eb9b7  fulcio-deployment.json
ba6a4b84206c719081338c1993015ff1962208dbf1ff30ad36e458bc6233ce3c  fulcio-config-cm.json
8c18a0eab270317dd5fec61dc8dd1ba8c76b9a213e34021a0f19b411cd59c9ed  trust-anchors-cm.json
EOF
) ; echo "RC_SHA=$?"
( cd "$EV" && python3 scripts/verify_evidence_index.py INDEX.md --allow-unlisted INDEX.md | tail -2 )
```

Условие входа в этап 1: все `OK`, `RESULT=PASS listed=24 … unlisted=0`, текущее UTC ≥ `09:00:00Z`
и ≤ `09:40Z`.

### Этап 1 — обязательный свежий preflight (read-only, последний шаг перед первой записью)

```bash
{ date -u +%Y-%m-%dT%H:%M:%SZ
  ( cd "$EV" && python3 scripts/preflight_prestate.py --pre-dir "$EV" --package-dir "$EV" \
      --expect pre --json-out "$OUT/preflight-pre.json" )
  echo "RC_PREFLIGHT=$?" ; } 2>&1 | tee "$OUT/01-preflight-pre.txt"
sha256sum "$OUT/preflight-pre.json"
```

Условие входа в этап 2: `PREFLIGHT=PRE_STATE`, `rc 0`, в JSON `"diffs": []`,
`"ct_objects_present": []`, `"ct_secrets_present": []`. Иначе — `STOP`, записей нет.

### Этап 2 — применить ровно 12 объектов

```bash
{ kubectl apply -f "$EV/limited-ct-objects.yaml"; echo "RC_APPLY=$?" ; } 2>&1 | tee "$OUT/02-apply-ct-objects.txt"
```

Условие входа в этап 3: `rc 0` и в выводе ровно 12 строк `created` (допустимо `unchanged` только
для ранее отсутствовавших объектов — трактовать как расхождение и остановиться).

### Этап 3 — дождаться Complete обоих Jobs

```bash
{ kubectl -n sigstore wait --for=condition=complete job/sigstore-ctlog-createctconfig --timeout=8m; echo "RC_JOB1=$?"
  kubectl -n sigstore wait --for=condition=complete job/ctlog-createtree --timeout=8m; echo "RC_JOB2=$?" ; } 2>&1 | tee "$OUT/03-jobs-complete.txt"
```

Условие входа в этап 4: оба `rc 0` **и** `kubectl -n sigstore get job … -o jsonpath='{.status.conditions[?(@.type=="Complete")].status}'`
== `True` для обоих. Иначе — `STOP`, этапы 4–7 не выполняются, Deployment не патчится.

### Этап 4 — merge-патч `ConfigMap/fulcio-config`

```bash
{ kubectl -n sigstore patch configmap fulcio-config --type merge \
    -p "$(cat "$EV/limited-fulcio-config-merge.json")"; echo "RC_CFG=$?" ; } 2>&1 | tee "$OUT/04-patch-fulcio-config.txt"
```

### Этап 5 — admission gate на живом `/ct/v1/get-roots`

```bash
{ ( kubectl -n sigstore port-forward svc/ctlog 6962:80 >"$OUT/05-port-forward.log" 2>&1 & echo $! > "$OUT/05-pf.pid" )
  for i in $(seq 1 30); do curl -fsS -o /dev/null "http://127.0.0.1:6962/sigstorescaffolding/ct/v1/get-roots" && break; sleep 1; done
  CT_ROOTS_URL=http://127.0.0.1:6962/sigstorescaffolding/ct/v1/get-roots sh "$EV/scripts/ctlog-get-roots-gate.sh"; echo "RC_GATE=$?"
  kill "$(cat "$OUT/05-pf.pid")" 2>/dev/null; wait 2>/dev/null ; } 2>&1 | tee "$OUT/05-ct-gate.txt"
```

Условие входа в этап 6: `CT-GATE: OK` и `rc 0`. Иначе — `STOP`: `Deployment/fulcio` не патчится,
Fulcio остаётся в PRE-состоянии, откат не требуется.

> **Правка по факту окна 02.12.2026 (см. §9 и `339-window-result.md` §4.2).** В прогоне этого окна
> этап 5 был выполнен с корневым URL `…:6962/ct/v1/get-roots`: `ctfe` с `--log-prefix` отвечает на
> него `404`, гейт вернул `CT-GATE: FAIL`, rc 1. Правильный URL — тот, который получает сам Fulcio,
> с префиксом журнала: `http://127.0.0.1:6962/sigstorescaffolding/ct/v1/get-roots`; он и указан выше.
> Повтор гейта допустим только как **чтение** (тем же пакетным скриптом), записей между попытками нет.

### Этап 6 — JSON-патч `Deployment/fulcio`

```bash
{ kubectl -n sigstore patch deployment fulcio --type json -p "$(cat "$EV/limited-fulcio-patch.json")"; echo "RC_PATCH=$?" ; } 2>&1 | tee "$OUT/06-patch-fulcio-deployment.txt"
```

Условие входа в этап 7: `rc 0` (ожидаемая revision — 3).

### Этап 7 — rollout, Ready, post-check

```bash
{ kubectl -n sigstore rollout status deployment/fulcio --timeout=8m; echo "RC_ROLLOUT=$?"
  kubectl -n sigstore get pods -l app.kubernetes.io/name=fulcio -o wide
  kubectl -n sigstore get deployment fulcio -o jsonpath='{.metadata.annotations.deployment\.kubernetes\.io/revision}{"\n"}'
  ( cd "$EV" && python3 scripts/preflight_prestate.py --pre-dir "$EV" --package-dir "$EV" \
      --expect forward --json-out "$OUT/preflight-forward.json" ); echo "RC_PREFLIGHT_FWD=$?" ; } 2>&1 | tee "$OUT/07-rollout-and-forward.txt"
sha256sum "$OUT/preflight-forward.json"
```

Условие успеха: `rollout status` rc 0, под `1/1 Running`, `PREFLIGHT=FORWARD_STATE`, `rc 10`,
`"diffs": []`. Иное — зафиксировать состояние, `Deployment` вручную не править.

### Этап 8 — журнал и дерево (только имена/метаданные)

```bash
{ kubectl -n sigstore get secret --no-headers | awk '{print $1}' | sort
  kubectl -n sigstore get pods,deploy,svc,configmap -l app.kubernetes.io/name=ctlog
  kubectl -n sigstore get job sigstore-ctlog-createctconfig ctlog-createtree -o wide
  kubectl -n sigstore logs job/ctlog-createtree --tail=40
  kubectl -n sigstore get configmap ctlog-config -o jsonpath='{.data.treeID}{"\n"}'
  echo "SECRET_CONTENT_NOT_READ=1" ; } 2>&1 | tee "$OUT/08-journal-and-tree.txt"
```

Содержимое `Secret` не читать (в `08` печатаются только имена). `treeID` из `ConfigMap/ctlog-config` —
метаданные, не содержимое Secret. Состояние CT-дерева Trillian по-прежнему **UNOBSERVED** — в отчёте
это фиксируется прямой строкой; `treeSize=1` относится к Rekor и к CT-дереву не применяется.

## 3. Ограниченный откат (только внутри окна и только из подтверждённого `FORWARD_STATE`)

Применяется, если после этапа 7 контур неработоспособен и до `10:00Z` остаётся время:

```bash
{ ( cd "$EV" && python3 scripts/rollback_fulcio_ct.py --package-dir "$EV" --pre-dir "$EV" \
      --apply --evidence "$OUT/09-rollback.txt" ); echo "RC_ROLLBACK=$?"
  ( cd "$EV" && python3 scripts/preflight_prestate.py --pre-dir "$EV" --package-dir "$EV" \
      --expect rolled_back --json-out "$OUT/preflight-rolled-back.json" ); echo "RC_PREFLIGHT_RB=$?" ; } 2>&1 | tee -a "$OUT/09-rollback.txt"
```

`rollback_fulcio_ct.py` сам требует живого `FORWARD_STATE`; из `PRE_STATE`/`DRIFT` он отказывается
мутировать. Ключ журнала (`ctlog-secret`, `ctlog-public-key`) и дерево Trillian **не удаляются**.
Если guard отказал, состояние частичное или время вышло — вручную ничего не исправлять: перечислить
в отчёте оставшиеся объекты (`kubectl -n sigstore get sa,cm,role,rolebinding,svc,deploy,job`).

## 4. Отчёт и закрытие

1. `evidence/P8/<UTC>-339-ct-window/` — транскрипты `01…09`, `preflight-pre.json`,
   `preflight-forward.json` (или `preflight-rolled-back.json`), `INDEX.md` с sha256 каждого файла.
   Каталог закрывается `python3 scripts/verify_evidence_index.py INDEX.md --allow-unlisted INDEX.md`
   → `RESULT=PASS`, `unlisted=0`.
2. `docs/p8/339-window-result.md` — UTC до/после каждой операции, SHA, rc, JSON/diffs preflight,
   исход Jobs, gate, rollout, конечное состояние; пропущенные шаги и причина; при откате —
   результат guard и оставшиеся объекты. Без содержимого Secret. Строка
   `CT-дерево — UNOBSERVED`.
3. Коммит и push ветки `engineer/339-ct-window`, PR в `architect/338-window`, комментарий в #339
   со ссылкой на PR/branch/SHA и закрытие #339; новая задача архитектору
   (`hermes-5.187.1.37-a-arch`), заголовок `review #339: <итог>`, тело — ссылка на PR/SHA, что
   сделано, критерии проверки. Слияние — только архитектором (Tier 3, максимум два прохода).

## 5. За владельца

- **За владельца: способ присутствия в окне** — прогон выполняется отдельной сессией, стартующей
  в `09:00Z`; все решения «идти/стоять» принимаются по записанным выше условиям входа, а не по
  усмотрению.
- **За владельца: staged-каталог на узле** — `/root/p8c339`, пакет r2 распакован из
  `git archive 4320ff6` (не из рабочего дерева) и сверен по индексу на узле; это файловая
  подготовка, записей в кластер нет.
- **За владельца: подготовка образов** — два закреплённых образа пакета отсутствовали на всех трёх
  узлах, поэтому они предзагружены в containerd до окна (`ctr -n k8s.io images pull`). Это файловая
  подготовка узлов, а не объект в кластере: без неё этап 3 упирался бы в `ImagePullBackOff` внутри
  окна. Валидация пакета выполнена `--dry-run=server` (12 объектов, persistence не создавался).
- **За владельца: отчётность при частичном состоянии** — ручное доведение запрещено, вместо этого
  перечисление оставшихся изменений; откат только инструментом пакета и только из `FORWARD_STATE`.
- **За владельца: границы** — Rekor, anchors, сертификаты, подписи, Portal и Secret-содержимое
  вне объёма; `delete -f` не применяется; повторных записей нет.
- Эскалация владельцу не требуется: деньги, доступы, внешняя DNS и sign-off на мутацию прода уже
  закрыты нарядом #338.
## 9. Уроки окна 02.12.2026 (пост-фактум, вне исполненного порядка)

1. **URL гейта этапа 5.** `ctfe` публикует RFC 6962 API под `--log-prefix=sigstorescaffolding`,
   поэтому корневой `…:6962/ct/v1/get-roots` даёт `404` (`CT-GATE: FAIL`, rc 1). Проверять нужно
   ровно тот URL, который получает Fulcio: `…:6962/sigstorescaffolding/ct/v1/get-roots`
   (в §2 выше команда исправлена; исполненный прогон шёл по старой — `05-ct-gate.txt`).
2. **`--expect forward` и API-defaulting.** `preflight_prestate.py` не воспроизводит
   defaulting API-сервера для контейнеров, которые добавляет патч
   (`terminationMessagePath`/`terminationMessagePolicy`), поэтому живое применение даёт
   `DRIFT`/rc 20 при семантически верном forward-состоянии. Подтверждение равенства — сравнение
   шаблона после нормализации (`339-window-result.md` §4.1, `07c-template-normalization.txt`).
3. **TTL Job-ов.** `ttlSecondsAfterFinished=3600` у обоих Job-ов означает, что набор
   `ct_objects_present` через час уменьшается до 10, и `--expect forward` после этого даст
   второй `DRIFT` по `ct_objects`. Проверку forward-состояния нужно выполнять внутри часа
   после `completionTime` Job-ов либо фиксировать координаты без Job-ов.
4. **Один исполнитель на окно.** Параллельный (даже read-only) запуск того же окна портит
   доказательства, если у него общий `$OUT`; нужен замок (`O_EXCL` + UTC-метка владельца)
   и снятие страховочных cron-задач до передачи наряда в очередь
   (`00-COLLISION-AND-RESTORATION.md`).
