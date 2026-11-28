# Bootstrap приватного Sigstore — генерация корней, хранение ключей, пиннинг

Роль: engineer. Наряд #186 (rework #184 по review-185.md). Статус: подготовка.
Исполняется владельцем/оператором ПОСЛЕ admission контура (#162) — НЕ инженером
в рамках этого наряда.

Приватные ключи **никогда** не попадают в Git, в коммиты, в values.yaml, в
README, в evidence. Хранятся только в Kubernetes Secret (или внешнем KMS/Vault),
доступном исключительно оператору/держателю ключей.

## 0. OpenSSL-профили CA (явные, не дефолт)

Промежуточный CA подписывается с **явным профилем CA** (review-185 п.5): без
него `openssl x509 -req` не проставляет `basicConstraints=CA:TRUE` /
`keyUsage=keyCertSign`, и цепочка не проходит проверку. Профиль задаётся файлом:

```sh
cat > ca-profile.cnf <<'EOF'
[ca]
default_ca = CA_default

[CA_default]
database    = index.txt
new_certs_dir = newcerts
serial      = serial
default_md  = sha256
policy      = policy_loose

[policy_loose]
commonName              = supplied

[req]
distinguished_name = dn
prompt             = no

[dn]

[v3_ca]
basicConstraints       = critical,CA:TRUE
keyUsage               = critical,keyCertSign,cRLSign
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid:always

[v3_leaf]
basicConstraints = critical,CA:FALSE
keyUsage         = critical,digitalSignature
extendedKeyUsage = codeSigning
EOF
```

## 1. Генерация корней

### 1.1 Fulcio — корневой CA (self-signed root) и промежуточный CA

```sh
mkdir -p newcerts && : > index.txt && echo 1000 > serial

# Корневой CA (root), EC P-256, 10 лет. КЛЮЧ ROOT НЕ МОНТИРУЕТСЯ в рабочий Secret.
openssl ecparam -genkey -name prime256v1 -noout -out fulcio-root.key
openssl req -new -x509 -key fulcio-root.key -sha256 -days 3650 \
  -subj "/O=<ORG>/CN=<FULCIO-ROOT-CA-CN>" -addext "basicConstraints=critical,CA:TRUE" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" -out fulcio-root.crt

# Промежуточный CA (intermediate), подписанный корнем С ЯВНЫМ ПРОФИЛЕМ v3_ca.
openssl ecparam -genkey -name prime256v1 -noout -out fulcio-int.key
openssl req -new -key fulcio-int.key -sha256 \
  -subj "/O=<ORG>/CN=<FULCIO-INT-CA-CN>" -out fulcio-int.csr
openssl x509 -req -in fulcio-int.csr -CA fulcio-root.crt -CAkey fulcio-root.key \
  -CAcreateserial -sha256 -days 1825 -extfile ca-profile.cnf -extensions v3_ca \
  -out fulcio-int.crt
```

### 1.2 Проверка цепочки до ТЕСТОВОГО листа (review-185 п.5)

```sh
# Тестовый leaf (как выдал бы Fulcio code-signing сертификат)
openssl ecparam -genkey -name prime256v1 -noout -out test-leaf.key
openssl req -new -key test-leaf.key -sha256 -subj "/CN=test-leaf" -out test-leaf.csr
openssl x509 -req -in test-leaf.csr -CA fulcio-int.crt -CAkey fulcio-int.key \
  -CAcreateserial -sha256 -days 1 -extfile ca-profile.cnf -extensions v3_leaf \
  -out test-leaf.crt

# Цепочка root -> intermediate -> leaf ДОЛЖНА верифицироваться.
openssl verify -CAfile fulcio-root.crt -untrusted fulcio-int.crt test-leaf.crt
# Ожидание: test-leaf.crt: OK
```

### 1.3 Rekor (Trillian log signer) — ключ подписи журнала

```sh
openssl ecparam -genkey -name prime256v1 -noout -out rekor.key
openssl ec -in rekor.key -pubout -outform DER -out rekor-pub.der   # SPKI DER
```

## 2. Публичные корни (то, что ПОПАДАЕТ в trusted-root.json)

- `certificateAuthorities[].certChain` = цепочка Fulcio: base64 DER
  `fulcio-int.crt` (+ `fulcio-root.crt`, если нужен полный chain).
- `tlogs[].publicKey.rawBytes` = base64 DER `rekor-pub.der`
  (`keyDetails` = фактический алгоритм ключа, например `PKIX_ECDSA_P256_SHA_256`).

### 2.1 Rekor: keyId ≠ treeID ≠ rootHash (review-185 п.5)

Три РАЗНЫХ величины, не путать:

| Величина | Что это | Где живёт |
|---|---|---|
| **logId.keyId** | SHA-256 от DER SPKI ключа Rekor, base64: `base64(sha256(rekor-pub.der))` | `trusted-root.json` `tlogs[].logId.keyId` |
| **treeID** | идентификатор Merkle-дерева Trillian (int64), заводится createtree | только Rekor/Trillian runtime, НЕ в trusted-root.json |
| **rootHash** | текущий корень Merkle-дерева (меняется с каждой записью) | только `/api/v1/log` runtime, НЕ в trusted-root.json |

`logId.keyId` вычисляется ДЕТЕРМИНИРОВАННО из ключа (офлайн), а НЕ снимается
с `rootHash`/`treeID`:

```sh
# keyId = base64(sha256(DER SPKI)) — ровно то, что cosign сверяет с отпечатком
openssl dgst -sha256 -binary rekor-pub.der | base64 -w0; echo
# Отпечаток для сверки (16-байтовый sha256 от DER SPKI):
openssl dgst -sha256 rekor-pub.der
```

`treeID` и `rootHash` фиксируются ПОСЛЕ развёртывания (`curl
https://rekor.<contour>/api/v1/log`), но в `trusted-root.json` НЕ входят.

## 3. Сборка trusted-root.json и signing-config.json

По структурам `trusted-root.json.example` / `signing-config.json.example`,
подставив реальные base64-байты и приватные эндпоинты контура
(`https://fulcio.sigstore.svc.cluster.local`, `https://rekor.sigstore.svc.cluster.local`).
mediaType строго:
- `application/vnd.dev.sigstore.trustedroot+json;version=0.1`
- `application/vnd.dev.sigstore.signingconfig.v0.2+json`

## 4. Хранение приватных ключей (НЕ в Git) — изоляция root key

**Правило (review-185 п.5): root private key НЕ монтируется вместе с intermediate
в рабочий Secret.** Fulcio подписывает листья промежуточным ключом; root нужен
только для переподписи intermediate — его приватный ключ живёт в ОТДЕЛЬНОМ,
внеполосном хранилище у отдельного держателя.

```sh
# (a) РАБОЧИЙ Secret Fulcio (монтируется в под): ТОЛЬКО промежуточный ключ +
#     публичная цепочка int+root + пароль. root.key ЗДЕСЬ НЕТ.
kubectl -n sigstore create secret generic fulcio-server-secret \
  --from-file=password=<(openssl rand -base64 32) \
  --from-file=cert.pem=<(cat fulcio-int.crt fulcio-root.crt) \
  --from-file=key.pem=fulcio-int.key

# (b) Secret держателя root (НЕ монтируется в под; только владелец/держатель):
kubectl -n sigstore create secret generic fulcio-root-key \
  --from-file=root.key=fulcio-root.key \
  --from-file=root.crt=fulcio-root.crt
# (далее: либо удалить из кластера в offline-хранилище KMS/Vault держателя,
#  либо ограничить доступ отдельной ролью, не привязанной к Fulcio pod.)

# (c) Ключ Rekor (Trillian log signer)
kubectl -n sigstore create secret generic rekor-signer \
  --from-file=rekor.key=rekor.key
# + секрет пароля админки Fulcio (см. values.yaml) — внешний.
```

## 5. Пиннинг SHA-256 (внеполосно, repo secrets)

Содержимое двух артефактов — из ДВУХ repo secrets (`PRIVATE_TRUST_ROOT`,
`PRIVATE_SIGNING_CONFIG`); их SHA-256 — из `env` принятого шаблона
(`portal/tools/p8c-portal-forgejo-release.yml.template`, строки 176/180).
ОБА SHA-256 обязательны (review-185 п.4: ранее был пропущен
`PRIVATE_TRUST_ROOT_SHA256`).

```sh
sha256sum trusted-root.json signing-config.json
# -> PRIVATE_TRUST_ROOT          = содержимое trusted-root.json (secret, НЕ Git)
# -> PRIVATE_SIGNING_CONFIG      = содержимое signing-config.json (secret, НЕ Git)
# -> PRIVATE_TRUST_ROOT_SHA256   = <64-hex sha256sum trusted-root.json>
# -> PRIVATE_SIGNING_CONFIG_SHA256 = <64-hex sha256sum signing-config.json>
# -> POLICY_WORKFLOW_SHA         = <workflow blob SHA> (уже существует)
```

Эти значения пишутся в repo secrets Forgejo (или в защищённое хранилище), НЕ в
Git. Гейт `verify_keyless_trust_config` (forgejo_lock_gate.py) сверяет ОБА
SHA-256 и approved origins fail-closed ДО push/sign; пиннинг — по ТОЧНЫМ байтам
(оба SHA-256 обязаны быть 64-hex и совпадать с байтами файлов), а не по «какому-то»
содержимому.

## 6. Отпечатки публичных корней (фиксируются ПОСЛЕ bootstrap)

```sh
openssl x509 -in fulcio-root.crt -noout -fingerprint -sha256
openssl x509 -in fulcio-int.crt -noout -fingerprint -sha256
openssl ec -in rekor-pub.der -inform DER -pubin -outform PEM | openssl dgst -sha256
sha256sum trusted-root.json signing-config.json
```

Эти отпечатки и живая проверка доверия (`trust-verification.md`) предъявляются
архитектору ТОЛЬКО после развёртывания в согласованном контуре. Офлайн-фикстуры
доказательством работающего сервиса не являются.
