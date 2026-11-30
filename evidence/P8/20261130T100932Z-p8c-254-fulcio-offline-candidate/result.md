# P8C #254 — офлайн-кандидат образа Fulcio с принятым forgejo-subject

> **SUPERSEDED / ЗАМЕНЁН (#257):** кандидат из этого каталога (manifest
> `sha256:b50e6ce8…`) НЕ воспроизводим — `config.created`/`history[].created`
> не были закреплены (равнялись моменту сборки). Воспроизводимый кандидат с
> закреплённым временем: manifest `sha256:f268bfac…bd45168`, см.
> `evidence/P8/20261130T105721Z-p8c-257-fulcio-reproducible/result.md`.
> Старый digest больше не считается кандидатом воспроизводимого рецепта.

Исполнимый шаг после #249/#251. Собран локальный OCI-кандидат из закреплённого
Fulcio и принятого патча. Без registry push, deploy/apply, правки production
values/lock, рабочего issuer и dispatch. oidc_trust_confirmed=false.

## Итог (одной строкой)

Локальный OCI-кандидат образа Fulcio собран из закреплённых исходников
`e742ea2c…` (v1.10.2) + принятый патч `5d9a5cc4…`; результат
`sha256:b50e6ce847b28e9dc5df331e9833560ff535933624b6372209ad4768b3bd5f70`;
smoke-тест бинаря, извлечённого из образа, на тестовом конфиге forgejo-subject
с одноразовыми ключами — **11/11 PASS**.

## Закреплённые входные данные

| Артефакт | Значение |
|---|---|
| Ветка-база наряда | `d846a1f311762f908e5faf66c52b139ecc45a204` (`engineer/248-forgejo-subject-fulcio`, rework #251) |
| Исходники Fulcio (tag) | `v1.10.2` |
| Исходники Fulcio (commit) | `e742ea2c686a11848fde01e8294297989117d167` |
| Принятый патч (SHA) | `5d9a5cc489eda59eac28c0d323eb92ff78a667f6aef43fa1dc8b19bad103c713` (`forgejo-subject-fulcio.patch`) |
| Эталонный образ (заменяемый) | `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f` |
| Go toolchain (в builder-образе) | `go1.27.3` (совпадает с `go 1.27.3` в go.mod) |

## Базовые образы (версии и digest)

| Роль | Образ | Digest |
|---|---|---|
| builder | `golang:1.27.3-trixie` | `sha256:af1bfc2614ebb1dbd31af514b78740fd678850e76498762b425ecee4c5c6ea80` |
| runtime | `gcr.io/distroless/static-debian13:nonroot` | `sha256:aafe993665bf6200db38a02c11a9351e782a84b6a45e7f33b6695638c88e3931` |

Оба — точные digest-пины из upstream Dockerfile sigstore/fulcio v1.10.2;
разрешены buildkit при сборке (сборка по `@sha256` не проходит без валидного
digest), т.е. digests подтверждены фактом успешного pull.

## Результат сборки

| Артефакт | Значение |
|---|---|
| Image digest (manifest) | `sha256:b50e6ce847b28e9dc5df331e9833560ff535933624b6372209ad4768b3bd5f70` |
| Config digest | `sha256:81024a35fd35b329a62d232bf6a3c438833d50b61defd97d7a2e48ec44f4ca00` |
| Бинарь `fulcio-server` (из образа) SHA | `e4c88e6cd641ddc7f54af9d10f9c9b021515065533f12cff54506779d12faa72` |
| Бинарь (file) | ELF 64-bit, statically linked, Go BuildID, GoVersion go1.27.3 |
| Платформа | linux/amd64 |
| Размер OCI-тарбола | 25 377 792 байт |

## Рецепт (см. `Containerfile`)

```bash
# 1) исходники закреплённой версии + принятый патч
git clone -b v1.10.2 https://github.com/sigstore/fulcio.git fulcio-src
cd fulcio-src && git checkout e742ea2c686a11848fde01e8294297989117d167
git apply /path/to/forgejo-subject-fulcio.patch   # sha256 5d9a5cc4…

# проверка провенанса перед сборкой
git rev-parse HEAD          # == e742ea2c686a11848fde01e8294297989117d167
git diff --cached | sha256sum  # == 5d9a5cc489eda59eac28c0d323eb92ff78a667f6aef43fa1dc8b19bad103c713

# 2) сборка локального OCI-кандидата (buildctl / BuildKit)
buildctl build \
  --frontend dockerfile.v0 \
  --local context=fulcio-src \
  --local dockerfile=<repo>/portal/tools/forgejo-subject-fulcio \
  --opt filename=Containerfile \
  --opt target=deploy \
  --output type=oci,dest=fulcio-candidate-oci.tar \
  --metadata-file=build-meta.json \
  --progress=plain
# image digest: jq -r '.containerimage.digest' build-meta.json
```

## Smoke-тест бинаря из образа (команда + протокол)

```bash
# извлечь бинарь из образа и прогнать стенд на одноразовых ключах
./portal/tools/forgejo-subject-fulcio/smoke-test.sh \
    /tmp/fulcio-candidate-oci.tar \
    /root/fulcio-v1.10.2 \
    evidence/P8/<ts>-p8c-254-fulcio-offline-candidate/smoke
```

Протокол (см. `smoke/stand-stdout.txt`) — бинарь `fulcio-server`, извлечённый
из образа (`e4c88e6c…`), запускается стендом `forgejo-stand` как отдельный
процесс `fulcio serve` с тестовым конфигом `forgejo-subject` и одноразовыми
ключами (root+intermediate CA и RSA-ключ OIDC issuer генерируются в памяти на
время прогона, удаляются до выхода; в evidence попадают только сертификаты, не
приватные ключи):

```
  [PASS] positive issuance SAN == repo:aiopslab/otus-diplom:ref:refs/heads/main
  [PASS] REFUSE wrong signature
  [PASS] REFUSE wrong iss
  [PASS] REFUSE wrong aud
  [PASS] REFUSE wrong sub
  [PASS] REFUSE missing workflow
  [PASS] REFUSE wrong workflow
  [PASS] REFUSE missing workflow_ref
  [PASS] REFUSE wrong workflow_ref (correct workflow)
  [PASS] REFUSE same sub, different workflow
  [PASS] body-override: CSR-leaf is single OtherName (no CN/DNS)
===============
ALL PASS (11/11)
```

## Что НЕ сделано (границы наряда)

- Нет registry push / mirror (образ только локально, `fulcio-candidate-oci.tar`).
- Нет deploy/apply, правки production values.lock / images.lock / lock-файлов.
- Нет рабочего issuer и dispatch; OIDC issuer в smoke-тесте — одноразовый
  in-process (127.0.0.1).
- Слои и ключи НЕ коммитятся (в коммите только рецепт + скрипты + протокол).
- oidc_trust_confirmed=false (живая выдача — отдельный sign-off).

## Свидетельства в этом каталоге

- `result.md` — этот файл.
- `Containerfile` (в `portal/tools/forgejo-subject-fulcio/`) — рецепт.
- `smoke-test.sh`, `extract-fulcio-binary.py` — команда и протокол smoke-теста.
- `smoke/` — протокол прогона (stand-stdout.txt, extract.json, binary-*.txt,
  config.json, openssl-leaf*.txt, issued-leaf*.pem.txt, fulcio-stand.log.txt —
  только сертификаты и логи, без приватных ключей).
