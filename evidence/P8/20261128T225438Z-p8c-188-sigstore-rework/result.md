# P8C #188 — rework #184 по review-187.md: результат

Роль: engineer (Hermes). Основание: review #187 (REQUEST_CHANGES по PR #184, head
`199d8af82b78a96204a1769a2a5cc8679374b98e`), наряд #188.
База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.

NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR (этот файл предшествует
своему коммиту и не может содержать собственный SHA).

## Решение по пяти пунктам review-187.md

1. **Выдача и SAN → STOP (гейт НЕ ослаблен).** `fulcio-config.yaml`: снято ложное
   «SAN = sub». По исходному коду Fulcio v1.10.2 (`pkg/identity/github/principal.go`
   `Embed`) SAN = URI `https://github.com/<job_workflow_ref>`, `sub` — в custom
   extension (не проверяется `--certificate-identity`). Стандартный `github-workflow`
   НЕ выдаёт требуемый `repo:aiopslab/otus-diplom:ref:refs/heads/main` и требует
   GitHub-специфичные claims, которых нет у Forgejo Actions. → ARCHITECT DECISION
   REQUIRED (кастомный identity provider / webhook / смена контракта identity /
   иной механизм). Verify-side enforcement (точное равенство) не ослаблен.
2. **CT-free → STOP (без флагов обхода).** `trust-verification.md` §7: снято
   утверждение «верификация совместима без CT». cosign v3.1.3
   (`pkg/cosign/verify.go:258–265`) при keyless bundle и `IgnoreSCT=false` требует
   один SCT; пустой `ctlogs`/Rekor этого не отменяют. → ARCHITECT DECISION REQUIRED
   (частный CT log / иной механизм подписи / иной контракт). Флаги обхода запрещены.
3. **Wiring → сверено структурным render.** `values.yaml`: Service `fulcio`/`rekor`
   (== approved origins `fulcio.sigstore.svc.cluster.local` /
   `rekor.sigstore.svc.cluster.local`); `createcerts.enabled: false`; Rekor file
   signer (`signer=/var/run/rekor-signer/rekor.key` + `signerFileSecretOptions`);
   `rekor.trillian.forceNamespace: sigstore`. `bootstrap.md` §4: Secret keys
   `private`/`cert`/`password` (ровно как монтирует chart). Render: services /
   mounts / signer / DNS (incl. jobs) согласованы, конфликт с createcerts устранён.
4. **Негативы на реальном закреплённом gate.** `offline_verify.py`: прогон
   `forgejo_lock_gate.py keyless-trust-check` (pinned TOOLS SHA `365464c39e9244414a01ce9dd8d1beefd6cadf46`,
   blob `2e425cca17b327c1cbf2d2ca5fd675db7a25aac0`) на сгенерированных fixtures,
   сеть запрещена (`unshare -n`). Различимы POLICY (N4a чужой origin, N5 публичный
   origin, чужой issuer) vs PARSE (N4b битый cert) vs AUTHENTICITY (SHA mismatch).
   N3 (выдача) — live BLOCKED. Render без `--chart-dir` → SKIP (не PASS), rc≠0.
5. **Fail-closed rollback + точные env-пины.** `rollback.md`: §3 останавливается на
   ошибке API (rc≠0); §7 различает CLEAN/PRESENT/API_ERROR (rc≠0 в двух последних);
   проверяются именованные объекты (не только label). `bootstrap.md` §5/§6:
   материалы — repo secrets, пины SHA-256 — env закреплённого blob (обновление =
   отдельное утверждение blob); отпечаток Rekor по DER, SHA-256 = 32 байта.

## Воспроизводимые offline evidence (ОТДЕЛЬНО от BLOCKED live)

- `offline-verify.txt` — `python3 offline_verify.py --chart-dir <scaffold>
  --gate-path <forgejo_lock_gate.py>` → **38/38 PASS** (FULCIO_CONFIG, ALLOWLIST,
  JSON_EXAMPLES, GATE_NEGATIVES×6, RENDER×13, SECRET_SCAN).
- `render-summary.txt` — `helm template` закреплённого scaffold-0.6.125 (digest
  `2f6b5f4da8d699ad57d4ef9604f88026b65f2a239ed0dbd415fa5f48c19da1e6`): Service
  `fulcio`/`rekor`, Rekor file signer, trillian в `sigstore`, ctlog/tsa/tuf нет.
- `secret-scan.txt` — PEM/JWT/token/паттернов 0; `git diff --check` clean.
- Закреплённый gate: `forgejo_lock_gate.py` @ PINNED_TOOLS_SHA `365464c39e9244414a01ce9dd8d1beefd6cadf46`
  (blob `2e425cca17b327c1cbf2d2ca5fd675db7a25aac0`).

## Live evidence

`LIVE TRUST EVIDENCE: NOT VERIFIED — BLOCKED` (нет согласованного контура #162 и
trust anchors; выдача/верификация на живом Fulcio/Rekor не исполняются этим
нарядом). N3 (отказ по audience на выдаче) и P1/N1/N2/N6 — только после admission.

## Границы (соблюдены)

Без merge/main, dispatch/rerun, bootstrap, выпуска B и изменений инфраструктуры.
Секреты/JWT/приватные ключи в коммит не входят (только структуры-примеры и
одноразовые fixtures, генерируемые офлайн-проверкой во временном каталоге).
