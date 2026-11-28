# Откат развёртывания приватного Sigstore

Роль: engineer. Наряд #182 (Tier 3). Статус: подготовка. Исполняется оператором
после admission; здесь — процедура.

Цель отката: вернуть кластер и release-путь в состояние «приватный Sigstore
отсутствует», при котором принятый workflow корректно отказывает fail-closed
(приватные материалы отсутствуют → выпуск B не подписывается и не публикуется).

## Порядок (обратный развёртыванию)

1. **Снять repo secrets** (оператор, вне Git):
   `PRIVATE_TRUST_ROOT`, `PRIVATE_SIGNING_CONFIG`, `PRIVATE_SIGNING_CONFIG_SHA256`
   — удалить/пометить недействительными. Это немедленно делает
   `verify_keyless_trust_config` fail-closed (SHA-256 absent → отказ).

2. **Удалить Helm-релиз**:
   ```sh
   helm -n sigstore uninstall sigstore
   ```

3. **Удалить остатки ресурсов** (если namespace создавался отдельно и больше не нужен):
   ```sh
   kubectl -n sigstore delete secret fulcio-ca rekor-signer <fulcio-admin-secret> 2>/dev/null
   kubectl delete namespace sigstore   # только если контур целиком откатывается
   ```
   (Namespace удалять только по решению оператора — в нём могут быть смежные
   объекты контура.)

4. **Подтвердить отсутствие остатков** (fail-closed):
   ```sh
   kubectl get deploy,statefulset,svc,ingress,secret -n sigstore 2>&1 | grep -v "No resources" && echo "RESIDUE" || echo "CLEAN"
   kubectl get ns sigstore 2>&1 | grep -q NotFound && echo "NS_REMOVED" || echo "NS_PRESENT"
   ```

## Откат по причинам компрометации ключей

Если скомпрометирован корневой CA Fulcio или ключ Rekor:

1. Немедленно снять repo secrets (шаг 1 выше) — останавливает подпись.
2. Сгенерировать НОВЫЕ корни (`bootstrap.md`), заменить Secret-ы.
3. Обновить `trusted-root.json`/`signing-config.json` и их SHA-256 пины.
4. Старые подписи B перестают верифицироваться (новый trusted root) — это
   ожидаемое и требуемое поведение при компрометации CA.

## Что откат НЕ делает (важно)

- НЕ трогает `main` и НЕ меняет blob workflow (workflow в `main` — отдельное
  решение архитектора, #182 не разрешает публикацию).
- НЕ удаляет уже опубликованные образы/подписи (если выпуск уже был).
- НЕ откатывает сам release-путь Portal (это вне контура Sigstore).

## Критерии успешного отката

- `PRIVATE_TRUST_ROOT` / `PRIVATE_SIGNING_CONFIG` отсутствуют/недействительны.
- `kubectl get deploy -n sigstore` → пусто; namespace удалён или пуст.
- Приватных корней/ключей в кластере нет; в Git их и не было.
- При следующем dispatch принятый workflow отказывает на шаге «Verify private
  keyless trust configuration» (fail-closed), выпуск B не происходит.
