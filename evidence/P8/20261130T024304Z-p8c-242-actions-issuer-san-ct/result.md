# P8C #242 + rework #245 — Actions issuer + Forgejo SAN + trusted CT + workflow binding (offline PR)

Role: engineer (hermes-5.187.1.37-engineer). UTC 2026-11-30. Read-only offline work.
NO dispatch, NO signing, NO image push, NO apply, NO lock write, NO prod mutation.
Base branch: `engineer/238-release-preflight-pins` (head `dd2e5b2`, принятое исправление
pins PR #239). Исполнение решения архитектора #240
(`docs/architecture/240-release-preflight.md`, пп. 1–4), коммит
`cda6ce451f5d40596469086cd59119465cb0191f`, с доработкой §43/§44 по решению
архитектора #244 (`docs/architecture/244-offline-review.md`, `38916a77…`).

## Rework #245 (что исправлено в §43/§44)

Архитектор (#244) указал: §43 отклоняет другой workflow только по iss/aud/sub,
буквальный `sub` привязывает repo/ref, но не путь workflow; в §44 нет пары
«те же repo/ref/iss/aud/sub, другой workflow»; тест жёстко указывал несуществующий
`/tmp/tools365` первым в `sys.path`.

1. **Источник issuer проверен.** Issuer = Forgejo `15.0.11+gitea-1.22.0`.
   Закреплённый исходник (tag `v15.0.11`) подтверждает: id_token ПОДПИСАН и несёт
   workflow-specific claims `workflow` и `workflow_ref`
   (`routers/api/actions/id_token.go` → `generateIDToken`; `services/actions/auth.go`
   → `IDTokenCustomClaims{Workflow json:"workflow", WorkflowRef json:"workflow_ref"}`
   + `generateOIDCExtra`; `services/actions/context.go` →
   `workflow_ref = {owner}/{repo}/{WorkflowDirectory}/{WorkflowID}@{ref}`). Discovery
   live-инстанса (`/api/actions/.well-known/openid-configuration`) перечисляет оба
   claims. Для этого workflow: `workflow = p8c-portal-forgejo-release.yml`,
   `workflow_ref = aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main`.
   `workflow_ref` различает workflow при том же `sub` — признак workflow есть и он
   проверяем. См. §43.
2. **Контракт §43 расширен.** Провайдер `forgejo-subject` теперь требует (в
   дополнение к iss/aud/sub): `workflow` == `p8c-portal-forgejo-release.yml` и
   `workflow_ref` == `…@refs/heads/main` (точное равенство); отсутствие/несовпадение
   — отказ в выдаче; значения берутся ТОЛЬКО из подписанного id_token (не из
   запроса); SAN не расширяется. См. §43.
3. **Тест §44 переписан.** Убран жёсткий `/tmp/tools365`; модуль гейта извлекается из
   закреплённого tools-коммита `365464c3…` (`git show`) и ОТКАЗЫВАЕТСЯ запускаться,
   если blob-SHA (`2e425cca…`) или sha256 (`a78110d6…`) не совпадают. Добавлена пара
   «те же iss/aud/sub/repo/ref, другой workflow → отказ», а также отсутствующий и
   неверный `workflow`/`workflow_ref` → отказ. **27/27 PASS** (транскрипт
   `44-issuer-san-negative-tests.transcript.txt`). См. §44.

## Итог (что сделано в #242)

1. **Публичные якоря (п.1).** `docs/architecture/trust-anchors/` (v1: fulcio-root,
   fulcio-intermediate, rekor) опубликованы из ветки #222 узким PR, без слияния всей
   ветки. Отпечатки DER/SPKI пересчитаны `openssl` и совпадают с #238/#223. См. §40.
2. **CT provenance (п.1).** Требование доверенного публичного CT log key (SPKI/log
   ID/период) и структура provenance зафиксированы; ключ НЕ получен (приватный контур
   без CT log, значения #172/#174). См. §41. Без CT key — NO-GO (п.4).
3. **Issuer/SAN во всех потребителях (п.2).** Активный workflow
   `.forgejo/workflows/p8c-portal-forgejo-release.yml` приведён к отревизованному
   состоянию #165–#179 с pins #239. См. §42/§43.
4. **Негативные тесты (п.2).** `44-issuer-san-negative-tests.py` — 27/27 PASS против
   отревизованного гейта (tools #179, blob `2e425cca…`): чужой issuer/SAN/audience
   отклонён, и (rework #245) другой workflow при тех же iss/aud/sub/repo/ref отклонён.
   См. §44.
5. **План отката/проверки (п.3).** См. §45. Офлайн-изменения обратимы `git revert`;
   live proof-run и мутация прода — отдельно, только после sign-off.

## Ключевые SHA

| Вещь | Значение |
|---|---|
| База | `dd2e5b298585469d134dad40e2fe8fd41e746a79` (#239 HEAD) |
| Source pin | `18d15a28ee3d9102e3611a6b540953059d2363d5` |
| Tools pin | `365464c39e9244414a01ce9dd8d1beefd6cadf46` (#179) |
| Gate module git blob SHA (tools pin) | `2e425cca17b327c1cbf2d2ca5fd675db7a25aac0` |
| Gate module sha256 (tools pin) | `a78110d640944a38cba2efb0841414829ba6df120920b388fe19d40313263385` |
| Source tree sha256 | `a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18` |
| Checkout action | `11bd71901bbe5b1630ceea73d27597364c9af683` (v4.2.2) |
| Workflow blob (git) | `2739e2eebe5651ddafaa0049f9766e91fb687350` |
| Workflow file sha256 | `937c69e807db97d1c662385426e1645e1acb17fefc71761aa1b4343385e288d8` |
| Forgejo (issuer) | `15.0.11+gitea-1.22.0` |
| `workflow` claim | `p8c-portal-forgejo-release.yml` |
| `workflow_ref` claim | `aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main` |
| fulcio-root DER sha256 | `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9` |
| fulcio-intermediate DER | `82ec9c20ba63190aaea044b66743fd26c23480bd84ff462623f61fd92f400b05` |
| rekor SPKI DER sha256 | `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10` |
| rekor logId.keyId | `BLaCqgvJHQ/DJhS4A/E6q8BP2sMYQNOeZkeU+bGXnhA=` |

## Диспозиция

Привязка выдачи к конкретному workflow **доказана возможной офлайн**: issuer
подписывает `workflow`/`workflow_ref`, контракт `forgejo-subject` и тест §44 требуют
их точное равенство (отказ при отсутствии/несовпадении/другом workflow). Реализация
custom identity provider Fulcio (Go-код) и выдача точного SAN — на sign-off'd
live-этапе; доверенный CT log key отсутствует. **NO-GO сохраняется** до полного
набора доказательств (п.4): CT key + реализация выдачи + разрешённый proof-run.
Отрицательное ревью #238 не переоткрыто, новая review-цепочка не открывалась.
