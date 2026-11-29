# Последовательность plan → apply → verify → rollback

Одна документированная последовательность для HTTPS-маршрута и публикации
якорей private Sigstore. Роль: engineer. До подтверждения контура владельцем
выполняется только `plan` и офлайн-`verify`; `apply` — BLOCKED.

Предусловие: пакет sigstore (Fulcio/Rekor/Trillian, PR #184) развёрнут в
namespace `sigstore`; контур и ответственный за TLS подтверждены владельцем
(заполнены `contour.zone`, `dns.records[*].target`, `tls.issuer.name`,
`meta.state=confirmed`). Целевой кластер — `meta.cluster`.

## 1. plan (dry-run, без изменений)

```sh
# Контекст: kubectl List-снимок существующих ресурсов, ПРИВЯЗАННЫЙ к кластеру.
kubectl -n sigstore get gateway,httproute,certificate,deployment,service,configmap \
  -o json | python3 -c 'import sys,json;d=json.load(sys.stdin);d["cluster"]="pak-portal";print(json.dumps(d))' \
  > existing.json

python3 render.py --plan --context existing.json
```

- Рендерит шаблоны из `profile.yaml` в `rendered/`: **9 Kubernetes-ресурсов**
  (`all.yaml`) и **1 DNS-документ** (`dns-records.yaml`, BIND9) — раздельно.
  DNS-документ (без `kind`/`apiVersion`) НИКОГДА не попадает в `all.yaml` и не
  передаётся в `kubectl`.
- **STOP (rc=2)** при пустом контуре / пустой DNS-цели / пустом issuer — с
  точной причиной.
- **STOP (rc=3)** при конфликте: чужой объект (без label
  `app.kubernetes.io/part-of=sigstore-https-trust`) с тем же
  kind/namespace/name — проверяются ВСЕ собственные kinds (Gateway, HTTPRoute,
  Certificate, Deployment, Service, ConfigMap), не только Gateway.
- **STOP (rc=5)** если контекст не привязан к кластеру (`context.cluster` пуст
  или не равен `meta.cluster`) — снимок с другого кластера не применяется.
- Показывает план фактических изменений `CREATE/UPDATE/NO_CHANGE` по каждому
  ресурсу; повторный `plan` против того же состояния — **«no changes»**
  (идемпотентность).
- `plan` не меняет кластер. Успешный render ≠ развёртывание.

## 2. apply (после подтверждения владельца и решения архитектора)

```sh
set -euo pipefail
# meta.state=confirmed, контур/issuer/DNS заполнены ответом владельца.
# render.py --apply откажется при meta.state != confirmed (rc=4) и рендерит ЗАНОВО;
# при любой ошибке рендера/конфликте скрипт прерывается ДО kubectl (fail-closed).
python3 render.py --apply            # fresh render, gated; не применяет старый файл
kubectl apply -f rendered/all.yaml   # ТОЛЬКО после успешного рендера (set -e)
```

Применяются ТОЛЬКО собственные ресурсы пакета (Gateway, HTTPRoute×3,
Certificate, trust Deployment/Service/ConfigMap×2). Сервисы fulcio/rekor,
namespace, GatewayClass и Secret'ы bootstrap не создаются и не изменяются.

**DNS применяется ОТДЕЛЬНО** к авторитетному BIND9 (не `kubectl`): оператор
переносит `rendered/dns-records.yaml` в зону `demo-pak.test` (172.30.143.10).
Откат DNS — восстановлением предыдущего файла зоны; в `kubectl`-откате DNS не
участвует.

Перед apply снимок исправного состояния:

```sh
mkdir -p snapshot && cp rendered/all.yaml snapshot/
```

## 3. verify (клиентская сторона)

Офлайн (всегда, воспроизводимо):

```sh
python3 offline_verify.py          # структурный контракт + негативы + rc-проверки
python3 verify_anchors.py --anchors-dir <published>/anchors --pins anchors/expected-fingerprints.pinned.json
```

`verify_anchors.py` — потребительская команда проверки опубликованного дерева
`/anchors/<version>/`: схема манифеста + SHA-256 файлов + DER/SPKI-отпечатки +
**сверка с независимым источником** (`expected-fingerprints.pinned.json`, no-TOFU).
Ненулевой код при: отсутствии/пустоте pins, неверном отпечатке, изменении файла
или изменении набора вместе с манифестом. `offline_verify.py` проверяет эти
сценарии по коду возврата (не по внутренним спискам ошибок).

Live-проверка (после ответа владельца, с runner/коннектора) — см. результат и
§ ниже:

```sh
getent hosts fulcio.<zone> rekor.<zone> trust.<zone>
openssl s_client -connect fulcio.<zone>:443 -servername fulcio.<zone> -verify_return_error
curl -fsS https://fulcio.<zone>/api/v2/configuration
curl -fsS https://rekor.<zone>/api/v1/log
curl -fsS https://trust.<zone>/anchors/current-version
curl -fsS https://trust.<zone>/anchors/<version>/manifest.json
# независимые отпечатки: verify_anchors.py против expected-fingerprints.pinned.json
```

## 4. rollback (к сохранённой исправной версии)

```sh
bash rollback.sh --plan ./snapshot   # печать плана (dry-run)
bash rollback.sh ./snapshot          # выполнение
```

`rollback.sh` (реализация `rollback.py`):
- **Требует** исправный snapshot `snapshot/all.yaml`; отсутствие — STOP (rc=3).
- **Проверка владельца/содержимого**: каждый документ snapshot'а должен быть
  собственным ресурсом пакета (kind/namespace/name из фиксированного набора +
  label `app.kubernetes.io/part-of=sigstore-https-trust`); чужой объект — STOP
  (rc=3), snapshot не применяется.
- **Восстановление**: `kubectl apply -f snapshot/all.yaml`.
- **Удаление только остатков**: удаляются лишь собственные ресурсы, которых НЕТ
  в исправном snapshot'е (разность наборов) — восстановленные ресурсы повторно
  НЕ удаляются.
- **Ошибка kubectl прерывает откат** ненулевым кодом (без молчаливого дрейфа).
- Общие ресурсы (namespace `sigstore`, GatewayClass `eg`, Services
  `fulcio`/`rekor`, Secret'ы bootstrap) НИКОГДА не удаляются (защитный guard).

## Границы

Без merge/main, dispatch/rerun, выпуска B, изменения admission-политики. Никаких
JWT, kubeconfig, приватных ключей или дампов Secret. ACCEPT ставит только
архитектор по конкретному SHA после проверки всех live-условий.
