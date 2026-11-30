# 43 — Конфигурация выдачи Fulcio (P8C #242, п.2)

Роль: engineer. Подготовка конфигурации выдачи Fulcio, привязанной к подтверждённым
claims конкретного репозитория/workflow/ref/audience. Реализация выдачи — на
live-этапе (мутация контура, sign-off).

## Требуемые литералы выдачи

| Claim / параметр | Значение | Источник |
|---|---|---|
| `iss` (issuer) | `https://git.aiopslab.online/api/actions` | source `routers/api/actions/id_token.go` + `/.well-known/openid-configuration` |
| `aud` (audience) | `sigstore` | cosign `--oidc-client-id` default; решение владельца #162 comment 12512 |
| SAN сертификата | `repo:aiopslab/otus-diplom:ref:refs/heads/main` | решение владельца #162 comment 12512 (буквальный `sub`) |

## Несовместимость штатного `github-workflow`

`manifests/sigstore/fulcio-config.yaml` (ветка #222) зафиксировал по исходному коду
Fulcio v1.10.2 (`pkg/identity/github/principal.go`): provider `github-workflow`
кладёт `sub` в custom extension, а SAN строит как `https://github.com/<job_workflow_ref>`,
и ТРЕБУЕТ GitHub-специфичные claims, которых у Forgejo Actions OIDC-токена нет
(`sub = repo:{owner}/{repo}:ref:{ref}`). Значит, штатный `github-workflow` НЕ выдаёт
требуемый буквальный SAN.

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
`fulcio-config.yaml`; реализация — Go-код Fulcio, вне этого PR):

1. Валидировать `iss` == `IssuerURL` (точное равенство) и `aud` == `ClientID`
   (точное равенство), токен подписан по JWKS issuer'а.
2. Извлекать `sub` и выдавать SAN сертификата == `sub` ==
   `repo:aiopslab/otus-diplom:ref:refs/heads/main` (буквально, без regex, без
   диагностической ветки, без конструирования URI).
3. Отклонять ЛЮБОЙ иной `sub`/workflow/ref/issuer (fail-closed). Не принимать любой
   SAN из запроса.

Точное имя `Type` и способ кодирования SAN (URI/otherName) сверяются с фактическим
исходным кодом Fulcio v1.10.2 при реализации и оформляются отдельным tools-изменением
гейта; до этого выдача приватного Fulcio для требуемого SAN НЕ выполняется
(`oidc_trust_confirmed` остаётся `false`, гейт fail-closed).

## Связь с verifier (уже закреплено)

Verify-сторона (гейт #179) уже проверяет `--certificate-identity
repo:aiopslab/otus-diplom:ref:refs/heads/main` и `--certificate-oidc-issuer
https://git.aiopslab.online/api/actions` точным равенством (§42/§44). Выдача обязана
производить сертификат, который этот verify-контроль примет; иначе proof-run
откажет на верификации, а не на выдаче.

## Вердикт п.2 (частично)

Конфигурация выдачи подготовлена как схема + контракт. Реализация custom identity
provider Fulcio и его связка с гейтом — на live-этапе после sign-off.
