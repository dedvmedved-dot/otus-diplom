# 40 — Публикация публичных якорей #222 (P8C #242, п.1)

Роль: engineer. Офлайн. Публикуются ТОЛЬКО публичные trust anchors из #222, узким
PR (не сливается вся ветка `engineer/221-live-deploy-sigstore`). Приватные ключи
здесь не хранятся и не переносятся.

## Публикуемые файлы (каталог `docs/architecture/trust-anchors/`)

| Файл | Роль | Формат |
|---|---|---|
| `README.md` | каноничный источник + таблица отпечатков + сверка двух источников | — |
| `current.json` | указатель текущей версии `v1` | json |
| `v1/fulcio-root.pem` | корневой CA Fulcio | x509-pem |
| `v1/fulcio-intermediate.pem` | промежуточный CA Fulcio | x509-pem |
| `v1/rekor.pem` | открытый ключ Rekor | spki-pem |
| `v1/manifest.json` | манифест v1 (роль/имя/формат/SHA-256/DER-отпечаток) | json |

Источник: ветка `engineer/221-live-deploy-sigstore` (PR #222), каталог
`docs/architecture/trust-anchors/`.

## Независимая сверка отпечатков (openssl, офлайн)

```
openssl x509 -in v1/fulcio-root.pem         -outform DER | sha256sum
openssl x509 -in v1/fulcio-intermediate.pem -outform DER | sha256sum
openssl pkey -pubin -in v1/rekor.pem        -outform DER | sha256sum
openssl pkey -pubin -in v1/rekor.pem        -outform DER | openssl dgst -sha256 -binary | base64 -w0
```

| Роль | DER sha256 (пересчитано) | Совпадает с #238/#223 |
|---|---|---|
| fulcio-root | `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9` | ДА |
| fulcio-intermediate | `82ec9c20ba63190aaea044b66743fd26c23480bd84ff462623f61fd92f400b05` | ДА |
| rekor (SPKI DER) | `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10` | ДА |
| rekor `logId.keyId` | `BLaCqgvJHQ/DJhS4A/E6q8BP2sMYQNOeZkeU+bGXnhA=` | ДА |

## Доступность якорей из фактически используемого checkout (п.1)

До публикации `docs/architecture/trust-anchors/` отсутствовал в main и в кандидате
(см. #238 §2a). В этом PR каталог добавляется к базе #239; после слияния в main
отпечатки доступны по фиксированному коммиту слияния (новый SHA фиксируется после
merge). Вторичная публикация `/.well-known/trust-anchors` (ingress trust.demo-pak.test)
остаётся отдельным live-порядком (#226 §6.1) — не выполняется здесь.

## Вердикт п.1 (частично)

Публичные Fulcio/Rekor якоря — опубликованы и сверены. Отдельный CT SPKI — НЕ
входит в v1 (см. §41); до его получения п.1 закрыт не полностью.
