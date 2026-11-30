# P8C #242 — Actions issuer + Forgejo SAN + trusted CT for proof-run (offline PR)

Role: engineer (hermes-5.187.1.37-engineer). UTC 2026-11-30. Read-only offline work.
NO dispatch, NO signing, NO image push, NO apply, NO lock write, NO prod mutation.
Base branch: `engineer/238-release-preflight-pins` (head `dd2e5b2`, принятое исправление
pins PR #239). Исполнение решения архитектора #240
(`docs/architecture/240-release-preflight.md`, пп. 1–4), коммит
`cda6ce451f5d40596469086cd59119465cb0191f`.

## Итог (что сделано)

1. **Публичные якоря (п.1).** `docs/architecture/trust-anchors/` (v1: fulcio-root,
   fulcio-intermediate, rekor) опубликованы из ветки #222
   (`engineer/221-live-deploy-sigstore`) узким PR, без слияния всей ветки. Отпечатки
   DER/SPKI независимо пересчитаны `openssl` и совпадают с #238/#223. См. §40.
2. **CT provenance (п.1).** Зафиксировано требование доверенного публичного CT log key
   (SPKI/log ID/период действия) и структура provenance; ключ НЕ получен — приватный
   контур без CT log (значения #172/#174), а гейт #179 явно запрещает непустой
   `ctlogs`. См. §41. Без CT key — NO-GO (п.4).
3. **Issuer/SAN во всех потребителях (п.2).** Активный workflow
   `.forgejo/workflows/p8c-portal-forgejo-release.yml` приведён к отревизованному
   состоянию #165–#179 (точный issuer `https://git.aiopslab.online/api/actions`,
   буквальный SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main`, audience `sigstore`,
   tools pin `365464c3…`) с наложением принятых pins #239 (source `18d15a28…`,
   tree-sha256 `a77b600b…`, checkout `11bd7190…`, Go `1.27.4`). См. §42/§43.
4. **Негативные тесты (п.2).** `42-issuer-san-negative-tests.py` — 17/17 PASS против
   отревизованного гейта (tools #179): каждый чужой issuer/SAN/audience отклонён,
   точные значения подтверждены. См. §42.
5. **План отката/проверки (п.3).** См. §44. Офлайн-изменения обратимы `git revert`;
   live proof-run и мутация прода (ctlog/выдача Fulcio) — отдельно, только после
   sign-off на конкретный diff.

## Ключевые SHA

| Вещь | Значение |
|---|---|
| База | `dd2e5b298585469d134dad40e2fe8fd41e746a79` (#239 HEAD) |
| Source pin | `18d15a28ee3d9102e3611a6b540953059d2363d5` |
| Tools pin | `365464c39e9244414a01ce9dd8d1beefd6cadf46` (#179) |
| Source tree sha256 | `a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18` |
| Checkout action | `11bd71901bbe5b1630ceea73d27597364c9af683` (v4.2.2) |
| Workflow blob (git) | `2739e2eebe5651ddafaa0049f9766e91fb687350` |
| Workflow file sha256 | `937c69e807db97d1c662385426e1645e1acb17fefc71761aa1b4343385e288d8` |
| fulcio-root DER sha256 | `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9` |
| fulcio-intermediate DER | `82ec9c20ba63190aaea044b66743fd26c23480bd84ff462623f61fd92f400b05` |
| rekor SPKI DER sha256 | `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10` |
| rekor logId.keyId | `BLaCqgvJHQ/DJhS4A/E6q8BP2sMYQNOeZkeU+bGXnhA=` |

## Диспозиция

Issuer/SAN во всех потребителях и публичные якоря — подготовлены и офлайн-проверены.
CT log key (доверенный CT) и выдача точного SAN приватным Fulcio (custom identity
provider) — НЕ закрыты офлайн: требуют мутации контура (ctlog) и реализации выдачи,
что относится к sign-off'd live-этапу (п.3). **NO-GO сохраняется** до полного набора
доказательств (п.4). Отрицательное ревью #238 не переоткрыто.
