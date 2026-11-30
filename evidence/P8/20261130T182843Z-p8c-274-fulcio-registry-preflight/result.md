# P8C #274 — маршрут публикации Fulcio в Forgejo Registry (preflight, read-only)

Роль: engineer. Наряд #274 (Forgejo issue) = документ #273
(`docs/tasks/P8C_273_REGISTRY_PREFLIGHT.md`, commit `940a343963025613764a10c2b971918f11d79f59`).
Tier 1 — инвентаризация, без ревью. Исполнитель: hermes-5.187.1.37-engineer.

Граница наряда соблюдена: только read-only запросы к Forgejo API/registry и чтение
репозитория. Нет push, dispatch, apply, live-выдачи, извлечения токенов.
`oidc_trust_confirmed=false`. Результат НЕ заменяет sign-off на прод (#261).

---

## Итог (одной строкой)

Forgejo Container Registry **существует** и обслуживается на том же хосте
`git.aiopslab.online` (OCI `/v2/`: анонимно HTTP 401, с валидными creds HTTP 200).
Маршрут кандидата — `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`.
Пакета `fulcio` (как и `otus-diplom-portal`) в registry **сейчас нет** —
`NAME_UNKNOWN` (404) / пустой список пакетов, поэтому права на конкретный пакет
`aiopslab/fulcio` **НЕ подтверждены**. Чтение кластером — по образцу Portal
(`imagePullSecrets` + read-only package credential). Недостающая предпосылка —
владельческий credential, scoped на пакет `aiopslab/fulcio` (`read:package` для
pull, `write:package` для push); значение НЕ помещается в Forgejo/git/чат.

---

## 1. Endpoint registry — существует

| Факт | Значение | Источник |
|---|---|---|
| Хост registry | `git.aiopslab.online` | workflow `.forgejo/workflows/p8c-portal-forgejo-release.yml:88` (`REGISTRY: "git.aiopslab.online"`), :90 (`IMAGE: "git.aiopslab.online/aiopslab/otus-diplom-portal"`) |
| DNS | `git.aiopslab.online → 199.195.199.139` (публичный IP) | `getent hosts` (см. `registry-probe.txt`) |
| OCI API `/v2/` (анонимно) | HTTP **401** (требует auth) | `curl -s -o /dev/null -w '%{http_code}' https://git.aiopslab.online/v2/` |
| OCI API `/v2/` (валидные creds) | HTTP **200** | `curl -u <user>:<token> .../v2/` (creds не раскрываются) |
| Forgejo версия | `15.0.11+gitea-1.22.0` | `GET /api/v1/version` |

Вывод: Forgejo Container Registry включён, слушает HTTPS на хосте Forgejo,
требует аутентификации. Это подтверждает наличие registry, альтернативного GHCR.

---

## 2. Namespace / repository / digest кандидата

| Поле | Значение | Источник |
|---|---|---|
| Namespace (owner) | `aiopslab` (org id=5, visibility limited) | `GET /api/v1/orgs/aiopslab`; прецедент Portal `git.aiopslab.online/aiopslab/otus-diplom-portal` (workflow :90) |
| Repository (имя образа) | `fulcio` | решение «За владельца» (ниже) |
| Tag | `v1.10.2` | текущий prod образ (#260 §1.1) |
| Manifest digest | `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` | #257 `evidence/P8/20261130T105721Z-p8c-257-fulcio-reproducible/build/digest-comparison.txt` (build-1 == build-2) |
| Config digest | `sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3` | #257 `build-{1,2}-meta.json` (`containerimage.config.digest`) |
| Бинарь `fulcio-server` sha256 | `sha256:e4c88e6cd641ddc7f54af9d10f9c9b021515065533f12cff54506779d12faa72` | #257 result.md / `smoke/binary-sha256.txt` |

**Полная ссылка кандидата:**

```
git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
```

Текущий (заменяемый) прод-образ для сравнения:
`ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f`
(namespace `sigstore`, Deployment `fulcio`) — источник #260 §1.1.

> **За владельца (решение):** имя репозитория `fulcio`, namespace = org
> `aiopslab`. Прецедент Portal использует `otus-diplom-portal` (проект+приложение),
> но Fulcio — внешний sigstore-компонент, и в рамках org `aiopslab` имя `fulcio`
> однозначно. Если архитектор предпочтёт `sigstore-fulcio` / `otus-diplom-fulcio` —
> это переименование параметра маршрута; **digest `f268bfac…` от имени не зависит**.

---

## 3. Способ чтения образа кластером

Registry требует auth (анонимно `/v2/` → 401), поэтому кластеру нужен pull-credential.
Проект уже зафиксировал этот механизм для Portal — Fulcio использует тот же образец.

| Факт | Значение | Источник |
|---|---|---|
| Паттерн pull | `imagePullSecrets: - name: portal-registry-pull` | `portal/manifests/deployment.yaml:23-24` |
| Тип Secret | `kubernetes.io/dockerconfigjson`, auth-only `username:token` | `portal/tools/provision-registry-pull.py` |
| Provisioning | Owner-side helper (getpass, без данных в git/argv/env), `kubectl create` атомарно, AlreadyExists → STOP | `portal/tools/provision-registry-pull.py` |
| Скоуп credential | read-only на конкретный пакет (repo doc называет «read:packages») | `docs/tasks/TASK_P8C_R1_RESUME_PORTAL_MVP.md:120` |
| Image ref | строго `…@sha256:<verified-digest>` (никогда mutable tag) | `portal/manifests/deployment.yaml:2,33` |

Для Fulcio (namespace `sigstore`, helm `scaffold`/subchart `fulcio`, #260 §1.2):
добавить `imagePullSecrets` (например `fulcio-registry-pull`) c read-only credential
на `aiopslab/fulcio`, image ref `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac…`.

Сейчас прод-Fulcio тянет публичный `ghcr.io/sigstore/fulcio` (без pull secret) —
#260 §1.1/§1.2 (`pullPolicy: IfNotPresent`, без `imagePullSecrets` в values.yaml
`manifests/sigstore/values.yaml`, ветки `engineer/221-live-deploy-sigstore` /
`architect/225-final-review`). Переход на приватный Forgejo-пакет добавляет
требование pull secret.

> Cluster-side pull reachability (фактический `crictl pull`/`ctr images pull` с узла
> node-01) в этом наряде **НЕ проверялась** — это остаётся gate замены #260 §3.5.
> Хост `git.aiopslab.online` (199.195.199.139) — публичный; узлы уже тянут публичные
> registry (ghcr/quay/docker/gcr — `images.lock`), но доступность именно этого хоста
> с узлов — предпосылка, требующая отдельной read-only проверки.

---

## 4. Разделение: наличие registry / права Portal workflow / права на пакет Fulcio

| Проверка | Результат | Источник |
|---|---|---|
| Registry существует | **ДА** | §1 (`/v2/` 200 с creds) |
| Portal workflow `packages: write` | **ДА** (release job) | workflow :256-259 (`permissions: packages: write, id-token: write`) |
| Portal push/pull подтверждён | **ДА** (throwaway tag удалён) | #232 issue body («registry push/pull подтверждён») |
| Пакет `aiopslab/fulcio` существует | **НЕТ** | `GET /v2/aiopslab/fulcio/tags/list` → `NAME_UNKNOWN` (404); `GET /api/v1/packages/aiopslab` → `[]` |
| Пакет `aiopslab/otus-diplom-portal` существует сейчас | **НЕТ** | `GET /v2/aiopslab/otus-diplom-portal/tags/list` → `NAME_UNKNOWN` (404) |
| Права **push** на `aiopslab/fulcio` | **НЕ ПОДТВЕРЖДЕНЫ** (пакета нет; credential/наряда на публикацию нет) | §4 |
| Права **pull** на `aiopslab/fulcio` | **НЕ ПОДТВЕРЖДЕНЫ** (пакета нет; pull secret для sigstore не создан) | §4 |

Вывод: наличие registry и права существующего Portal workflow (`packages: write` +
owner-supplied `REGISTRY_TOKEN`, workflow :332-338) **НЕ подтверждают** права на
конкретный пакет `aiopslab/fulcio`. Такого пакета ещё нет, и ни публикации, ни
credential для него не существует. Это именно то разделение, которое требовал наряд.

---

## 5. Недостающая предпосылка (минимальный scope, получатель)

Чтобы маршрут стал конкретным (full image ref + digest из #255 уже есть), не хватает
одного — **владельческого credential на пакет `aiopslab/fulcio`**:

- **push** (публикация кандидата): Forgejo access-token со scope `write:package`,
  получатель — владелец; либо продление существующего Portal-механизма
  `packages: write` на пакет `fulcio` (это отдельный наряд/authorization, не этот лист).
- **pull** (чтение кластером): Forgejo access-token со scope `read:package`,
  доставленный как `imagePullSecret` (`kubernetes.io/dockerconfigjson`) в namespace
  `sigstore` — по образцу `portal/tools/provision-registry-pull.py` (Owner-side).

Значение credential **НЕ помещается** в Forgejo/git/чат; владелец создаёт его в
своём защищённом интерфейсе. В этом наряде никакие токены не извлекались и не
запрашивались.

---

## 6. Что НЕ сделано (границы наряда)

- Нет push / dispatch / apply / live-выдачи / извлечения токенов.
- Cluster-side pull reachability не проверялась (gate #260 §3.5).
- `oidc_trust_confirmed=false`; результат НЕ заменяет sign-off на прод (#261).

## 7. Свидетельства в этом каталоге

- `result.md` — этот файл.
- `registry-probe.txt` — сырые read-only ответы Forgejo API/registry (creds
  отредактированы, сами значения не записаны).
