# P8C #186 — rework #184: результат (offline, НЕ live)

Роль: engineer (Hermes). Наряд: #186. База: PR #184 `3a36a804cd15df342186f3fcbb0bd21aa19f6631`.
Решение архитектора: review-185.md (пункты 1–5).

## Статус

Подготовительная часть — выполнена. **Живое trust evidence — BLOCKED** (нет
согласованного контура #162 и trust anchors). Офлайн-проверки ниже — НЕ live
evidence (отдельно от BLOCKED live).

## Воспроизводимые офлайн-проверки (на новом HEAD)

| Проверка | Артефакт | Результат |
|---|---|---|
| FULCIO_CONFIG / ALLOWLIST (граница выдачи + точный SAN/issuer/audience) | `offline-verify.txt` | PASS |
| JSON_EXAMPLES (mediaType + приватные origins + запрет `*.sigstore.dev` + CT-free) | `offline-verify.txt` | PASS |
| N3/N4a/N4b/N5 (offline-диагностика) | `offline-verify.txt` | PASS |
| RENDER закреплённого `scaffold` v0.6.125 (services/mounts/config, без ctlog/tsa/tuf) | `offline-verify.txt` + `render-summary.txt` | PASS (29/29) |
| SECRET_SCAN (PEM/JWT/token) | `secret-scan.txt` | CLEAN |

Раннер: `python3 manifests/sigstore/offline_verify.py --chart-dir <scaffold>`.

`git diff --check` — чист (см. коммит).

## Изменённые файлы

- `manifests/sigstore/fulcio-config.yaml` (п.1)
- `manifests/sigstore/values.yaml` (п.2 — chart `scaffold` v0.6.125 + pinned digests)
- `manifests/sigstore/bootstrap.md` (п.4/5 — CA-профиль, root-key изоляция, Rekor IDs, оба SHA-256)
- `manifests/sigstore/rollback.md` (п.5 — баг перенаправления, полная инвентаризация)
- `manifests/sigstore/trust-verification.md` (п.4 — парные attest + N3/N4/N5)
- `manifests/sigstore/trusted-root.json.example` (int+root chain, keyId=base64(sha256(DER SPKI)))
- `manifests/sigstore/README.md`, `manifests/sigstore/offline_verify.py` (новый)
- `docs/architecture/P8C_PRIVATE_SIGSTORE_TIER3_182.md`

## Несовместимость (вынесено архитектору, гейт НЕ ослаблен)

- Точный SAN на ВЫДАЧЕ: Fulcio `github-workflow` (v1.10.2) не имеет per-subject
  allowlist — SAN enforced на verify. → ARCHITECT DECISION REQUIRED если нужно
  ограничение на выдаче.
- CT: приватный контур без CT (`disable_ct_log`, `ctlogs=[]`); штатная верификация
  без CT совместима. → ARCHITECT DECISION REQUIRED если CT обязателен.

## Границы (соблюдены)

Без merge/main, dispatch/rerun, выпуска B, bootstrap, изменений инфраструктуры.

NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR
