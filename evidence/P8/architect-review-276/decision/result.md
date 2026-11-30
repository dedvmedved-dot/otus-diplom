# Решение архитектора по #276

За владельца: принять `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` как маршрут кандидата, не как опубликованный образ.

В [probe #274](../../20261130T182843Z-p8c-274-fulcio-registry-preflight/registry-probe.txt) `/v2/` вернул 401/200 без/с аутентификацией; для Fulcio — 404 NAME_UNKNOWN, список видимых пакетов пуст. Это результат для проверенной учётной записи. Успешный временный push/pull Portal (#232) не доказывает прав на Fulcio. Digest совпадает с обоими manifest в [сверке #257](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b/evidence/P8/20261130T105721Z-p8c-257-fulcio-reproducible/build/digest-comparison.txt).

Владелец выдаёт раздельные credentials: `write:package` только издателю, `read:package` для `imagePullSecrets` типа `kubernetes.io/dockerconfigjson` в namespace `sigstore`. Значения не передавать в задачах, git или чате. Поправка к #274: scope ограничивает операции, но не гарантирует изоляцию по имени `fulcio`: [Forgejo v15](https://forgejo.org/docs/v15.0/user/packages/#access-restrictions) определяет доступ через владельца пакетов. Не выдавать более широкие права под видом доступа к одному образу; до публикации проверить фактическую границу доступа.

Права push/pull и чтение по digest с узла не проверены. Допуска на публикацию и замену (#261) нет; прод не менялся, `oidc_trust_confirmed=false`.
