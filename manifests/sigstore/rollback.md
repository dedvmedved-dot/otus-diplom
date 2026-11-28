# Откат развёртывания приватного Sigstore

Роль: engineer. Наряд #188 (rework #184 по review-187.md). Статус: подготовка.
Исполняется оператором после admission; здесь — процедура.

Цель отката: вернуть кластер и release-путь в состояние «приватный Sigstore
отсутствует», при котором принятый workflow корректно отказывает fail-closed
(приватные материалы отсутствуют → выпуск B не подписывается и не публикуется).

## 0. Константы

```sh
RELEASE=sigstore
NS=sigstore
LABEL="app.kubernetes.io/instance=${RELEASE}"
# ИМЕНОВАННЫЕ объекты (создаются bootstrap.md §4/§5), не полагаться только на label.
NAMED_SECRETS="fulcio-server-secret fulcio-root-key rekor-signer"
NAMED_OBJECTS="deploy/fulcio deploy/rekor svc/fulcio svc/rekor svc/trillian-logserver svc/trillian-logsigner svc/trillian-mysql"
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
INVENTORY_KINDS="deploy statefulset svc ingress secret configmap pvc job sa role rolebinding"
rc=0
for kind in $INVENTORY_KINDS; do
  echo "== $kind =="
  if ! out=$(kubectl -n "$NS" get "$kind" -l "$LABEL" -o name 2>&1); then
    echo "INVENTORY API ERROR kind=$kind rc=$? — STOP (не считаем пустоту за успех)"
    rc=1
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
kubectl -n "$NS" delete secret $NAMED_SECRETS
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

review-187 п.5: различать ТРИ исхода, ненулевой rc в двух последних. Проверяются
И label-выборка (все ресурсы релиза), И именованные объекты (секреты/ключевые
Deployments/Services — чтобы поймать созданные ВРУЧНУЮ объекты без label).

```sh
rc=0

# (a) Label-выборка по всем типам.
for kind in $INVENTORY_KINDS; do
  if ! out=$(kubectl -n "$NS" get "$kind" -l "$LABEL" -o name 2>&1); then
    echo "RELEASE_RESIDUE=API_ERROR ($kind rc=$?)"; rc=1; break
  fi
  if [ -n "$out" ]; then
    echo "RELEASE_RESIDUE=PRESENT ($kind: $out)"; rc=1; break
  fi
done

# (b) Именованные объекты (вне label-выборки).
if [ "$rc" -eq 0 ]; then
  for obj in $NAMED_SECRETS $NAMED_OBJECTS; do
    if ! out=$(kubectl -n "$NS" get "$obj" -o name 2>&1); then
      if echo "$out" | grep -q 'NotFound'; then
        :  # отсутствует — ожидаемо
      else
        echo "RELEASE_RESIDUE=API_ERROR ($obj rc=$?)"; rc=1; break
      fi
    else
      echo "RELEASE_RESIDUE=PRESENT ($obj)"; rc=1; break
    fi
  done
fi

if [ "$rc" -eq 0 ]; then echo "RELEASE_RESIDUE=CLEAN"; fi
exit "$rc"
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
