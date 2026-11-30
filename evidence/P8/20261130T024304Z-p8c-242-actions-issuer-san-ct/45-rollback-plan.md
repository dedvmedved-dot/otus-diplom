# 45 — План проверки и отката (P8C #242, п.3)

Роль: engineer. Офлайн-PR — изменения обратимы. Мутация прода НЕ выполняется;
live proof-run и мутации контура (ctlog/выдача Fulcio) — отдельно, только после
sign-off на конкретный diff.

## Что является «диффом» этого PR (точный перечень)

1. `.forgejo/workflows/p8c-portal-forgejo-release.yml` — замена на отревизованный
   workflow #165–#179 с pins #239 (§42). Blob `2739e2eebe5651ddafaa0049f9766e91fb687350`.
2. `docs/architecture/trust-anchors/` — 6 файлов v1 из #222 (§40).
3. `evidence/P8/20261130T024304Z-p8c-242-actions-issuer-san-ct/` — свидетельства
   (§40–§45 + result.md). Носители только, не поведение.

Это repo-изменения, НЕ изменение прода (нет dispatch/sign/apply/push образа/lock).
Откат = `git revert <merge-SHA>` в main; отдельного k8s-отката не требуется.

## План проверки (критерии приёмки PR)

- [x] Отпечатки якорей v1 совпадают с #238/#223 (openssl DER/SPKI, §40).
- [x] Workflow: issuer/SAN/audience — точные литералы; tools `365464c3…`;
      source/tree/checkout/Go — pins #239 (§42).
- [x] Синтаксис workflow: YAML + 109 сбалансированных выражений + 4 jobs + OIDC
      только у release (§42).
- [x] Источник issuer (Forgejo `15.0.11+gitea-1.22.0`) подписывает workflow-specific
      claims `workflow`/`workflow_ref`; контракт `forgejo-subject` требует их точное
      равенство (§43, rework #245).
- [x] Негативные тесты 27/27 против гейта #179 (blob `2e425cca…`, SHA проверяется):
      чужой issuer/SAN/audience отклонён; другой workflow при тех же
      iss/aud/sub/repo/ref отклонён; отсутствующий/неверный `workflow`/`workflow_ref`
      отклонён (§44, rework #245).
- [ ] После merge: сверить доступность `docs/architecture/trust-anchors/` на
      фиксированном SHA слияния (п.1).

## Что остаётся для sign-off'd live-этапа (п.3) — НЕ здесь

1. **Мутация прода 1 — приватный CT log (ctlog):** развернуть ctlog в контуре
   (расширяет #172/#174), сгенерировать ключ, записать SPKI/log ID/период (§41).
2. **Мутация прода 2 — выдача Fulcio:** реализовать custom identity provider
   `forgejo-subject` и связать с гейтом (§43).
3. **Live proof-run:** отдельный разрешённый keyless прогон на main — без релиза,
   push образа, apply, записи lock. Сохранить run URL/SHA, digest, публичный
   bundle/leaf/chain, результат проверки точного issuer/SAN, цепочки к закреплённому
   Fulcio root, SCT закреплённым CT key, Rekor proof. Токен не публиковать.

Каждая мутация прода запрашивается на sign-off ОТДЕЛЬНО, с конкретным diff; без
sign-off мутация не выполняется.

## Откат live-этапа (предварительно, для будущего proof-run)

- ctlog/Fulcio: откат собственными `rollback-*` манифестами пакета sigstore (как в
  `manifests/sigstore/rollback.md`), только собственные объекты, общие не трогать.
- workflow/policy pin: вернуть `POLICY_WORKFLOW_SHA` на предыдущий blob и
  `git revert` PR; gated dispatch остаётся выключен (`admission_confirmed=false`,
  `oidc_trust_confirmed=false`).

## Вердикт п.3

Diff, план проверки и отката подготовлены. Sign-off запрашивается отдельно на
конкретную мутацию; live proof-run выполняется отдельно и без релиза/записи lock.
