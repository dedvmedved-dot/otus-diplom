# Bootstrap приватного Sigstore — генерация корней, хранение ключей, пиннинг

Роль: engineer. Наряд #182 (Tier 3). Статус: подготовка. Исполняется владельцем/
оператором ПОСЛЕ admission контура (#162) — НЕ инженером в рамках этого наряда.

Приватные ключи **никогда** не попадают в Git, в коммиты, в values.yaml, в
README, в evidence. Хранятся только в Kubernetes Secret (или внешнем KMS/Vault),
доступном исключительно оператору.

## 1. Генерация корней

### 1.1 Fulcio — корневой CA (self-signed root) и промежуточный CA

```sh
# Корневой CA (root), EC P-256, 10 лет
openssl ecparam -genkey -name prime256v1 -noout -out fulcio-root.key
openssl req -x509 -new -key fulcio-root.key -sha256 -days 3650 \
  -subj "/O=<ORG>/CN=<FULCIO-ROOT-CA-CN>" -out fulcio-root.crt

# Промежуточный CA (intermediate), подписанный корнем
openssl ecparam -genkey -name prime256v1 -noout -out fulcio-int.key
openssl req -new -key fulcio-int.key -sha256 \
  -subj "/O=<ORG>/CN=<FULCIO-INT-CA-CN>" -out fulcio-int.csr
openssl x509 -req -in fulcio-int.csr -CA fulcio-root.crt -CAkey fulcio-root.key \
  -CAcreateserial -sha256 -days 1825 -out fulcio-int.crt
```

### 1.2 Rekor (Trillian log signer) — ключ подписи журнала

```sh
openssl ecparam -genkey -name prime256v1 -noout -out rekor.key
openssl ec -in rekor.key -pubout -outform DER -out rekor-pub.der   # SPKI DER
```

## 2. Публичные корни (то, что ПОПАДАЕТ в trusted-root.json)

- `certificateAuthorities[].certChain` = цепочка Fulcio: base64 DER
  `fulcio-root.crt` (+ `fulcio-int.crt`, если нужен полный chain).
- `tlogs[].publicKey.rawBytes` = base64 DER `rekor-pub.der`
  (`keyDetails` = фактический алгоритм ключа, например `PKIX_ECDSA_P256_SHA_256`).
- `tlogs[].logId.keyId` = log ID, снятый с развёрнутого Rekor
  (`curl https://rekor.<contour>/api/v1/log` → `rootHash`/`treeID`/logID),
  НЕ выводится вручную.

## 3. Сборка trusted-root.json и signing-config.json

По структурам `trusted-root.json.example` / `signing-config.json.example`,
подставив реальные base64-байты и приватные эндпоинты контура
(`https://fulcio.sigstore.svc.cluster.local`, `https://rekor.sigstore.svc.cluster.local`).
mediaType строго:
- `application/vnd.dev.sigstore.trustedroot+json;version=0.1`
- `application/vnd.dev.sigstore.signingconfig.v0.2+json`

## 4. Хранение приватных ключей (НЕ в Git)

```sh
kubectl -n sigstore create secret generic fulcio-ca \
  --from-file=root.key=fulcio-root.key \
  --from-file=root.crt=fulcio-root.crt \
  --from-file=int.key=fulcio-int.key \
  --from-file=int.crt=fulcio-int.crt
kubectl -n sigstore create secret generic rekor-signer \
  --from-file=rekor.key=rekor.key
# + секрет пароля админки Fulcio (см. values.yaml)
```

## 5. Пиннинг SHA-256 (внеполосно, repo secrets)

```sh
sha256sum trusted-root.json signing-config.json
# -> PRIVATE_TRUST_ROOT          = содержимое trusted-root.json
# -> PRIVATE_SIGNING_CONFIG      = содержимое signing-config.json
# -> PRIVATE_SIGNING_CONFIG_SHA256 = <64-hex signing-config.json>
# -> POLICY_WORKFLOW_SHA          = <workflow blob SHA> (уже существует)
```

Эти значения пишутся в repo secrets Forgejo (или в защищённое хранилище),
НЕ в Git. Гейт `verify_keyless_trust_config` сверяет SHA-256 и approved origins
fail-closed до push/sign.

## 6. Отпечатки публичных корней (фиксируются ПОСЛЕ bootstrap)

```sh
openssl x509 -in fulcio-root.crt -noout -fingerprint -sha256
openssl ec -in rekor-pub.der -inform DER -pubin -noout -pubout | openssl dgst -sha256
sha256sum trusted-root.json signing-config.json
```

Эти отпечатки и живая проверка доверия (`trust-verification.md`) предъявляются
архитектору ТОЛЬКО после развёртывания в согласованном контуре. Офлайн-фикстуры
доказательством работающего сервиса не являются.
