# #341 · DEP-01 и SCL-01/02: live inventory и gate-проверка (кластерный участок #340)

* Исполнитель: инженер (`hermes-5.187.1.37-engineer`), наряд #341 (родитель #340).
* Время съёма инвентаризации: **2026-12-01T23:16Z** (22:16 МСК → 02:16 МСК 02.12).
* Метод: только чтение — `kubectl get/exec (SELECT)/logs`, `ctr images ls`, `systemd`,
  `dig`, `curl` (HTTP-коды), Forgejo API GET. Мutations: **0**.
* Сырые выгрузки: файлы `01…37` в этом каталоге (каждый — дословный вывод команды).

## Итог одной строкой

```text
INVENTORY=DONE (все факты ниже сняты с живого кластера)
EXECUTION=HELD_BY_GATE  GATE=CLOSED reason=release-not-produced
  portal/versions.lock: image.digest=NOT_VERIFIED
  registry git.aiopslab.online: catalog=["aiopslab/fulcio"] — пакета otus-diplom-portal нет
  images.lock: записи для portal-образа нет
  release-PR #342 (architect/340-closure, 25c8d73) — OPEN, не влит
MUTATIONS_IN_CLUSTER=0  NETPOL_APPLIED=NO  HPA_APPLIED=NO  PDB_APPLIED=NO
```

Это не «ожидание владельца»: отсутствует техническая предпосылка (выпущенный образ),
которая по #340 закреплена за архитектором и уже находится в открытом PR #342.
Гейт сформулирован машинно (`ops/p8c/release-precondition.sh`) и падает fail-closed;
подделывать digest вместо выпуска — запрещено.

## Инвентаризация (факты, не со слов)

### Кластер
| параметр | значение | файл |
|---|---|---|
| версия | v1.36.2 (gitCommit 24e2b02a…), контекст `kubernetes-admin@pak-portal` | `02-versions.txt` |
| узлы | node-01/02/03 = 172.30.140.101/102/103, control-plane, Astra 6.1.158-1, containerd 2.3.3, все Ready | `01-nodes-wide.txt` |
| CNI / SC | Calico v3.32.0 (3/3), StorageClass единственный `piraeus-r2` | `19-nodes-ds.txt`, `18-storageclass.txt` |
| метрики | metrics-server работает (`kubectl top nodes` отвечает) → HPA имеет источник метрик | живая проверка 23:17Z |

### ns `portal` — рабочие нагрузки
| объект | факт | uid |
|---|---|---|
| Deployment `portal` | 1/1 Ready, `image=docker.io/local/otus-diplom-portal:r1`, `imagePullPolicy=Never`, `nodeSelector=kubernetes.io/hostname=node-01`, replicas=1 | `dc1f72fb-2b30-4077-9777-f7923ad91b9d` |
| Pod `portal-845fdc9949-6wrr4` | Running 1/1 на node-01, imageID `sha256:114e0e7057e04e1edc7b8e6172647ab8ad417af2707ad436c4d661cb3c945147` (config digest), метка `app.kubernetes.io/name=pak-portal` | — |
| образ на узле | `docker.io/local/otus-diplom-portal:r1`, **manifest digest `sha256:729491486fbbebbff26acdd59b5ac681324b1e539e851f642580cf3a98814702`**, 9.8 MiB, linux/amd64 | `16-node-images.txt` |
| Service `portal` | ClusterIP 10.111.251.179, 80→8080, endpoints `10.244.190.41:8080` | `a2c7ed63-4d84-4402-bda9-5913d1784278` |
| Job `portal-migrate-0001` | Complete 1/1, лог `migration version 1 applied (checksum 53e37c762d9e)` | `09c7f178-8ca7-469b-830f-0d57bb860b44` |
| revision в приложении | лог старта: `serving on :8080 (revision 4c09d6b4a85e2d021516244988f48b92eade7acf)` — совпадает с PINNED_SOURCE_SHA workflow | `23-health-probes.txt` |

Соответствие «образ на узле ↔ заявленное в #340»: manifest digest совпадает байт-в-байт
(`72949148…4702`). Это **локальная** сборка: в registry такого образа нет, pull с другой
ноды невозможен — отсюда `imagePullPolicy: Never` и пин на node-01.

