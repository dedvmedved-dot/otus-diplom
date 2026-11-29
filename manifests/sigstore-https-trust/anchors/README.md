# Публикация якорей private Sigstore — /anchors/<version>/

Роль: engineer. Наряд #200 / задача #201. Статус: подготовка (live BLOCKED).

## Назначение

Канал распространения **только публичных** якорей доверия приватного Sigstore:
корневого и промежуточного CA Fulcio (X.509 PEM) и открытого ключа Rekor
(SubjectPublicKeyInfo PEM). Якоря извлекаются из авторитетного хранилища
действующего private Sigstore (manifests/sigstore/bootstrap.md), НЕ из
TLS-handshake и НЕ из публичного Sigstore.

## Раскладка (неизменяемые файлы)

```
/anchors/
  current-version                 # текст: "vN" — указатель текущей версии
  v1/
    fulcio-root.pem               # публичный корневой CA Fulcio (X.509 PEM)
    fulcio-intermediate.pem       # публичный промежуточный CA Fulcio (X.509 PEM)
    rekor.pub                     # открытый ключ Rekor (SPKI PEM)
    manifest.json                 # роль/имя/формат/версия/SHA-256 + DER-отпечатки
```

## Правила (спецификация P8C_HTTPS_TRUST_200.md, п.4)

1. **Неизменяемость.** Файлы версии `vN` не перезаписываются; новая версия —
   новый каталог `v(N+1)`.
2. **Манифест.** `manifest.json` (схема `manifest.schema.json`) на каждую
   запись: `role`, `name`, `format`, `sha256` (файла) и отдельно `fingerprint`
   (SHA-256 DER сертификата для x509 или DER-SPKI для ключа). DER-отпечаток =
   `sha256(base64_decode(PEM-body))`; для SPKI — тело блока `PUBLIC KEY`.
3. **Указатель версии.** `current-version` обновляется ТОЛЬКО после проверки
   полного набора (все файлы + манифест + отпечатки). Частичный набор не
   публикуется как current.
4. **Ротация.** Перекрытие версий при ротации документируется; возврат к
   отозванным/скомпрометированным ключам запрещён (revoked-версии не
   восстанавливаются в `current-version`).
5. **Независимая сверка.** Отпечатки сверяются с независимым каналом
   (см. `independent-expected.md` ниже) — НЕ копией хеша со страницы trust.

## Вычисление отпечатков (детерминировано, офлайн)

```sh
# Fulcio root/intermediate (X.509 PEM -> DER-отпечаток):
openssl x509 -in fulcio-root.pem -outform DER | sha256sum
# Rekor SPKI (PEM -> DER-SPKI отпечаток):
openssl pkey -pubin -in rekor.pub -outform DER | sha256sum
# SHA-256 файлов (для manifest.json):
sha256sum fulcio-root.pem fulcio-intermediate.pem rekor.pub
```

Эквивалент в коде — `verify_anchors.der_fingerprint()` (без openssl, по
base64-decode тела PEM), детерминированно совпадает с командой выше.

## Проверка опубликованного дерева (CLI, независимая сверка)

`verify_anchors.py` — потребительская команда, проверяющая опубликованное
дерево `/anchors/<version>/` по ДВУМ источникам:

```sh
python3 verify_anchors.py \
  --anchors-dir /srv/anchors \
  --pins anchors/expected-fingerprints.pinned.json
```

Проверяет: схему `manifest.json`, SHA-256 каждого файла, DER-отпечаток
(сертификат x509 / ключ SPKI), соответствие `manifest.version` указателю
`current-version`, и — обязательно — **сверку с независимым источником**
(`expected-fingerprints.pinned.json`): `source.pinned_root_fingerprint` непустой
(иначе no-TOFU BLOCKED) и каждый `fingerprint_sha256_der` совпадает с
опубликованным. Любое расхождение → ненулевой код возврата (rc=1); отсутствие
pins/файлов → rc=2.

## Реализация на trust-сервере

nginx (`trust-server.yaml.tpl`) отдаёт `/anchors/` только через GET/HEAD
(`limit_except GET HEAD { deny all; }`, `autoindex off`). Файлы — из ConfigMap
`trust-anchors`, который хранит **дерево версии/current-version** (ключи
`current-version` и `v1/...` разворачиваются при монтировании в подкаталоги) и
заполняется оператором при bootstrap из авторитетного хранилища. Реальные
корни/ключи в Git НЕ попадают.
