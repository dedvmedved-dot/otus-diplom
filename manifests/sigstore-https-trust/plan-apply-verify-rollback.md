# Последовательность plan → apply → verify → rollback

Одна документированная последовательность для HTTPS-маршрута и публикации
якорей private Sigstore. Роль: engineer. До подтверждения контура владельцем
выполняется только `plan` и офлайн-`verify`; `apply` — BLOCKED.

Предусловие: пакет sigstore (Fulcio/Rekor/Trillian, PR #184) развёрнут в
namespace `sigstore`; контур и ответственный за TLS подтверждены владельцем
(заполнены `contour.zone`, `dns.records[*].target`, `tls.issuer.name`,
`meta.state=confirmed`).

## 1. plan (dry-run, без изменений)

```sh
python3 render.py --plan
```

- Рендерит шаблоны из `profile.yaml` в `rendered/` и показывает список файлов.
- **STOP (rc=2)** при пустом контуре, пустой DNS-цели или пустом issuer —
  с точной причиной.
- **STOP (rc=3)** при конфликте с существующим ресурсом (передать
  `--context existing.json` со снимком `kubectl get gateway,httproute,certificate -o json`).
- `plan` не меняет кластер. Успешный render ≠ развёртывание.

## 2. apply (после подтверждения владельца и решения архитектора)

```sh
# meta.state=confirmed, контур/issuer/DNS заполнены ответом владельца
python3 render.py --apply   # откажется, если meta.state != confirmed (rc=4)
kubectl apply -f rendered/all.yaml
```

Применяются ТОЛЬКО собственные ресурсы пакета (Gateway, HTTPRoute×3,
Certificate, trust Deployment/Service/ConfigMap×2). Сервисы fulcio/rekor,
namespace, GatewayClass и Secret'ы bootstrap не создаются и не изменяются.

## 3. verify (клиентская сторона, после apply в согласованном контуре)

```sh
# Офлайн (всегда): структурный контракт + негативы
python3 offline_verify.py
```

Live-проверка (после ответа владельца, с runner/коннектора):

```sh
# DNS -> ожидаемая цель
getent hosts fulcio.<zone> rekor.<zone> trust.<zone>
# SNI/hostname + полная TLS-цепочка БЕЗ -k
openssl s_client -connect fulcio.<zone>:443 -servername fulcio.<zone> -verify_return_error
# read-only ответы API (Fulcio / Rekor), например:
curl -fsS https://fulcio.<zone>/api/v2/configuration
curl -fsS https://rekor.<zone>/api/v1/log
# Якоря: скачать все, проверить цепочку Fulcio и соответствие ключа Rekor журналу
curl -fsS https://trust.<zone>/anchors/current-version
curl -fsS https://trust.<zone>/anchors/<version>/manifest.json
# Независимые отпечатки: сверка с expected-fingerprints.pinned.json (п.5 спецификации)
```

Подмена одного файла якоря обязана завершать проверку ненулевым кодом. Повторный
`render.py --plan` не предлагает изменений (идемпотентность).

## 4. rollback (к сохранённой исправной версии)

```sh
# Снимок исправного состояния хранится в ./snapshot (создаётся перед apply):
mkdir -p snapshot && cp rendered/all.yaml snapshot/
# Откат:
bash rollback.sh --plan    # печать плана (dry-run)
bash rollback.sh ./snapshot
```

`rollback.sh` восстанавливает `snapshot/all.yaml` и удаляет ТОЛЬКО собственные
ресурсы (по точным именам). Общие ресурсы (namespace `sigstore`, GatewayClass
`eg`, Services `fulcio`/`rekor`, Secret'ы bootstrap `fulcio-server-secret` /
`rekor-signer` / `fulcio-root-key`) НИКОГДА не удаляются.

## Границы

Без merge/main, dispatch/rerun, выпуска B, изменения admission-политики. Никаких
JWT, kubeconfig, приватных ключей или дампов Secret. ACCEPT ставит только
архитектор по конкретному SHA после проверки всех live-условий.