### База данных (CNPG) — не трогаем
| параметр | значение | файл |
|---|---|---|
| Cluster `portal-db` | 3/3 Ready, «Cluster in healthy state», primary `portal-db-2`, uid `e62f5e78-5d0d-4b94-a265-ec286c2ae84b` | `08/09` |
| PostgreSQL | 17.10 (Debian 17.10-1.pgdg13+1), `archive_mode=on`, `ssl=on`, 2 streaming standby | `15-db-identity.txt`, `cnpg_state` |
| образ | `ghcr.io/cloudnative-pg/postgresql:17.10-system-trixie@sha256:ba9e4969…4515` | `07-pod-images.txt` |
| БД / владелец | `portal` / `portal_app`, `enableSuperuserAccess=false`, `enablePDB=true` | `08-cnpg-cluster-yaml.txt` |
| storage | `piraeus-r2`, 10Gi; anti-affinity required по hostname | `08` |
| миграция в БД | `version=1, checksum=53e37c762d9efd4f8985ad848d33a6a3604c4554e65accb39429d14d62dfdbe7`, applied 2026-12-01 22:38:48Z | `14-schema-migrations.txt` |
| бэкапы | `scheduledbackup/portal-db-daily` (последний 21h), `backup`-объекты completed ежесуточно, `objectstore/portal-db-backup` | `09-cnpg-status.txt` |

### Существующие PDB (до нашей работы)
| PDB | minAvailable | allowedDisruptions | uid |
|---|---|---|---|
| `portal/portal-db` | 1 | 1 | `8b9a3b19-4baa-4ad3-ad37-c12a61d30bb2` |
| `portal/portal-db-primary` | 1 | 0 | `30c03b11-9638-46c7-a970-d0a5cbc31776` |
| `kube-system/calico-kube-controllers` | maxUnavailable=1 | 1 | вне области |

Оба PDB в `portal` — операторские (CNPG `enablePDB=true`). Пакет #341 их не создаёт,
не патчит и не удаляет; UID зафиксированы как маркеры «не наше».

### Состояние до изменений (baseline для until-diff)
* NetworkPolicy в `portal`: **0**. Во всём кластере одна — `sigstore/sigstore-https-ingress`.
* HPA: **нет ни одного** в кластере.
* PDB для портала: **нет** (есть только два операторских CNPG).

### Пробы здоровья (baseline)
| проба | код |
|---|---|
| mgmt `/startupz`, `/readyz`, `/livez` (port-forward к 8081) | 200 / 200 / 200 |
| mgmt `/healthz` | 404 (эндпоинта нет по контракту) |
| API через Service: `/api/v1/health`, `/api/v1/summary` без кред | 401 (Basic Auth, ожидаемо) |
| внешний путь `https://chaos.jms-learnops.ru` | 401 + JSON `UNAUTHORIZED`, TLS Let's Encrypt `CN=chaos.jms-learnops.ru`, 2026-12-01 → 2027-03-01 |

`/readyz`=200 означает живой `store.Ping` → DNS-резолв `portal-db-rw.portal.svc` и TCP 5432
с verify-full работают **сейчас**, до политик. Это и есть база для проверки «после S3».

### Путь публикации (влияет на S3!)
| звено | факт | файл |
|---|---|---|
| DNS | `chaos.jms-learnops.ru → 5.187.1.37` | живая проверка |
| Edge | nginx (`sites-enabled/chaos.jms-learnops.ru`) + `portal-tunnel.service` active: `ssh -N -L 127.0.0.1:18080:10.111.251.179:80 root@192.168.194.38` | `systemctl status` |
| Gateway | GatewayClass `eg` есть; Gateway **только** `sigstore/sigstore-gateway`; `portal-gateway` из DEP-01 S4 **отсутствует** | живая проверка |

**Следствие, найденное инвентаризацией:** `p8c-portal-flows` (S3) пускает ingress только
от 5-подписного идентити Envoy-датаплейна. Трафик по действующему пути приходит с адреса
node-01, а не от Envoy. Значит после S3 внешний UI гаснет, при этом под и `/readyz`
остаются зелёными — тихий частичный отказ, который не ловится ни одной пробой пода.
Решение и аддендум — ниже (`portal/manifests/networkpolicy-tunnel-ingress.yaml`,
применяется только по флагу `--keep-tunnel`).

## Проверка гейта «registry digest/lock подтверждён»

