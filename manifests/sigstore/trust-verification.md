# Проверка доверия приватного Sigstore — cosign v3.1.3

Роль: engineer. Наряд #186 (rework #184 по review-185.md). Статус: подготовка.
**Живой прогон — BLOCKED** до развёртывания в согласованном контуре (#162) и
bootstrap корней. Офлайн-фикстуры доказательством работающего сервиса не
являются; приведённые команды — точная процедура, которая исполняется против
РАБОТАЮЩЕГО сервиса после admission.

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
REKOR    = https://rekor.sigstore.svc.cluster.local    # контур, фиксируется при #162
FULCIO   = https://fulcio.sigstore.svc.cluster.local   # контур, фиксируется при #162
```

## 2. Подпись (sign) — приватная, без публичного fallback

```sh
cosign sign \
  --signing-config signing-config.json \
  --trusted-root   trusted-root.json \
  --new-bundle-format \
  --oidc-client-id "$AUDIENCE" \
  --yes "$IMAGE@$DIGEST"
```

## 3. Аттестации (attest) — ОБЕ пары create/verify, каждая со СВОИМ predicate

review-185 п.4: раньше создавался только SPDX без `--predicate`, а проверялся
SLSA — несогласованная пара. Теперь ДВЕ согласованные пары:

```sh
# 3a. SPDX (predicate = SBOM)
cosign attest --type spdxjson \
  --predicate "$RUNNER_TEMP/sbom.spdx.json" \
  --signing-config signing-config.json \
  --trusted-root   trusted-root.json \
  --new-bundle-format \
  --oidc-client-id "$AUDIENCE" \
  --yes "$IMAGE@$DIGEST"

# 3b. SLSA provenance (predicate = provenance.json)
cosign attest --type slsaprovenance \
  --predicate "$RUNNER_TEMP/provenance.json" \
  --signing-config signing-config.json \
  --trusted-root   trusted-root.json \
  --new-bundle-format \
  --oidc-client-id "$AUDIENCE" \
  --yes "$IMAGE@$DIGEST"
```

Публичный fallback отсутствует: эндпоинты приходят из signing-config (только
приватные), и cosign v3.1.3 отбраковывает явный `--fulcio-url` рядом с
`--signing-config` («cannot specify service URLs and use signing config»).

## 4. Проверка (verify / verify-attestation) — пары к §2/§3

```sh
# 4a. verify подписи (литеральные identity + issuer + приватный Rekor + trusted root)
cosign verify \
  --certificate-identity    "$IDENTITY" \
  --certificate-oidc-issuer "$ISSUER" \
  --rekor-url               "$REKOR" \
  --trusted-root            trusted-root.json \
  "$IMAGE@$DIGEST"

# 4b. verify-attestation SPDX (пара к 3a)
cosign verify-attestation --type spdxjson \
  --certificate-identity    "$IDENTITY" \
  --certificate-oidc-issuer "$ISSUER" \
  --rekor-url               "$REKOR" \
  --trusted-root            trusted-root.json \
  --policy                  cosign-spdx-policy.cue \
  "$IMAGE@$DIGEST"

# 4c. verify-attestation SLSA (пара к 3b)
cosign verify-attestation --type slsaprovenance \
  --certificate-identity    "$IDENTITY" \
  --certificate-oidc-issuer "$ISSUER" \
  --rekor-url               "$REKOR" \
  --trusted-root            trusted-root.json \
  --policy                  cosign-slsa-policy.cue \
  "$IMAGE@$DIGEST"
```

## 5. Матрица «позитив / отказ» (N3/N4/N5 — диагностируемы без публичной сети)

| # | Сценарий | Команда (изменён только указанный флаг) | Ожидаемый результат | Офлайн-диагностика |
|---|---|---|---|---|
| P1 | Корректная identity+issuer+приватный Rekor+приватный trusted root | §4a без изменений | exit 0, «verified OK», сертификат → приватный Fulcio CA, запись в приватном Rekor | гейт `verify_keyless_trust_config` = True (офлайн, до сети) |
| N1 | Неверная identity | `--certificate-identity "repo:aiopslab/otus-diplom:ref:refs/heads/evil"` | exit ≠ 0, «none of the expected identities matched» | `identity_is_confirmed` = False (точное равенство) |
| N2 | Неверный issuer | `--certificate-oidc-issuer "https://evil.example/api/actions"` | exit ≠ 0, «none of the expected issuers matched» | `issuer_is_confirmed` = False |
| N3 | Неверный audience (при подписи) | `--oidc-client-id "not-sigstore"` | Fulcio отказывает именно по `aud` (aud ≠ ClientID `sigstore`) ДО выдачи сертификата и **без записи JWT/сертификата в Rekor** | `audience_is_confirmed` = False (гейт) + литерал `--oidc-client-id sigstore` в §2/§3 |
| N4a | Валидный, но ЧУЖОЙ trusted root (корректно парсится, чужой origin) | `--trusted-root foreign-valid-root.json` (ca uri / tlog baseUrl ≠ приватные) | отказ гейта по origin: «not the approved private origin» (до сети) | `_validate_trusted_root` origin-check = False |
| N4b | НЕчитаемый/битый root (ошибка разбора) | `--trusted-root bad-root.json` (garbage base64 cert/key) | loader: «failed to parse certificate/public key»; отказ fail-closed | loader/gate `_readable_cert_bytes`/`_readable_pubkey_bytes` = False |
| N5 | Публичный origin Rekor (fallback) | `--rekor-url "https://rekor.sigstore.dev"` (или tlog baseUrl=*.sigstore.dev при верном digest) | отказ гейта по origin ДО сети, даже при совпадающем digest | `_approved_private_service_url` отбраковывает `*.sigstore.dev` до любого сетевого обращения |
| N6 | Без подтверждённого trust (до bootstrap) | материалы отсутствуют | гейт `verify_keyless_trust_config` отказывает ДО push/sign (fail-closed) | SHA-256 pins absent → False |

N4a vs N4b — РАЗНЫЕ отказы (review-185 п.4): валидный чужой root отклоняется
по ПОЛИТИКЕ origin (парсится успешно), а битый root — по ОШИБКЕ РАЗБОРА. N5 —
отказ по origin ПУБЛИЧНОГО Rekor (отличается от проверки bundle: N5 ловит
публичный origin до сети, а не валидность bundle).

## 6. Соответствие гейту (одна и та же проверка)

Живая проверка §4 использует те же материалы, которые гейт
`verify_keyless_trust_config` (`forgejo_lock_gate.py`) валидирует ДО push/sign:
- mediaType `signingconfig.v0.2` + `trustedroot v0.1`;
- `caUrls`/`oidcUrls`/`rekorTlogUrls` и `certificateAuthorities[].uri` /
  `tlogs[].baseUrl` == ровно приватные origins (чужой origin отбраковывается даже
  при совпадающем digest);
- читаемые cert chain + публичный ключ tlog; ОБА SHA-256 пина сходятся
  (`--signing-config-sha256`, `--trust-root-sha256`);
- запрет дополнительных сервисов (TSA/CT log) и публичного `*.sigstore.dev`.

## 7. Совместимость штатной верификации БЕЗ CT (офлайн, НЕ ослабление политики)

Приватный контур НЕ разворачивает CT log (`ctlogs: []`, `timestampAuthorities: []`,
Fulcio `disable_ct_log: true`). Штатная верификация cosign v3.1.3 совместима с
этим БЕЗ CT: `cosign verify/verify-attestation` с `--trusted-root` (ctlogs пуст) +
`--rekor-url` (приватный Rekor) проверяет подпись по trusted root и запись в Rekor,
не требуя CT/TSA. Это НЕ ослабление: политика «без дополнительных сервисов»
закреплена в гейте (`ctlogs`/`timestampAuthorities` обязаны быть пустыми) и НЕ
меняется. Офлайн это подтверждается структурой `trusted-root.json.example`
(пустые `ctlogs`/`timestampAuthorities`) и гейтом; живой прогон — BLOCKED.

## 8. Статус исполнения

`LIVE TRUST EVIDENCE: NOT VERIFIED — BLOCKED` (нет согласованного контура и
trust anchors). Отпечатки публичных корней и прогон P1/N1–N6 предъявляются
архитектору отдельно ПОСЛЕ bootstrap в согласованном контуре (см.
`docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`, «Блокеры»).
