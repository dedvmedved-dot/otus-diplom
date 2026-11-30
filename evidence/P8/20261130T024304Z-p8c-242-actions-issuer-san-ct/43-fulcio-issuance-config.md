# 43 — Конфигурация выдачи Fulcio + привязка к конкретному workflow (P8C #242 п.2, rework #245)

Роль: engineer. Исправление §43/§44 по решению архитектора #244
(`docs/architecture/244-offline-review.md`, commit `38916a77…`): привязка выдачи
к конкретному workflow должна опираться на независимо проверяемый подписанный
признак workflow, а не только на iss/aud/sub. Реализация выдачи — на live-этапе
(мутация контура, sign-off); этот файл фиксирует источник признака и контракт.

## Результат проверки закреплённого источника issuer (rework #245)

Issuer развёрнут: Forgejo **`15.0.11+gitea-1.22.0`** (`GET /api/v1/version`).
Discovery `GET /api/actions/.well-known/openid-configuration` публикует
`claims_supported`:

```
sub, aud, exp, iat, iss, nbf,
actor, base_ref, event_name, head_ref, ref, ref_protected, ref_type,
repository, repository_owner, run_attempt, run_id, run_number, sha,
workflow, workflow_ref
```

Список custom-claims побайтно совпадает с полями `IDTokenCustomClaims` в
закреплённом исходнике issuer (tag `v15.0.11`):

| Файл (tag `v15.0.11`) | Что фиксирует |
|---|---|
| `routers/api/actions/oidc.go` | `claims_supported` строится reflect'ом по JSON-тегам `IDTokenCustomClaims` |
| `services/actions/auth.go` | `IDTokenCustomClaims`: `Workflow json:"workflow"`, `WorkflowRef json:"workflow_ref"`; `generateOIDCExtra` копирует их из git-context; `generateOIDCSub` → `repo:{repository}:ref:{ref}` (не-PR) |
| `services/actions/context.go` | `workflow` = `run.WorkflowID`; `workflow_ref` = `fmt.Sprintf("%s/%s/%s/%s@%s", owner, repo, WorkflowDirectory, WorkflowID, ref)` |
| `models/actions/run.go` | `WorkflowID` = имя файла workflow; `WorkflowDirectory` default `.forgejo/workflows` |

**Вывод: признак workflow ПОДПИСАН и присутствует в id_token.** `generateIDToken`
(`routers/api/actions/id_token.go`) маршалит `IDTokenCustomClaims` в JWT-claims и
подписывает RS256 ключом issuer'а; значит `workflow` и `workflow_ref` — часть
подписанного токена, а не заголовок запроса и не discovery-декларация.

Точные значения для этого workflow (workflow-файл
`.forgejo/workflows/p8c-portal-forgejo-release.yml`, ref `refs/heads/main`):

| Claim | Точный литерал | Как получено |
|---|---|---|
| `workflow` | `p8c-portal-forgejo-release.yml` | `run.WorkflowID` = имя файла (НЕ поле `name:` — то `p8c-portal-forgejo-release` без расширения) |
| `workflow_ref` | `aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main` | `{owner}/{repo}/{dir}/{file}@{ref}` |

`workflow_ref` различает workflow при одинаковом `repo/ref`: два разных файла
`.forgejo/workflows/*.yml` дают разные `workflow_ref` при том же `sub`
(`repo:aiopslab/otus-diplom:ref:refs/heads/main`). Это ровно тот признак,
которого не хватало §43/§44.

## Требуемые литералы выдачи (rework #245)

| Claim / параметр | Значение | Источник |
|---|---|---|
| `iss` (issuer) | `https://git.aiopslab.online/api/actions` | source `routers/api/actions/id_token.go` + discovery |
| `aud` (audience) | `sigstore` | cosign `--oidc-client-id` default; решение владельца #162 comment 12512 |
| `sub` → SAN сертификата | `repo:aiopslab/otus-diplom:ref:refs/heads/main` | решение владельца #162 comment 12512 (буквальный `sub`) |
| `workflow` | `p8c-portal-forgejo-release.yml` | source `services/actions/context.go` (`run.WorkflowID`) |
| `workflow_ref` | `aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main` | source `services/actions/context.go` |

