# Trust anchors — private Sigstore (Fulcio/Rekor)

Каноничный источник публичных trust anchors приватного Sigstore (наряд #221,
live-деплой private Sigstore + сверка HTTPS trust anchors, #220). Публичные
материалы ТОЛЬКО: сертификаты Fulcio (root + intermediate, X.509 PEM) и открытый
ключ Rekor (PEM SubjectPublicKeyInfo). Приватные ключи здесь НЕ хранятся.

Вторичная публикация (сверка двух источников, решение владельца #197 п.4):
`/.well-known/trust-anchors` на ingress (trust.demo-pak.test), отдаётся
профилем `manifests/sigstore/https/profile.py` по `/anchors/<version>/`.

## Текущая версия: v1

Указатель: `current.json`.

| Роль | Файл | Формат | SHA-256 (PEM) | SHA-256 (DER / DER-SPKI) |
|---|---|---|---|---|
| fulcio-root | `v1/fulcio-root.pem` | x509-pem | `f38e7fe6c8e11b24300624ba9591a4c3a455bbf600ebf7ebb9f2f5144312068c` | `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9` |
| fulcio-intermediate | `v1/fulcio-intermediate.pem` | x509-pem | `f790bf35cf8bb5dc67832cc07797e142aa8299185e4086ff42e8aeb8b188f40e` | `6c424e7c8488da200437ea5ae418350d60c2bdccb118cc984e8ed41eb53babc0` |
| rekor | `v1/rekor.pem` | spki-pem | `e5b443f022fdb510593a0c18899c42077bee11f0d534170042d366e3d66ca39d` | `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10` |

Rekor `logId.keyId` (base64(sha256(DER SPKI))): `BLaCqgvJHQ/DJhS4A/E6q8BP2sMYQNOeZkeU+bGXnhA=`.

## Независимый источник

- id: `docs/architecture/trust-anchors` (этот каталог, фиксированный коммит).
- версия: `v1`.
- Запись доверия (trusted record, mediaType
  `application/vnd.otus-diplom.sigstore-trusted-record+json;version=1`) связывает
  ВСЕ роли для КАЖДОЙ публикуемой версии по DER-отпечатку (см. манифест).

## Сверка (архитектор)

Сравнить SHA-256 двух источников: (1) этот каталог на фиксированном коммите,
(2) `https://trust.demo-pak.test/.well-known/trust-anchors` (или `/anchors/v1/`).
Совпадение отпечатков DER/SPKI по роли и версии = публикация подтверждена.