| источник | факт |
|---|---|
| `portal/versions.lock` (origin/main) | `image.registry=ghcr.io/dedvmedved-dot/otus-diplom-portal`, `image.digest=NOT_VERIFIED`, `verification_status=NOT_VERIFIED`, `application.go=1.27.3` |
| `images.lock` | записи для portal-образа **нет** (grep по `portal` пуст) |
| registry `git.aiopslab.online` | `GET /v2/_catalog` → `{"repositories":["aiopslab/fulcio"]}`; `GET /v2/aiopslab/otus-diplom-portal/tags/list` → 404 `NAME_UNKNOWN`; контрольный `GET /v2/aiopslab/fulcio/tags/list` → 200 `["v1.10.2"]` (метод проверки валиден) |
| Forgejo packages API | 1 пакет: `fulcio v1.10.2`; `otus-diplom-portal present: False` |
| workflow pins (main) | `GO_VERSION=1.27.3`, `PINNED_SOURCE_SHA=4c09d6b4…`, `PINNED_SOURCE_TREE_SHA256=e273368f…` — то есть CVE-бамп не влит |
| release-PR | **#342** `architect/340-closure` @ `25c8d73af4771a6fdbd5b0694a892b3e3f9baed9`, OPEN: Go 1.27.4, x/net/x/text, registry → `git.aiopslab.online/aiopslab/otus-diplom-portal`, новые pins |

Вывод: `GATE=CLOSED reason=versions.lock-image.digest=NOT_VERIFIED` (машинный вывод —
`30-gate-release-precondition.txt`). Ни одного изменения в кластере не сделано.

