# Откат развёртывания приватного Sigstore

Роль: engineer. Наряд #190 (rework #184 по review-189.md). Статус: подготовка.
Исполняется оператором после admission; здесь — процедура.

Цель отката: вернуть кластер и release-путь в состояние «приватный Sigstore
отсутствует», при котором принятый workflow корректно отказывает fail-closed
(приватные материалы отсутствуют → выпуск B не подписывается и не публикуется).

## 0. Константы

```sh
RELEASE=sigstore
NS=sigstore
LABEL="app.kubernetes.io/instance=${RELEASE}"
# ИМЕНОВАННЫЕ объекты (создаются bootstrap.md §4/§5): Secret — с типом `secret/`,
# иначе `kubectl get "$obj"` трактует голое имя как ТИП ресурса (review-189 п.3).
NAMED_SECRETS="secret/fulcio-server-secret secret/fulcio-root-key secret/rekor-signer"
NAMED_OBJECTS="deploy/fulcio deploy/rekor svc/fulcio svc/rekor svc/trillian-logserver svc/trillian-logsigner svc/trillian-mysql"
# Типы ресурсов для label-выборки — ОБЩИЕ для §3 и §7 (НЕ переопределять ниже;
# §3 завершается `exit`, §7 выполняется в новом shell и берёт список отсюда).
INVENTORY_KINDS="deploy statefulset svc ingress secret configmap pvc job sa role rolebinding"
```

## Порядок (обратный развёртыванию)

### 1. Снять материалы приватного trust (оператор, вне Git)

review-187 (строка 9): снятие ДВУХ **МАТЕРИАЛОВ** останавливает выпуск; пины —
это env закреплённого blob, а НЕ секреты.

- **Материалы** — repo secrets `PRIVATE_TRUST_ROOT`, `PRIVATE_SIGNING_CONFIG`:
  удалить/пометить недействительными. Это немедленно делает шаг «Verify private
  keyless trust configuration» fail-closed (материал absent → `test -n` падает
  → отказ), независимо от того, что ещё осталось в кластере.
- **Пины SHA-256** (`PRIVATE_TRUST_ROOT_SHA256`, `PRIVATE_SIGNING_CONFIG_SHA256`)
  — env-значения ЗАКРЕПЛЁННОГО workflow blob, НЕ секреты. Удаление «секрета с
  именем пина» ничего не меняет. Их смена = правка blob workflow = ОТДЕЛЬНОЕ
  утверждение blob (новый `POLICY_WORKFLOW_SHA`).

### 2. Удалить Helm-релиз

```sh
helm -n "$NS" uninstall "$RELEASE"
```

### 3. Инвентаризация остатков релиза (fail-closed на ошибке API)

`helm uninstall` НЕ удаляет PVC и завершённые Jobs — их нужно перечислить явно.
Каждый вызов `kubectl get` проверяется на rc; при ЛЮБОЙ ошибке API процедура
ОСТАНАВЛИВАЕТСЯ с ненулевым rc (НЕ продолжает цикл и НЕ считает пустоту за успех —
review-187 п.5).

```sh
rc=0
for kind in $INVENTORY_KINDS; do
  echo "== $kind =="
  out=$(kubectl -n "$NS" get "$kind" -l "$LABEL" -o name 2>&1); rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "INVENTORY API ERROR kind=$kind rc=$rc — STOP (не считаем пустоту за успех)"
    break
  fi
  [ -z "$out" ] && echo "(none)" || echo "$out"
done
exit "$rc"   # ненулевой rc при ошибке API останавливает откат
```

### 4. PVC / Jobs (остатки после uninstall) — удалять ТОЛЬКО по решению оператора

`helm uninstall` оставляет PVC (данные журнала Rekor / БД Trillian) и завершённые
Jobs (createcerts/createtree/createdb). Это резервные копии/журнал:

```sh
# Показать (read-only), НЕ удалять без решения:
kubectl -n "$NS" get pvc -l "$LABEL" -o name
kubectl -n "$NS" get jobs -l "$LABEL" -o name

# После решения оператора о сохранении журнала/резервных копий (снапшот PVC,
# экспорт БД) — удалить:
kubectl -n "$NS" delete pvc -l "$LABEL"
kubectl -n "$NS" delete jobs -l "$LABEL"
```

