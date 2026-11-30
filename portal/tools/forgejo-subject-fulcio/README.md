# forgejo-subject — кастомный identity provider Fulcio (P8C #248)

Реализация контракта выдачи `forgejo-subject` (§43, rework #245) в РЕАЛЬНОМ пути
выдачи Fulcio. Код — патч поверх закреплённой версии Fulcio из
deployment-конфигурации пакета sigstore.

## Закреплённая версия (из deployment-конфигурации)

| Артефакт | Значение |
|---|---|
| Образ | `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f` |
| Источник | `manifests/sigstore/values.yaml` (`fulcio.server.image.version`) |
| Тег/commit исходников | `v1.10.2` → `e742ea2c686a11848fde01e8294297989117d167` |
| Chart/subchart | scaffold v0.6.125 / fulcio 2.11.7 |

## Что реализовано

Новый пакет `pkg/identity/forgejosubject` (principal + issuer) и его связка с
реестром провайдеров (`pkg/server/issuer_pool.go`), конфигом
(`pkg/config/config.go`: тип `forgejo-subject`, поля `Subject`/`Workflow`/
`WorkflowRef`, challenge claim `sub`) и legacy-диспетчером
(`pkg/challenges/challenges.go`).

Контракт (fail-closed, точное равенство, без regex/диагностики):

1. `iss`/`aud` проверяются OIDC-верификатором (coreos/go-oidc) по JWKS issuer'а
   и `ClientID`; несовпадение/чужая подпись → отказ ДО провайдера.
2. `sub` == `Subject` из конфига (точное равенство). SAN сертификата == `sub`,
   кодируется как **OtherName** GeneralName (OID 1.3.6.1.4.1.57264.1.7), НЕ как
   URI и НЕ расширяется (см. §43 «без конструирования URI»).
3. `workflow` == `Workflow`, `workflow_ref` == `WorkflowRef` из конфига (точное
   равенство). Отсутствие/пустота/несовпадение → отказ. Это отклоняет ДРУГОЙ
   workflow при тех же `iss/aud/sub/repo/ref`, а также отдельное несовпадение
   `workflow_ref` при правильном `workflow`.
4. Значения берутся ТОЛЬКО из подписанного id_token; запрос/CSR/заголовки не
   влияют на SAN/sub/workflow/ref.

Конфиг (`config-example.json`) монтируется как `fulcio-server-config/config.json`
(тот же механизм, что и текущий `manifests/sigstore/fulcio-config.yaml`).

## Файлы

- `forgejo-subject-fulcio.patch` — полный diff против `e742ea2c…` (v1.10.2).
- `pkg/identity/forgejosubject/principal.go`, `issuer.go` — провайдер.
- `pkg/identity/forgejosubject/principal_test.go` — юнит-тесты контракта.
- `pkg/server/forgejosubject_issuance_test.go` — интеграционный тест реального
  пути выдачи (gRPC `CreateSigningCertificate` → IssuerPool → forgejo-subject →
  CA → SAN).
- `hack/forgejo-stand/main.go` — изолированный локальный стенд (одноразовые
  ключи, отдельный процесс `fulcio serve`, независимая проверка openssl).
- `config-example.json` — рабочая схема конфига.

## Сборка и запуск

```bash
# 1) исходники закреплённой версии
git clone -b v1.10.2 https://github.com/sigstore/fulcio.git fulcio-v1.10.2
cd fulcio-v1.10.2 && git checkout e742ea2c686a11848fde01e8294297989117d167

# 2) применить патч
git apply /path/to/forgejo-subject-fulcio.patch

# 3) собрать бинарь Fulcio
go build -o fulcio .

# 4) юнит-тесты контракта БЕЗ фильтра (principal/issuer/Embed/Name) —
#    фильтр '-run ForgejoSubject' здесь НЕ используется, иначе unit-тесты
#    principal (TestPrincipalFromIDToken/TestName/TestEmbed) пропускаются
go test ./pkg/identity/forgejosubject/... -v

# 4a) целевые интеграционные server-тесты реального пути выдачи
go test ./pkg/server/ -run 'TestForgejoSubject' -v

# 5) изолированный стенд (отдельный процесс fulcio serve + одноразовые ключи)
go build -o forgejo-stand ./hack/forgejo-stand
FULCIO_BIN=$PWD/fulcio STAND_OUT=/tmp/evidence ./forgejo-stand
```

## Результат

Стенд (`forgejo-stand`) гоняет положительную выдачу, 9 негативных отказов
(включая отдельное несовпадение `workflow_ref` при правильном `workflow`) и
кейс «тело запроса не подменяет claims». Для CSR-кейса стенд разбирает
возвращённый leaf и требует ровно один OtherName SAN == закреплённому subject,
без CN/DNS/URI. Отказ классифицируется по gRPC status-коду (InvalidArgument/
Unauthenticated/PermissionDenied), а транспортный сбой (Unavailable/DeadlineExceeded
и т.п.) НЕ засчитывается как отказ. При неуспехе дочерний `fulcio serve`
завершается и одноразовые ключи удаляются до выхода.

Свидетельства — `evidence/P8/<ts>-p8c-248-forgejo-subject-fulcio/`.

## Офлайн-кандидат образа Fulcio (P8C #254)

Локальный OCI-кандидат из закреплённых исходников + принятый патч, без push /
deploy / apply / рабочего issuer / dispatch.

- **Рецепт:** `Containerfile` (multi-stage: `golang:1.27.3-trixie` builder →
  `gcr.io/distroless/static-debian13:nonroot` runtime; оба по `@sha256`).
- **Провенанс:** HEAD `e742ea2c…` + `git apply --index forgejo-subject-fulcio.patch`
  (staged-diff sha256 `5d9a5cc4…`), проверка `git diff --cached | sha256sum`
  == `5d9a5cc4…` (не `git apply` без `--index` — он оставляет индекс пустым).
- **Сборка (воспроизводимая):** из корня `fulcio-src` (после `cd fulcio-src`):
  ```bash
  buildctl build \
    --frontend dockerfile.v0 \
    --local context=. \
    --local dockerfile=<repo>/portal/tools/forgejo-subject-fulcio \
    --opt filename=Containerfile \
    --opt target=deploy \
    --opt platform=linux/amd64 \
    --opt build-arg:SOURCE_DATE_EPOCH=1795372193 \
    --output type=oci,dest=fulcio-candidate-oci.tar,rewrite-timestamp=true \
    --metadata-file=build-meta.json \
    --progress=plain
  ```
  `SOURCE_DATE_EPOCH=1795372193` (время коммита `e742ea2c`) + `rewrite-timestamp=true`
  закрепляют `config.created` и `history[].created`; две чистые сборки без общего
  кеша (`--no-cache`) должны дать один и тот же manifest digest.
- **Smoke-тест бинаря из образа:** `./smoke-test.sh <oci-tar> <fulcio-src> <out>`
  — извлекает `fulcio-server` из образа и гоняет `forgejo-stand` на тестовом
  конфиге `forgejo-subject` с одноразовыми ключами (11/11 PASS).

Фактические значения (image digest, digest базовых образов, SHA патча, SHA
бинаря) зафиксированы в
`evidence/P8/<ts>-p8c-254-fulcio-offline-candidate/result.md`. Слои и ключи в
репозиторий не коммитятся.