Отдельно зафиксировано противоречие в исходных данных (закрывается PR #342, не мной):
канонический `portal/manifests/deployment.yaml` на main указывал `ghcr.io/dedvmedved-dot/…`,
а #340 п.2 требует образ в `git.aiopslab.online/aiopslab/otus-diplom-portal`. Гейт читает
`versions.lock`, поэтому после вливания #342 проверит именно Forgejo-путь.

## Что сделано (артефакты, готовые к применению — но не применённые)

| артефакт | назначение | проверка |
|---|---|---|
| `ops/p8c/release-precondition.sh` | fail-closed гейт: lock → images.lock → байты манифеста в registry (sha256 тела + `Docker-Content-Digest`) → образ пода/деплоймента | запуск на node-01: `GATE=CLOSED` с точной причиной (`30-…`) |
| `ops/p8c/dep01-apply.sh` | S1→S2a→S2b→S3 с жёсткой пробой после шага, `kubectl create` (без «усыновления»), журнал UID, авт-откат по провалу | `--dry-run --keep-tunnel --scl` → **6 политик + HPA + PDB приняты API-сервером** (`--dry-run=server`), `EXIT=0` (`31-…`); после прогона `get netpol/hpa` — пусто (ничего не сохранено) |
| `ops/p8c/dep01-rollback.sh` | удаление только своих объектов по UID, обратный порядок | синтетический журнал: `SKIP(uid-mismatch)` для чужого `portal-db`, `SKIP(missing)`, `deleted=0` (`33-…`) |
| `ops/p8c/postcheck.sh` | приёмочный read-only прогон по критериям #340 | baseline: PASS на пробах портала и CNPG, FAIL на digest/pullPolicy/nodeSelector/netpol/HPA/PDB — ровно ожидаемое «до» (`32-…`) |
| `portal/manifests/hpa.yaml` | SCL-01: min 2 / max 3 / CPU 70 %, scaleDown 300 s | server-side dry-run OK |
| `portal/manifests/pdb.yaml` | SCL-02: `portal` minAvailable=1 (CNPG не затрагивается) | server-side dry-run OK |
| `portal/manifests/networkpolicy-tunnel-ingress.yaml` | аддендум: TCP 8080 с двух /32 node-01, только по флагу `--keep-tunnel` | server-side dry-run OK |
| `ops/p8c/README.md` | рантайм-регламент: где запускать, порядок, таблица проб по шагам | — |

## За владельца (решения, принятые без эскалации)

1. **Исполнение не начинаю, задачу не вешаю в BLOCKED.** Предпосылка (выпущенный образ)
   технически отсутствует и по #340 отнесена к архитектору; PR #342 уже открыт. Фиксирую
   факт машинной проверкой, а не отчётом; digest не подделываю, локальный тег за
   registry-образ не выдаю.
2. **SCL-01 границы:** minReplicas=2, maxReplicas=3, CPU 70 %. Обоснование: 1 реплика —
   SPOF и обнуляет PDB; потолок = число узлов, т.к. `topologySpreadConstraints` в
   Deployment нет, и #340 запрещает менять workload сверх переключения образа.
3. **SCL-02 область:** только `portal`, minAvailable=1. Операторские PDB `portal-db` /
   `portal-db-primary` не трогаю (Cluster менять запрещено).
4. **Аддендум для пути публикации** вынесен в отдельный файл и включается только явным
   флагом: по умолчанию S3 применяется строго по DEP-01, а предупреждение о закрытии
   внешнего пути печатается в лог прогона. Молча ломать доступ не согласен.
5. **Tier:** 2 — один проход, новых ревью-цепочек не открываю; PR #343 отдаю на merge
   владельцу/архитектору, обязательная задача архитектору создаётся отдельно.

## Границы, соблюдённые в этом наряде

* Мутаций в кластере — 0 (проверяемо: `get netpol/hpa` после dry-run пусто; UID из
  `36-live-uid-snapshot.txt` не изменились).
* Секретов в Git/evidence нет: только имена объектов, UID, HTTP-коды, версии.
* CNPG Cluster, Velero, LINSTOR/DRBD, S3, чужие namespace — не затрагивались.
* P8D+ не начинался. Старые ревью-цепочки не открывались.

## Следующий прогон (после merge #342 и выпуска образа)

```bash
export KUBECONFIG=/etc/kubernetes/admin.conf FORGEJO_TOKEN=… STATE_DIR=/var/tmp/p8c-dep01-state
bash ops/p8c/release-precondition.sh                       # GATE=OPEN обязателен
bash ops/p8c/dep01-apply.sh --scl --keep-tunnel            # S1→S3 + HPA/PDB
bash ops/p8c/postcheck.sh                                  # POSTCHECK=PASS обязателен
```

Порядок переключения Deployment на registry-digest (шаг 3 #340) выполняет тот, у кого
на руках подтверждённый digest: после `GATE=OPEN` это проверяемо одной командой.

## Ad-hoc verification of this package (2026-12-01T23:4xZ)

Канонической сюиты в репозитории нет, поэтому пакет проверен отдельным временным
харнессом `/tmp/hermes-verify-*.sh` (31 проверка, `SUITE=ad-hoc PASS=31 FAIL=0`):

1. `bash -n` — 5/5 скриптов (включая сборщик инвентаря).
2. `shellcheck -S warning` — чисто (был один SC2034 в `dep01-rollback.sh`, исправлен: `read -r … uid _`).
3. YAML новых манифестов разобран `yaml.safe_load_all`: HPA (kind/name, 2..3, CPU 70 %, scaleTargetRef), PDB (`portal`, minAvailable 1, селектор только `pak-portal`), аддендум (2 × ipBlock /32, только TCP 8080, только Ingress), DEP-01 кандидат — 6 различимых документов в порядке S1,S2a,S2b→S3.
4. `extract_doc` — 7/7 имён извлекаются точно, ловушка префикса `p8c-portal-flows` vs `p8c-portal-dataplane-flows` не срабатывает, несуществующее имя даёт пусто.
5. Статические гарантии `dep01-apply.sh`: нет `kubectl apply` (только `create`); порядок `S1 S2a S2b S3 S3 S3-addendum SCL-01 SCL-02`.
6. Гейт на фикстурах (4 матрицы): `NOT_VERIFIED` → closed; расхождение `versions.lock`↔`images.lock` → closed; `verified:false` → closed; согласованные локи при недостижимом registry → closed (`registry-manifest-http-000`), `GATE=OPEN` не выдаётся ни в одном случае.
7. Живой кластер: `dep01-apply --dry-run --keep-tunnel --scl` → `EXIT=0`, 8 объектов приняты API-сервером, в `portal` после прогона `netpol+hpa=0`; `postcheck.sh` видит `/readyz=200` и падает ровно на пред-релизных критериях; rollback на чужом UID → `SKIP(uid-mismatch)`; тестовые копии удалены.

Это ad-hoc проверка поведения, а не «зелёная сюита»: полноценный приёмочный прогон —
`dep01-apply.sh --scl --keep-tunnel` + `postcheck.sh` после выпуска образа.