## Несовместимость штатного `github-workflow`

`manifests/sigstore/fulcio-config.yaml` (ветка #222) зафиксировал по исходному коду
Fulcio v1.10.2 (`pkg/identity/github/principal.go`): provider `github-workflow`
кладёт `sub` в custom extension, а SAN строит как `https://github.com/<job_workflow_ref>`,
и ТРЕБУЕТ GitHub-специфичные claims, которых у Forgejo Actions OIDC-токена нет
(`sub = repo:{owner}/{repo}:ref:{ref}`). Значит, штатный `github-workflow` НЕ выдаёт
требуемый буквальный SAN и НЕ понимает Forgejo-claims.

## Подготавливаемая конфигурация выдачи (схема)

Fulcio `config.json` (монтируется как `fulcio-server-config`):

```json
{
  "OIDCIssuers": {
    "https://git.aiopslab.online/api/actions": {
      "IssuerURL": "https://git.aiopslab.online/api/actions",
      "ClientID": "sigstore",
      "Type": "forgejo-subject"
    }
  }
}
```

Контракт провайдера `forgejo-subject` (custom identity provider Fulcio, опция 1 из
`fulcio-config.yaml`; реализация — Go-код Fulcio, вне этого PR) — rework #245
добавляет пункты 3–4 (привязка workflow):

1. Валидировать `iss` == `IssuerURL` (точное равенство) и `aud` == `ClientID`
   (точное равенство), токен подписан по JWKS issuer'а.
2. Извлекать `sub` и выдавать SAN сертификата == `sub` ==
   `repo:aiopslab/otus-diplom:ref:refs/heads/main` (буквально, без regex, без
   диагностической ветки, без конструирования URI). SAN НЕ расширяется.
3. **Привязка workflow (rework #245):** извлекать подписанные claims `workflow` и
   `workflow_ref` из id_token и проверять их точным равенством:
   - `workflow` == `p8c-portal-forgejo-release.yml`;
   - `workflow_ref` == `aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main`.
   Отсутствие ЛЮБОГО из claims (ключ отсутствует или пуст) или несовпадение —
   ОТКАЗ в выдаче. Это отклоняет другой workflow при тех же
   `iss/aud/sub/repo/ref`.
4. **Не доверять пути из запроса:** `workflow`/`workflow_ref` берутся ТОЛЬКО из
   подписанного id_token, никогда из заголовков/query/Custom extension запроса
   к Fulcio. Отклонять ЛЮБОЙ иной `sub`/workflow/ref/issuer (fail-closed). Не
   принимать любой SAN из запроса.

Точное имя `Type` и способ кодирования SAN (URI/otherName) сверяются с фактическим
исходным кодом Fulcio v1.10.2 при реализации и оформляются отдельным tools-изменением
гейта; до этого выдача приватного Fulcio для требуемого SAN НЕ выполняется
(`oidc_trust_confirmed` остаётся `false`, гейт fail-closed).

## Связь с verifier (уже закреплено)

Verify-сторона (гейт #179) уже проверяет `--certificate-identity
repo:aiopslab/otus-diplom:ref:refs/heads/main` и `--certificate-oidc-issuer
https://git.aiopslab.online/api/actions` точным равенством (§42/§44), а SLSA-provenance
связывается с workflow через `workflow_sha`/`workflow_file` в `check_verified_statement`.
Привязка `workflow`/`workflow_ref` из id_token — это сторона ВЫДАЧИ (Fulcio), она
дополняет (не заменяет) verifier-контроль: выдача обязана производить сертификат,
который verify-контроль примет, и только для закреплённого workflow.

## Вердикт п.2 (rework #245)

Привязка выдачи к конкретному workflow **доказана возможной офлайн**: issuer
подписывает `workflow`/`workflow_ref`, и контракт `forgejo-subject` теперь требует их
точное равенство (отказ при отсутствии/несовпадении) в дополнение к iss/aud/sub.
Реализация custom identity provider Fulcio и его связка с гейтом — на live-этапе
после sign-off; до этого выдача остаётся запрещена (`oidc_trust_confirmed=false`).