### 5. Секреты-носители ключей (ИМЕНОВАННЫЕ, см. bootstrap.md §4)

```sh
# Для delete — голые имена (тип `secret` задан явно; префикс `secret/` здесь не нужен).
kubectl -n "$NS" delete secret fulcio-server-secret fulcio-root-key rekor-signer
# + внешний секрет пароля админки Fulcio (оператор)
```

### 6. Namespace — НЕ удалять без решения (защита общего контура)

Namespace `sigstore` может содержать смежные объекты контура. Удаление —
только по явному решению оператора и только после шагов 3–5:

```sh
kubectl get ns "$NS" -o name   # читаем, не удаляем
# Решение оператора:
#   kubectl delete namespace "$NS"   # только если контур целиком откатывается
```

### 7. Подтверждение отсутствия остатков (CLEAN / PRESENT / API_ERROR)

review-189 п.3: различать ТРИ исхода, ненулевой rc в двух последних. Проверяются
И label-выборка (все ресурсы релиза), И именованные объекты (секреты/ключевые
Deployments/Services — чтобы поймать созданные ВРУЧНУЮ объекты без label).
Именованные Secret адресуются как `secret/<name>` (не голым именем); отсутствие
проверяется через `--ignore-not-found -o name` (пустой stdout при rc=0 →
отсутствует, непустой → PRESENT, любой rc≠0 → API_ERROR); stderr НЕ разбирается
по подстроке `NotFound`; сохраняется НАСТОЯЩИЙ rc команды. Каноническая
реализация — `rollback-residue-check.sh` (прогоняется офлайн-проверкой
`offline_verify.py` с kubectl-заглушкой); ниже тот же код inline.

```sh
rc=0

# (a) Label-выборка по всем типам (реальный rc, не `$?` после `!`).
for kind in $INVENTORY_KINDS; do
  out=$(kubectl -n "$NS" get "$kind" -l "$LABEL" -o name 2>/dev/null); rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "RELEASE_RESIDUE=API_ERROR ($kind rc=$rc)"; exit "$rc"
  fi
  if [ -n "$out" ]; then
    echo "RELEASE_RESIDUE=PRESENT ($kind: $out)"; exit 1
  fi
done

# (b) Именованные объекты (вне label-выборки): `secret/<name>`, отсутствие —
#     `--ignore-not-found -o name`, любой rc!=0 -> API_ERROR.
for obj in $NAMED_SECRETS $NAMED_OBJECTS; do
  out=$(kubectl -n "$NS" get "$obj" --ignore-not-found -o name 2>/dev/null); rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "RELEASE_RESIDUE=API_ERROR ($obj rc=$rc)"; exit "$rc"
  fi
  if [ -n "$out" ]; then
    echo "RELEASE_RESIDUE=PRESENT ($obj)"; exit 1
  fi
done

echo "RELEASE_RESIDUE=CLEAN"
exit 0
```

## Откат по причинам компрометации ключей

1. Немедленно снять материалы (шаг 1) — останавливает подпись.
2. Сгенерировать НОВЫЕ корни (`bootstrap.md`), заменить Secret-ы.
3. Обновить `trusted-root.json`/`signing-config.json` (новые материалы) и,
   ОТДЕЛЬНЫМ утверждением blob, их SHA-256 пины в workflow.
4. Старые подписи B перестают верифицироваться (новый trusted root) — это
   ожидаемое и требуемое поведение при компрометации CA.

## Что откат НЕ делает (важно)

- НЕ трогает `main` и НЕ меняет blob workflow (workflow в `main` — отдельное
  решение архитектора; правка пинов в blob — отдельное утверждение blob).
- НЕ удаляет уже опубликованные образы/подписи (если выпуск уже был).
- НЕ откатывает сам release-путь Portal (это вне контура Sigstore).

## Критерии успешного отката

- Материалы `PRIVATE_TRUST_ROOT` / `PRIVATE_SIGNING_CONFIG` отсутствуют/недействительны.
- `RELEASE_RESIDUE=CLEAN` для всех типов (включая PVC и Jobs) И для именованных объектов.
- Приватных корней/ключей в кластере нет; в Git их и не было.
- При следующем dispatch принятый workflow отказывает на шаге «Verify private
  keyless trust configuration» (fail-closed), выпуск B не происходит.
