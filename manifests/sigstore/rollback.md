# Откат развёртывания приватного Sigstore

Роль: engineer. Наряд #190 (rework #184 по review-189.md). Статус: подготовка.
Исполняется оператором после admission; здесь — процедура.

Цель отката: вернуть кластер и release-путь в состояние «приватный Sigstore
отсутствует», при котором принятый workflow корректно отказывает fail-closed
(приватные материалы отсутствуют → выпуск B не подписывается и не публикуется).

## 0. Константы

ЕДИНСТВЕННЫЙ исполняемый источник инвентаризации — `manifests/sigstore/rollback-inventory.sh`
(RELEASE, NS, KUBECTL, LABEL, NAMED_SECRETS, NAMED_OBJECTS, INVENTORY_KINDS). Его
подключают через `.` (source) и §2, и §3, и канонический скрипт §7
(`rollback-residue-check.sh`) — списки НЕ дублируются нигде ниже.

- ИМЕНОВАННЫЕ объекты (создаются bootstrap.md §4/§5): Secret — с типом `secret/`,
  иначе `kubectl get "$obj"` трактует голое имя как ТИП ресурса (review-189 п.3).
- `NAMED_SECRETS`, `NAMED_OBJECTS`, `INVENTORY_KINDS` заданы ТОЛЬКО в
  `rollback-inventory.sh` и ОБЩИЕ для §2, §3 и §7.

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

`helm uninstall` снимает релиз; namespace (`$NS`) и release (`$RELEASE`) берутся из
inventory (раздел 0), который подключается ДО первого использования. Запускать из
корня репозитория `otus-diplom`.

```sh
. manifests/sigstore/rollback-inventory.sh

helm -n "$NS" uninstall "$RELEASE"
```

### 3. Инвентаризация остатков релиза (fail-closed на ошибке API)

`helm uninstall` НЕ удаляет PVC и завершённые Jobs — их нужно перечислить явно.
Каждый вызов `kubectl get` проверяется на rc; при ЛЮБОЙ ошибке API процедура
сообщает ненулевой rc (НЕ продолжает цикл и НЕ считает пустоту за успех —
review-187 п.5 / review-191 п.3). Блок самодостаточен: inventory подключается из
ЕДИНСТВЕННОГО источника `rollback-inventory.sh`; `exit` НЕ используется (флаг
отказа — в `$?` через `test`, чтобы не прерывать оболочку оператора перед §4–§7).
Отсутствие kubectl даёт rc=127 и `INVENTORY API ERROR` (не пустое «успех»).

Запускать из корня репозитория `otus-diplom`.

```sh
. manifests/sigstore/rollback-inventory.sh

rc=0
for kind in $INVENTORY_KINDS; do
  echo "== $kind =="
  out=$("$KUBECTL" -n "$NS" get "$kind" -l "$LABEL" -o name 2>&1); rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "INVENTORY API ERROR kind=$kind rc=$rc — STOP (не считаем пустоту за успех)"
    break
  fi
  [ -z "$out" ] && echo "(none)" || echo "$out"
done

# Флаг отказа — в `$?` (НЕ `exit`): канонический fail-closed gate — §7.
test "$rc" -eq 0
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

review-189 п.3 / review-191 п.3: различать ТРИ исхода, ненулевой rc в двух
последних. Проверяются И label-выборка (все ресурсы релиза), И именованные
объекты (секреты/ключевые Deployments/Services — чтобы поймать созданные
ВРУЧНУЮ объекты без label). Именованные Secret адресуются как `secret/<name>`
(не голым именем); отсутствие проверяется через `--ignore-not-found -o name`
(пустой stdout при rc=0 → отсутствует, непустой → PRESENT, любой rc≠0 →
API_ERROR); stderr НЕ разбирается по подстроке `NotFound`; сохраняется НАСТОЯЩИЙ
rc команды. ЕДИНСТВЕННАЯ реализация — канонический скрипт
`rollback-residue-check.sh` (этот блок вызывает ИМЕННО его, без inline-копии;
inventory — из `rollback-inventory.sh`). Выход: 0 → CLEAN, 1 → PRESENT, реальный
rc kubectl → API_ERROR. Отсутствие kubectl → rc=127 → API_ERROR (НЕ CLEAN).

Запускать из корня репозитория `otus-diplom`.

```sh
manifests/sigstore/rollback-residue-check.sh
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
