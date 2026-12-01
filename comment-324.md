## P8C #324 — комплект 320a/320b применён вне production; доказательства CT/SCT и SAN

Наряд [#323](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/564b963b0d7535efdc2ce81af16a509b91ebec10/docs/p8/orders/323.md). Production не мутировался: только `get`, ни одного `apply/patch/delete/rollout`. Полный исторический рендер не применялся и не откатывался; Secret не читались; anchors и verifier не менялись; подпись/dispatch/публикация/деплой не выполнялись; сертификат не выпускался.

Работа: PR **#325** — https://git.aiopslab.online/aiopslab/otus-diplom/pulls/325
HEAD `58ec0b7a8ab400e6cbc30e07240f85025539b392` (первый коммит `ae41b62a98f929fd0faed022d158df87a4be1517`), база — ветка комплекта `engineer/320-p8c-ct-oidc-readiness` @ `08d632e`, поэтому diff PR — только добавления #324. Конечная цель — `main` после #321.
Разбор: [`docs/p8/324-ct-san-evidence.md`](https://git.aiopslab.online/aiopslab/otus-diplom/src/branch/engineer/324-ct-san-evidence/docs/p8/324-ct-san-evidence.md)
Ограниченный diff/откат (НЕ применён): [`docs/p8/324-limited-prestate-diff.md`](https://git.aiopslab.online/aiopslab/otus-diplom/src/branch/engineer/324-ct-san-evidence/docs/p8/324-limited-prestate-diff.md)
Evidence: [`evidence/P8/20261201T094338Z-324-ct-san-proof/`](https://git.aiopslab.online/aiopslab/otus-diplom/src/branch/engineer/324-ct-san-evidence/evidence/P8/20261201T094338Z-324-ct-san-proof/INDEX.md) — `INDEX.md` содержит sha256 каждого файла.

### 1. Исходные SHA и pre-state

| Что | Значение |
|---|---|
| комплект | `08d632e9f2e647fcaab94767248ec9120eb67769` (PR #321 open, base `4a4336a`); 320a `03c40472…`, 320b `16d21525…`, фикстура `4a9106a4…` blob `37ad5534…` (спека `2dcc9dd`) |
| chart | `sigstore/scaffold` **0.6.125**, `helm pull`, tree-sha256 `032783af…`; побайтно совпал с ранее использованной распаковкой |
| verifier ДО изменений | `RESULT=PASS checks=32 failed=0`, `EXIT=0` |
| live pre-state | `Deployment/fulcio` rev `2`, pod-template `a8bbe652…`, образ `git.aiopslab.online/aiopslab/fulcio@f268bfac…`, `imagePullSecrets: fulcio-registry-pull`, `--ct-log-url=` пуст, `initContainers: []`, `config.json` `e39bece1…`, anchors 5 ключей, CT-объектов и `ctlog-secret` нет, Rekor `treeID 2285622714593126149`, `treeSize 1` |

### 2. Репетиция обратного порядка 320b → 320a

`4a9106a4… → (320a) 1ad87aec… → (320b) 3dcd0108… → (−320b) 1ad87aec… → (−320a) 4a9106a4…` — **побайтный** возврат, расхождения нет. Первая версия скрипта давала ложный PASS после ошибки пути; исправлена так, чтобы любой ненулевой `git apply` аварийно останавливал репетицию.

### 3. Применение 320a → 320b в отдельном worktree

- негативный контроль до патчей: `--ct-log-url=` **пуст**, `ctlog`-объектов **0**, `Type: github-workflow` → такой рендер как готовый принять нельзя;
- 320a — чисто; 320b — `Hunk #1 succeeded at 72 (offset 12 lines)`, чисто; diff **+43/−6**, изменён только `manifests/sigstore/values.yaml`;
- рендер: 31 → **43** объекта;
- **40 независимых утверждений по полученному рендеру** (`04-render-assertions.txt`, `RENDER RESULT=PASS checks=40 failed=0`): `--ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding` ровно один и пустого нет; `Service/ctlog` 80→6962; `Deployment/ctlog` `ct_server:v0.7.40@sha256:b3f5962d…` с `--log_config=/ctfe-keys/config` и ключом из Secret `ctlog-secret`; `Job/sigstore-ctlog-createctconfig` (5 аргументов, `--log-prefix` = путь CT URL) и `Job/ctlog-createtree`; fail-closed `check-ctlog-health` (`until curl … get-roots`, digest-пин, без `continueOnError`); 8 объектов RBAC; `Type/Subject/Workflow/WorkflowRef` — полное равенство спецификации **и** дословное присутствие в тексте рендера;
- verifier **после** из свежего `--depth 1 --single-branch` клона `08d632e`: `RESULT=PASS checks=32 failed=0`. Оба прогона — 32/32;
- всё повторено из чистого клона самой ветки: verifier 32/32, репетиция PASS, apply+40/40 PASS (`16-clean-clone-reproduction.txt`).

### 4. Сверка с живым контуром (read-only)

| Свойство | Факт |
|---|---|
| CT log | **нет** ни одного workload/Service/CM/Role; Secret `ctlog-secret` отсутствует |
| Fulcio → CT | `--ct-log-url=` пусто, rev 2, `initContainers: []` |
| SAN-конфигурация | `Type: github-workflow`, пинов нет |
| CT в anchors | **нет**: роли только `fulcio-root`, `fulcio-intermediate`, `rekor`; вхождений `ctlog/ctfe/sct` в `trust-anchors` — 0; байты CA/rekor совпадают с `derSha256Fingerprint` манифеста |
| доступный сертификат | **нет**: Rekor `treeSize=1`, единственная запись — `hashedrekord` с сырым ключом (178 байт SPKI, `logID 04b682aa…` = отпечаток якоря rekor), `x509CertificateChain` отсутствует |
| Portal digest | **NOT_VERIFIED**: в ns `portal` только CNPG `portal-db-1..3`, Deployment приложения Portal нет нигде |
| разрыв рендер↔live | 5/15 полей: **CRITICAL** образ (`ghcr.io/sigstore/fulcio@79e6617a…` вместо `…/aiopslab/fulcio@f268bfac…`) и **CRITICAL** потеря `imagePullSecrets: fulcio-registry-pull`; `strategy` — дрейф; `args` и `initContainers` — целевые |

### 5. SCT и фактический SAN по уже доступному сертификату

Единственный доступный leaf — стендовый #248 (`11-stand-issued-leaf.pem`, DER sha256 `0b3cd8a5…`): SAN `othername 1.3.6.1.4.1.57264.1.7 = repo:aiopslab/otus-diplom:ref:refs/heads/main` — **точное совпадение со спецификацией** (провайдер ставит нужный SAN), но issuer `CN=forgejo-intermediate-stand`, срок 10 минут 2026-11-30 и **embedded SCT отсутствует** (нет OID `1.3.6.1.4.1.11129.2.4.2`). Сертификата, выданного контуром, не существует; выпускать его ради доказательства наряд запрещает — не выпускался.

**Различение конфигурации и доказанной выдачи:** конфигурация доказана офлайн (рендер и 32/32 verifier), выдача — нет. Офлайн-PASS не является доказательством SCT/SAN в контуре.

### 6. Ограниченный diff/откат к реальному pre-state — подготовлен, НЕ применён

`docs/p8/324-limited-prestate-diff.md`: 12 объектов CT (`14-limited-ct-objects.yaml`, без `sigstore-rekor-createtree` — он уже есть), JSON-patch Fulcio только на `args`/`initContainers` (`15-limited-fulcio-patch.json`) — образ и pull-настройки сохраняются; ключ журнала и дерево Trillian создаются Job'ами внутри кластера и при откате **не удаляются**; публикация якоря `ctlog` и правка verifier/tools-пинов — отдельные допуски. Критерий откатa машинный: pod-template снова `a8bbe652…`, `config.json` снова `e39bece1…`, `grep -i ctlog` пуст, anchors — те же 5 ключей с теми же sha256.

### За владельца:

1. База diff'а — принятая спецификация `2dcc9dd` (на `main` `manifests/sigstore/**` нет): фикстура, не второй источник истины.
2. Доказательства — на ветке `engineer/324-ct-san-evidence`, PR базой на ветку комплекта: architect видит только добавления #324, а не весь #321.
3. Chart — `helm pull` 0.6.125 со сверкой tree-sha256: внешний артефакт не должен быть непроверяемым.
4. Побайтный возврат фиксируется sha256, а не «на глаз»; при расхождении — стоп.
5. Для SCT/SAN взят стендовый leaf #248, потому что сертификата контура нет, а выпуск ради доказательства запрещён.
6. Разрыв с live зафиксирован фактом (5/15), но не устранялся — только подготовленный ограниченный diff и откат.
7. Secret-блоки в сохранённых рендерах заменены на `<redacted>`; хеш рендера не используется как пин (он не воспроизводим из-за случайных Secret-payload'ов) — пинами служат sha256 патчей, фикстуры, chart-tree и артефактов `INDEX.md`.
8. Tier 2, один проход ревью: изменения — документы, evidence и неприменённый diff.

### Что остаётся architect'у

**NOT_READY** по SCT/SAN и **NOT_VERIFIED** по digest Portal остаются в силе: живого CT log нет, ключа журнала нет, сертификата с проверяемым embedded SCT и точным SAN контуром не выдавалось. Вердикт о готовности фиксирует architect по фактам. Ревью — отдельной задачей на `hermes-5.187.1.37-a-arch`, одним проходом.

Наряд закрываю результатом.
