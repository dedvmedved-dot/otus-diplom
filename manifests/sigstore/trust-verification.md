# Проверка доверия приватного Sigstore — cosign v3.1.3

Роль: engineer. Наряд #182 (Tier 3). Статус: подготовка. **Живой прогон — BLOCKED**
до развёртывания в согласованном контуре (#162) и bootstrap корней. Офлайн-фикстуры
доказательством работающего сервиса не являются; приведённые команды — точная
процедура, которая исполняется против РАБОТАЮЩЕГО сервиса после admission.

## 0. Инструмент (закреплён)

- cosign v3.1.3 (linux-amd64)
  `SHA-256 = 4629c757b7618056f8ddd7e2625ae9fdd94c0372a65049520bc7d9df9efc7f71`
  `https://github.com/sigstore/cosign/releases/download/v3.1.3/cosign-linux-amd64`
  (значение совпадает с `test_cosign_cli_flags.py`; бинарный файл проверяется по
  SHA-256 ДО использования — подменённый бинарник не используется.)

## 1. Литералы allowlist (не параметризуются)

```
IDENTITY = repo:aiopslab/otus-diplom:ref:refs/heads/main
ISSUER   = https://git.aiopslab.online/api/actions
AUDIENCE = sigstore
REKOR    = https://rekor.sigstore.svc.cluster.local   # контур, фиксируется при #162
FULCIO   = https://fulcio.sigstore.svc.cluster.local  # контур, фиксируется при #162
```

## 2. Подпись / attestation (приватная, без публичного fallback)

```sh
# sign (механизм v3.1.3: --use-signing-config по умолчанию true → явные URL запрещены)
cosign sign \
  --signing-config signing-config.json \
  --trusted-root   trusted-root.json \
  --new-bundle-format \
  --oidc-client-id "$AUDIENCE" \
  --yes "$IMAGE@$DIGEST"

# attest (spdxjson / slsaprovenance) — тот же приватный механизм
cosign attest --type spdxjson \
  --signing-config signing-config.json \
  --trusted-root   trusted-root.json \
  --new-bundle-format \
  --oidc-client-id "$AUDIENCE" \
  --yes "$IMAGE@$DIGEST"
```

Публичный fallback отсутствует: эндпоинты приходят из signing-config (только
приватные), и cosign v3.1.3 отбраковывает явный `--fulcio-url` рядом с
`--signing-config` («cannot specify service URLs and use signing config»).

## 3. Проверка (verify / verify-attestation)

```sh
cosign verify \
  --certificate-identity       "$IDENTITY" \
  --certificate-oidc-issuer    "$ISSUER" \
  --rekor-url                  "$REKOR" \
  --trusted-root               trusted-root.json \
  "$IMAGE@$DIGEST"

cosign verify-attestation --type slsaprovenance \
  --certificate-identity       "$IDENTITY" \
  --certificate-oidc-issuer    "$ISSUER" \
  --rekor-url                  "$REKOR" \
  --trusted-root               trusted-root.json \
  --policy                     cosign-slsa-policy.cue \
  "$IMAGE@$DIGEST"
```

## 4. Матрица «позитив / отказ»

| # | Сценарий | Команда (изменён только указанный флаг) | Ожидаемый результат |
|---|---|---|---|
| P1 | Корректная identity + issuer + приватный Rekor + приватный trusted root | §3 без изменений | exit 0, «verified OK», сертификат → приватный Fulcio CA, запись в приватном Rekor |
| N1 | **Неверная identity** | `--certificate-identity "repo:aiopslab/otus-diplom:ref:refs/heads/evil"` | exit ≠ 0, «none of the expected identities matched» |
| N2 | **Неверный issuer** | `--certificate-oidc-issuer "https://evil.example/api/actions"` | exit ≠ 0, «none of the expected issuers matched» |
| N3 | Неверный audience (при подписи) | `--oidc-client-id "not-sigstore"` | Fulcio отказывает: aud токена ≠ `sigstore` (ClientID), сертификат не выдаётся |
| N4 | Отсутствие/чужой trusted root | `--trusted-root bad-root.json` (не Sigstore / чужой CA) | loader: «loading trusted root: failed to parse…»; гейт отказывает fail-closed |
| N5 | Публичный fallback | `--rekor-url "https://rekor.sigstore.dev"` | exit ≠ 0: подпись не имеет записи в приватном Rekor / ключ не совпадает с trusted root |
| N6 | Без подтверждённого trust (до bootstrap) | материалы отсутствуют | гейт `verify_keyless_trust_config` отказывает ДО push/sign (fail-closed) |

## 5. Соответствие гейту (одна и та же проверка)

Живая проверка §3 использует те же материалы, которые гейт
`verify_keyless_trust_config` (`forgejo_lock_gate.py:1119`) валидирует ДО push/sign:
- mediaType `signingconfig.v0.2` + `trustedroot v0.1`;
- `caUrls`/`oidcUrls`/`rekorTlogUrls` и `certificateAuthorities[].uri` /
  `tlogs[].baseUrl` == ровно приватные origins (чужой origin отбраковывается даже
  при совпадающем digest);
- читаемые cert chain + публичный ключ tlog; SHA-256 пины сходятся;
- запрет дополнительных сервисов (TSA/CT log) и публичного `*.sigstore.dev`.

## 6. Статус исполнения

`LIVE TRUST EVIDENCE: NOT VERIFIED — BLOCKED` (нет согласованного контура и
trust anchors). Отпечатки публичных корней и прогон P1/N1–N6 предъявляются
архитектору отдельно ПОСЛЕ bootstrap в согласованном контуре (см.
`docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`, «Блокеры»).
