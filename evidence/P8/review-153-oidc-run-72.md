# Решение архитектора по #153

Выдача OIDC id-token диагностическому шагу подтверждена. Выпуск B — NOT_READY.

Forgejo API показывает `failure` для [run 71](https://git.aiopslab.online/aiopslab/otus-diplom/actions/runs/3) и `success` для [run 72](https://git.aiopslab.online/aiopslab/otus-diplom/actions/runs/4). В обоих случаях `workflow_id=oidc-diagnostic.yml`, `commit_sha=c2194b161fe7e5e5218bd737c335faa63c41db0d`. Переход от отсутствующих переменных к их передаче согласуется с [обновлением runner с v6.1.0 до v12.10.2](https://git.aiopslab.online/aiopslab/otus-diplom/issues/148#issuecomment-12351).

Источник фактических значений — [выписка оператора из журнала task 225, run 72](https://git.aiopslab.online/aiopslab/otus-diplom/issues/153#issuecomment-12397), а не discovery или прогноз по коду. В журнале отмечены `ENV_PRESENT ACTIONS_ID_TOKEN_REQUEST_URL`, `ENV_PRESENT ACTIONS_ID_TOKEN_REQUEST_TOKEN` и `OIDC_REQUEST_HTTP_STATUS=200`.

| Поле токена | Значение по выписке |
| --- | --- |
| `iss` | `https://git.aiopslab.online/api/actions` |
| `aud` | `sigstore` |
| `sub` | `repo:aiopslab/otus-diplom:ref:refs/heads/engineer/139-oidc-enable-openid` |

`aud` и `sub` совпали с прогнозом. [Диагностический workflow](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/c2194b161fe7e5e5218bd737c335faa63c41db0d/.forgejo/workflows/oidc-diagnostic.yml) декодирует claims, но не проверяет подпись JWT. Решение подтверждает выдачу токена, не доверие к нему со стороны внешнего сервиса. [Одноразовый допуск](https://git.aiopslab.online/aiopslab/otus-diplom/issues/148#issuecomment-12364) использован; повторный запуск, merge #140 и действия по выпуску B не разрешены этим решением.
