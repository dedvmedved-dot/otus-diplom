# Откат развёртывания приватного Sigstore

Роль: engineer. Наряд #186 (rework #184 по review-185.md). Статус: подготовка.
Исполняется оператором после admission; здесь — процедура.

Цель отката: вернуть кластер и release-путь в состояние «приватный Sigstore
отсутствует», при котором принятый workflow корректно отказывает fail-closed
(приватные материалы отсутствуют → выпуск B не подписывается и не публикуется).

## 0. Константы

```sh
RELEASE=sigstore
NS=sigstore
LABEL="app.kubernetes.io/instance=${RELEASE}"
```

## Порядок (обратный развёртыванию)

### 1. Снять repo secrets (оператор, вне Git)

`PRIVATE_TRUST_ROOT`, `PRIVATE_SIGNING_CONFIG`, `PRIVATE_TRUST_ROOT_SHA256`,
`PRIVATE_SIGNING_CONFIG_SHA256` — удалить/пометить недействительными. Это
немедленно делает `verify_keyless_trust_config` fail-closed (SHA-256 absent →
отказ), независимо от того, что ещё осталось в кластере.

### 2. Удалить Helm-релиз

```sh
helm -n "$NS" uninstall "$RELEASE"
```

### 3. Инвентаризация остатков КОНКРЕТНОГО релиза (с проверкой ошибок API)

`helm uninstall` НЕ удаляет PVC и завершённые Jobs — их нужно перечислить явно.
Ниже — инвентаризация по лейблу релиза для КАЖДОГО ресурсного типа, с проверкой
rc каждого вызова (grep по выводу «No resources found» здесь НЕ используется —
это ненадёжно, review-185 п.5).

```sh
INVENTORY_KINDS="deployments,statefulsets,services,ingresses,secrets,configmaps,persistentvolumeclaims,jobs,serviceaccounts,roles,rolebindings"
kubectl -n "$NS" get "$INVENTORY_KINDS" -l "$LABEL" -o name 2>&1
# Проверить rc вызова:
rc=$?
if [ "$rc" -ne 0 ]; then
  echo "INVENTORY FAILED rc=$rc — не продолжать (не считаем пустоту за успех)"; exit 1
fi
```

Каждый тип отдельно (для точной инвентаризации и журнала):

```sh
for kind in deploy statefulset svc ingress secret configmap pvc job sa role rolebinding; do
  echo "== $kind =="
  out=$(kubectl -n "$NS" get "$kind" -l "$LABEL" -o name 2>&1) || { echo "ERROR $kind rc=$?"; continue; }
  # Пустой результат — это ПУСТОЙ список (не «No resources» и не ошибка).
  [ -z "$out" ] && echo "(none)" || echo "$out"
done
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

### 5. Секреты-носители ключей (отдельные Secret, см. bootstrap.md §4)

```sh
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

### 7. Подтверждение отсутствия остатков (fail-closed)

```sh
out=$(kubectl -n "$NS" get "$INVENTORY_KINDS" -l "$LABEL" -o name 2>&1) \
  && [ -z "$out" ] && echo "RELEASE_RESIDUE=CLEAN" || echo "RELEASE_RESIDUE=PRESENT"
```

## Откат по причинам компрометации ключей

1. Немедленно снять repo secrets (шаг 1) — останавливает подпись.
2. Сгенерировать НОВЫЕ корни (`bootstrap.md`), заменить Secret-ы.
3. Обновить `trusted-root.json`/`signing-config.json` и их SHA-256 пины.
4. Старые подписи B перестают верифицироваться (новый trusted root) — это
   ожидаемое и требуемое поведение при компрометации CA.

## Что откат НЕ делает (важно)

- НЕ трогает `main` и НЕ меняет blob workflow (workflow в `main` — отдельное
  решение архитектора, #186 не разрешает публикацию).
- НЕ удаляет уже опубликованные образы/подписи (если выпуск уже был).
- НЕ откатывает сам release-путь Portal (это вне контура Sigstore).

## Критерии успешного отката

- `PRIVATE_TRUST_ROOT` / `PRIVATE_SIGNING_CONFIG` / оба `*_SHA256` отсутствуют/недействительны.
- `RELEASE_RESIDUE=CLEAN` для всех перечисленных типов (включая PVC и Jobs).
- Приватных корней/ключей в кластере нет; в Git их и не было.
- При следующем dispatch принятый workflow отказывает на шаге «Verify private
  keyless trust configuration» (fail-closed), выпуск B не происходит.
