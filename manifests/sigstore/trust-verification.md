# Проверка доверия приватного Sigstore — cosign v3.1.3

Роль: engineer. Наряд #188 (rework #184 по review-187.md). Статус: подготовка.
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

## 5. Матрица «позитив / отказ»

| # | Сценарий | Команда (изменён только указанный флаг) | Ожидаемый результат | Проверка |
|---|---|---|---|---|
| P1 | Корректная identity+issuer+приватный Rekor+приватный trusted root | §4a без изменений | exit 0, «verified OK», сертификат → приватный Fulcio CA, запись в приватном Rekor | гейт `keyless-trust-check` = True (офлайн, до сети) |
| N1 | Неверная identity | `--certificate-identity "repo:aiopslab/otus-diplom:ref:refs/heads/evil"` | exit ≠ 0, «none of the expected identities matched» | `identity_is_confirmed` = False (точное равенство) |
| N2 | Неверный issuer | `--certificate-oidc-issuer "https://evil.example/api/actions"` | exit ≠ 0, «none of the expected issuers matched» | `issuer_is_confirmed` = False |
| N3 | Неверный audience (при подписи) | `--oidc-client-id "not-sigstore"` | Fulcio отказывает именно по `aud` ДО выдачи и без записи JWT/сертификата в Rekor | **LIVE BLOCKED** (требует работающего Fulcio) — гейт/литерал `--oidc-client-id sigstore` |
| N4a | Валидный, но ЧУЖОЙ trusted root (корректно парсится, чужой origin) | реальный гейт `keyless-trust-check` на фикстуре с чужим origin | отказ гейта **по ПОЛИТИКЕ origin** («not the approved private origin»), парсинг успешен | реальный гейт, причина = policy |
| N4b | НЕчитаемый/битый root (ошибка разбора) | реальный гейт `keyless-trust-check` на фикстуре с битым DER | отказ гейта **по ОШИБКЕ РАЗБОРА** («not a readable certificate/key») | реальный гейт, причина = parse |
| N5 | Публичный origin Rekor (`*.sigstore.dev`) | реальный гейт `keyless-trust-check` с origin `https://rekor.sigstore.dev` | отказ гейта **по ПОЛИТИКЕ origin** («public sigstore host»), до любого сетевого обращения | реальный гейт, причина = policy |
| N6 | Без подтверждённого trust (до bootstrap) | материалы отсутствуют | гейт отказывает ДО push/sign (fail-closed) | SHA-256 pins absent → False |

N4a vs N4b — РАЗНЫЕ отказы (review-185 п.4, review-187 п.4): валидный чужой
root отклоняется по ПОЛИТИКЕ origin (парсится успешно), а битый root — по
ОШИБКЕ РАЗБОРА. N5 — отказ по origin ПУБЛИЧНОГО Rekor. N4a/N4b/N5 теперь
исполняются **реальным закреплённым гейтом** (`forgejo_lock_gate.py
keyless-trust-check`, SHA пина см. evidence) на изолированных fixtures с
запретом сети — см. `offline_verify.py` (режим `--gate-path`). N3 остаётся
LIVE BLOCKED (выдача — только на живом Fulcio).

## 6. Соответствие гейту (одна и та же проверка)

Живая проверка §4 использует те же материалы, которые закреплённый гейт
`forgejo_lock_gate.py keyless-trust-check` валидирует ДО push/sign:
- mediaType `signingconfig.v0.2` + `trustedroot v0.1`;
- `caUrls`/`oidcUrls`/`rekorTlogUrls` и `certificateAuthorities[].uri` /
  `tlogs[].baseUrl` == ровно приватные origins (чужой origin отбраковывается даже
  при совпадающем digest);
- читаемые cert chain + публичный ключ tlog (полный DER-разбор); ОБА SHA-256
  пина сходятся (`--signing-config-sha256`, `--trust-root-sha256`);
- запрет дополнительных сервисов (TSA/CT log) и публичного `*.sigstore.dev`.

## 7. НЕСОВМЕСТИМОСТЬ БЕЗ CT — STOP (review-187 п.2, НЕ ослабление политики)

**Снято утверждение о совместимости «без CT» (review-185 п.4).** По исходному
коду cosign v3.1.3 (`pkg/cosign/verify.go:258–265`): при keyless bundle и
штатном `IgnoreSCT=false` (значение по умолчанию) верификация ТРЕБУЕТ один SCT
(Signed Certificate Timestamp) сертификата. Пустой `ctlogs` в trusted-root
этого требования НЕ отменяет, а приватный Rekor его НЕ заменяет — Rekor и CT
log выполняют разные функции (журнал прозрачности vs. Certificate Transparency).

Приватный контур по решению #172/#174 НЕ разворачивает CT log (`ctlogs: []`,
`timestampAuthorities: []`, Fulcio `disable_ct_log: true`). Значит, штатная
`cosign verify/verify-attestation` keyless bundle в этом контуре НЕ проходит:
сертификат без SCT будет отвергнут при `IgnoreSCT=false`.

**STOP**: без CT log приватный контур НЕСОВМЕСТИМ со штатной верификацией
keyless bundle. Это НЕ лечится флагами обхода (`--insecure-ignore-sct` /
`IgnoreSCT=true`) — такие флаги являются ослаблением политики и НЕ допускаются.
Требуется отдельное решение архитектора. Кандидаты (НЕ утверждаются этим
нарядом):
   1. Развернуть приватный CT log (ctlog) в контуре — расширяет одобренный
      минимальный состав (Fulcio/OIDC/Rekor), требует пересмотра #172/#174;
   2. Сменить механизм подписи (не keyless Fulcio) на схему без SCT-требования;
   3. Принять иной контракт верификации отдельным решением (с синхронной
      правкой гейта, без ослабления «no public fallback / no unapproved
      additional services»).

До решения архитектора `oidc_trust_confirmed` остаётся `false`, выпуск B
отказывает fail-closed ДО push/sign. Гейт НЕ ослабляется.

## 8. Статус исполнения

`LIVE TRUST EVIDENCE: NOT VERIFIED — BLOCKED` (нет согласованного контура и
trust anchors). Отпечатки публичных корней и прогон P1/N1–N6 предъявляются
архитектору отдельно ПОСЛЕ bootstrap в согласованном контуре (см.
`docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`, «Блокеры»).
