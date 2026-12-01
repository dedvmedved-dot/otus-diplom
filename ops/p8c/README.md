# P8C cluster execution package — DEP-01 (netpol) + SCL-01/02 (HPA/PDB)

Подготовлено инженером по #341 (кластерный участок #340). **Ни один объект этим
пакетом пока не применён** — применение закрыто гейтом `release-precondition.sh`
(в `portal/versions.lock` до сих пор `image.digest=NOT_VERIFIED`, в registry
`git.aiopslab.online` нет пакета `aiopslab/otus-diplom-portal`).

## Состав

| файл | назначение |
|---|---|
| `docs/…/evidence/P8/20261201T231538Z-p8c-cluster-inventory/` | read-only инвентаризация 2026-12-01T23:16Z и результат проверки гейта |
| `portal/manifests/networkpolicy.yaml` | существующий кандидат DEP-01 (S1/S2a/S2b/S3/S4), не менялся |
| `portal/manifests/networkpolicy-tunnel-ingress.yaml` | **аддендум** для временного пути публикации (nginx→ssh -L→ClusterIP), по умолчанию НЕ применяется |
| `portal/manifests/hpa.yaml` | SCL-01: HPA min 2 / max 3 / CPU 70 % |
| `portal/manifests/pdb.yaml` | SCL-02: PDB `portal` minAvailable 1 (CNPG PDB не трогаются) |
| `ops/p8c/lib.sh` | общие функции: извлечение документа из мультидока, пробы, CNPG-статус |
| `ops/p8c/release-precondition.sh` | fail-closed гейт «digest/lock подтверждён» |
| `ops/p8c/dep01-apply.sh` | S1→S2a→S2b→S3 (+`--scl`) с пробой после каждого шага и автоматическим откатом |
| `ops/p8c/dep01-rollback.sh` | удаление только созданных объектов, по UID-precondition, в обратном порядке |
| `ops/p8c/postcheck.sh` | read-only приёмочный прогон (критерии #340 по кластеру) |

## Где запускать

На узле с kubectl и доступом к кластеру (в pak-portal — `node-01`), из корня репозитория:

```bash
export KUBECONFIG=/etc/kubernetes/admin.conf
export FORGEJO_TOKEN=...            # нужен только гейту (registry manifest)
export STATE_DIR=/var/tmp/p8c-dep01-state   # журнал UID переживает перезапуск сессии
```

## Порядок (единственный разрешённый)

```bash
# 0) гейт: без него ни одного изменения
bash ops/p8c/release-precondition.sh            # ожидается GATE=OPEN
# 0a) проверка без мутации (server-side dry-run всех объектов)
bash ops/p8c/dep01-apply.sh --dry-run --keep-tunnel --scl
# 1) netpol S1→S3 (+ HPA/PDB в том же прогоне)
bash ops/p8c/dep01-apply.sh --scl
# 2) приёмка
bash ops/p8c/postcheck.sh                       # ожидается POSTCHECK=PASS
# 3) откат при необходимости (только созданные объекты, по UID)
bash ops/p8c/dep01-rollback.sh --from-journal "$STATE_DIR/journal.tsv"
```

Флаг `--keep-tunnel` добавляет `p8c-portal-tunnel-ingress`: без него после S3 внешний
путь `https://chaos.jms-learnops.ru` закрывается (Gateway `portal-gateway` из S4 в
кластере отсутствует), при этом под остаётся здоровым — то есть отказ был бы тихим.
Аддендум удаляется тем же откатом, когда появится S4.

## Что гарантирует пакет

* `kubectl create` вместо `apply`: существующий объект никогда не «усыновляется» —
  прогон падает до следующего шага.
* каждый созданный объект пишется в журнал с UID; удаление сверяет UID и молча
  оставляет чужой/подменённый объект.
* порядок удаления обратный (S3→S2b→S2a→S1), то есть default-deny снимается раньше
  existing-flows.
* никаких изменений workload'ов, CNPG Cluster, Velero, LINSTOR, S3, чужих ns;
  `portal-db`/`portal-db-primary` PDB (UID `8b9a3b19…`, `30c03b11…`) не затрагиваются.
* секреты не читаются и не печатаются: пробы используют только HTTP-коды.

## Ожидаемое поведение проб по шагам

| шаг | жёсткая проба | почему |
|---|---|---|
| S1 | CNPG 3/3 + 2 streaming; portal `/startupz|/readyz|/livez`=200 | CNPG уже изолирован, портал ещё не выбран политикой |
| S2a | объект default-deny присутствует; проба портала — **записывается, не гейтится** | egress к БД закрыт до S3, деградация ожидаема и коротка |
| S2b | оба baseline-объекта присутствуют; проба портала — записывается | DNS восстановлен, БД ещё нет |
| S3 | политики присутствуют; CNPG 3/3; `/startupz|/readyz|/livez`=200 (`/readyz` доказывает DNS 53 + 5432) | полный набор flow'ов |
