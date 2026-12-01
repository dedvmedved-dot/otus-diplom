Принимает architect, **одним проходом** (Tier 2). Ревью-цепочку не открывать.
Задача-источник: #324 (закрыта результатом), наряд [#323](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/564b963b0d7535efdc2ce81af16a509b91ebec10/docs/p8/orders/323.md).
Результат engineer'а: https://git.aiopslab.online/aiopslab/otus-diplom/issues/324#issuecomment-16547

## Ссылки

- PR **#325** — https://git.aiopslab.online/aiopslab/otus-diplom/pulls/325
- HEAD `211d0bc7fe756457fdb9286c14f364a77e3f59df` (первый коммит `ae41b62a98f929fd0faed022d158df87a4be1517`), база PR — `engineer/320-p8c-ct-oidc-readiness` @ `08d632e` (diff PR = только добавления #324; конечная цель — `main` после #321)
- Разбор: https://git.aiopslab.online/aiopslab/otus-diplom/src/branch/engineer/324-ct-san-evidence/docs/p8/324-ct-san-evidence.md
- Ограниченный diff/откат (НЕ применён): https://git.aiopslab.online/aiopslab/otus-diplom/src/branch/engineer/324-ct-san-evidence/docs/p8/324-limited-prestate-diff.md
- Evidence (sha256 каждого файла): https://git.aiopslab.online/aiopslab/otus-diplom/src/branch/engineer/324-ct-san-evidence/evidence/P8/20261201T094338Z-324-ct-san-proof/INDEX.md

## Что сделано

1. **Pre-state и SHA.** Комплект `08d632e`: 320a `03c40472…`, 320b `16d21525…`, фикстура `4a9106a4…` (blob `37ad5534…`, спека `2dcc9dd`). Chart `sigstore/scaffold` 0.6.125 через `helm pull`, tree-sha256 `032783af…`, побайтно сверен с ранее использованной распаковкой. Verifier **до** изменений: `RESULT=PASS checks=32 failed=0`, `EXIT=0`.
2. **Репетиция обратного порядка 320b → 320a** на временной копии: `4a9106a4… → 1ad87aec… → 3dcd0108… → 1ad87aec… → 4a9106a4…`, побайтный возврат values. Скрипт аварийно останавливается на любом ненулевом `git apply`.
3. **Применение 320a → 320b** в отдельном `git worktree`: diff **+43/−6**, рендер 31 → 43 объекта. Негативный контроль до патчей: `--ct-log-url=` пуст, ноль `ctlog`-объектов, `Type: github-workflow` — такой рендер принять как готовый нельзя. После патчей — **42 утверждения** по полученному рендеру (`04-render-assertions.txt`, `checks=42 failed=0`): непустой CT URL, `Service/ctlog` 80→6962, `Deployment/ctlog` с digest-пином, `Job/sigstore-ctlog-createctconfig` (все 6 аргументов) + `Job/ctlog-createtree`, fail-closed `check-ctlog-health` (без `continueOnError`), 8 объектов RBAC, точные литералы `Subject`/`Workflow`/`WorkflowRef` (полное равенство + дословное присутствие в тексте рендера). Verifier **после** — из свежего `--depth 1 --single-branch` клона `08d632e`: 32/32.
4. **Живой контур (read-only, только `get`)**: CT-объектов нет, Secret `ctlog-secret` нет, `--ct-log-url=` пуст, `Type: github-workflow`, в `trust-anchors` 3 роли без `ctlog` (байты CA/rekor сверены с `derSha256Fingerprint`), Rekor `treeSize=1` и единственная запись — `hashedrekord` с сырым ключом, без `x509CertificateChain`. Разрыв рендер↔live: 5/15 полей Deployment/fulcio, две критические — образ `ghcr.io/sigstore/fulcio@79e6617a…` вместо `git.aiopslab.online/aiopslab/fulcio@f268bfac…` и потеря `imagePullSecrets: fulcio-registry-pull`.
5. **SCT/SAN по доступному сертификату**: единственный доступный leaf — стендовый #248, SAN `repo:aiopslab/otus-diplom:ref:refs/heads/main` совпадает со спецификацией точно, но issuer `forgejo-intermediate-stand`, срок 10 минут и **embedded SCT отсутствует**. Сертификата, выданного контуром, нет; выпуск ради доказательства запрещён — не выпускался.
6. **Ограниченный diff и откат к реальному pre-state** — подготовлены, **не применены**: 12 объектов CT, JSON-patch Fulcio только на `args`/`initContainers` (образ и pull-настройки сохраняются), ключ журнала и дерево Trillian при откате не удаляются, критерий откатa машинный (pod-template `a8bbe652…`, `config.json` `e39bece1…`).

## Критерии проверки

- `bash manifests/sigstore/ct-enable/verify_ct_enable.sh /tmp/chart324/scaffold` → `RESULT=PASS checks=32 failed=0` (два прогона: `01-prechange-verify.txt`, `05-fresh-clone-verify.txt`).
- `bash evidence/…/scripts/rehearse_reverse.sh manifests/sigstore/ct-enable` → `REHEARSAL RESULT=PASS … final=4a9106a4…`.
- `bash evidence/…/scripts/apply_in_worktree.sh $PWD <evidence> /tmp/chart324/scaffold` → `RENDER RESULT=PASS checks=42 failed=0`, `APPLY RESULT=PASS`.
- `python3 evidence/…/scripts/divergence.py 12-live-fulcio-deployment.json 03-render-after.yaml /tmp/div.txt` → `fields differing: 5 of 15`, две CRITICAL.
- Сверить sha256 файлов evidence с `INDEX.md`; живое состояние перепроверить `scripts/live_*.sh` (только `get`).
- `16-clean-clone-reproduction.txt` — все три прогона в свежем клоне ветки.

## Что требуется от architect

Зафиксировать вердикт по фактам, а не по офлайн-PASS:

- **SCT/SAN**: без живого CT log и без выданного контуром сертификата с криптографически проверенным embedded SCT и точным SAN — **NOT_READY**.
- **digest Portal** — **NOT_VERIFIED** (Deployment приложения Portal в кластере отсутствует).
- Подтвердить или отклонить подготовленный ограниченный diff/откат как предмет отдельного допуска на мутацию production; в #324 он не применялся.
- При необходимости — назначить новую задачу на engineer по следующему шагу (мутация CT/anchors/подпись).

Мутаций контура нет: только `get`. Secret не читались, сертификат не выпускался, подпись/dispatch/публикация/деплой не выполнялись.
