# evidence index — P8C #331/#332 (2026-12-01, ветка `engineer/327-ct-initgate-rollback`, PR #328)

Реворк по замечанию #331 (решение архитектора `efd4769`, `docs/p8/331-architect-review.md`, задача #332):
отказ на недопустимых управляющих байтах **во всём** документе `get-roots`, не сломав допустимые пробелы
между токенами; тесты закреплены в закреплённом образе; проверено, что нормализация входа не превращает
недопустимые байты в допустимый ввод. Описание — `docs/p8/332-rework.md`.

Всё получено офлайн на этой машине. В кластер в этом раунде **не обращались**; содержимое Secret не
читалось, сертификат не выпускался, подписи, публикации anchors и dispatch/deploy не было; мутаций
контура нет (ни `apply`, ни `patch`, ни `delete`, ни `rollout`). Живые read-only транскрипты #327
остаются в `evidence/P8/20261201T102122Z-327-ct-gate-rollback/` и не перезаписывались.

Новый каталог, а не правка #330: `evidence/P8/20261201T110445Z-330-r1-ct-gate-rollback/` остаётся
записью того раунда (его `limited-fulcio-patch.json` `8b8e7cb7…` — прежний, 15076-байтный гейт),
этот каталог — пакет, который предлагается к допуску сейчас (`limited-fulcio-patch.json`
`fe10eece948cda14…`, гейт 18584 байт `e1806cc4c529d520…`).

## Артефакты и транскрипты

| файл | байт | sha256 |
|---|---|---|
| `01-render-and-derivation.txt` | 8993 | `7c82069ca844754b05220353a6a85dba47b110f3d3ad25d2d3befc1c6bd4d484` |
| `02-gate-and-rollback-tests.txt` | 46357 | `b8235dcd6f50c8b41319a9d0f723a420e2847a29507cea9d210b5a85cf81b3b9` |
| `03-legacy-verifier-320.txt` | 2948 | `6c33c55e75ba87950d43d9fe3b41398d0c8f7b3b8067c642355dfd24d8068c84` |
| `04-pinned-image-provenance.txt` | 2247 | `de4a646a66496ddacda50fd57ff626edc836fc1c472693378a9a41a65fb029b0` |
| `05-clean-clone-verify.txt` | 4789 | `901346287297698a7c38424dfd018b17550a10319385452c1d57e2acb32661a8` |
| `06-negative-control-prefix-gate.txt` | 14780 | `5c778404710f5d9f5b216ce0afc21df4106393af5f9c6a95a41cec657fa8e979` |
| `fulcio-config-cm.json` | 1600 | `ba6a4b84206c719081338c1993015ff1962208dbf1ff30ad36e458bc6233ce3c` |
| `fulcio-deployment.json` | 11917 | `2deefc9361c557048972bbe8ce684a5e85e1746aaad217f47afb05f7fc5eb9b7` |
| `trust-anchors-cm.json` | 7559 | `8c18a0eab270317dd5fec61dc8dd1ba8c76b9a213e34021a0f19b411cd59c9ed` |
| `limited-fulcio-patch.json` | 20966 | `fe10eece948cda1465b5aaae941058b2f599c936d24c93bf0ceb94e59e81ae42` |
| `limited-fulcio-config-merge.json` | 515 | `e386bc64c002134b050c576d5221f5d56e650c0e7621396ff3fa600f7becf908` |
| `limited-ct-objects.yaml` | 9577 | `92066b4bc66645584ccda02441748cbb13d237f6acb1f25a4752eb8de53d870c` |
| `limited-package.provenance.json` | 838 | `b145fe3fcd1f5a0972f4a11ede5c33b8ce6647ded9644ec5318c9d5e9804340e` |
| `scripts/ctlog-get-roots-gate.sh` | 18584 | `e1806cc4c529d5208f0d7021730def29706f6f9e80c23b1f5221b8f0d560e8de` |
| `scripts/pinned-image-applets.txt` | 3765 | `f59a89dc39deddcd291c08353497467090e5a2159319662f1d2808c566e59a71` |
| `scripts/sync_320a_gate.py` | 7005 | `7696c564d67c6f29a981ae80818dd15ce30446931103a1c1c36931d7cd94a74c` |
| `scripts/build_limited_package.py` | 21963 | `96051b17a117bff61d232a0d0639449ce2d25ccba704b69dd3772aee703760af` |
| `scripts/preflight_prestate.py` | 17163 | `b3f113a0b08a0df781c663adcfe797da2d3d6c7aa9991895a92023abf249be13` |
| `scripts/rollback_fulcio_ct.py` | 13044 | `b1de494ef7ef689d9fc2890b72ada1f51219bc13674ce8e194f808d07cf34e8f` |
| `scripts/test_package_327.py` | 36861 | `80165443b3a174b0309578f78ff7191e5afc8eb61e087bbe07d3d37a0e60bad2` |
| `scripts/fake_kubectl.py` | 7507 | `55577e8dc20d93c098cb9fc4b5153478853b48280a8a67deab2087972a941a7e` |
| `scripts/verify_327_package.py` | 13510 | `47752e0a80318a991012e83e55518f67cf091c3717a1f9c64c3a7e0a071acb4d` |
| `scripts/verify_evidence_index.py` | 3388 | `8ee338849abfd4066ca6581a4c7000d79feb725503e55ca4000c8b04ae75bf54` |
| `scripts/live_targeted_gets.sh` | 7723 | `166e0fe61e014678579f3379fbd8be93ec5cdc633c4d4c764fc040ee27a4925d` |

## Что чем воспроизводится

| доказательство | команда |
|---|---|
| `01-render-and-derivation.txt` | `python3 manifests/sigstore/ct-enable/build_limited_package.py --baseline …/values-baseline.yaml --patch-dir …/ct-enable --chart <scaffold-0.6.125> --out-dir <EV>`, затем то же с `--check-dir <EV>` (побайтная сверка трёх производных артефактов и provenance) |
| `02-gate-and-rollback-tests.txt` | `python3 manifests/sigstore/ct-enable/test_package_327.py --kit …/ct-enable --package-dir <EV> --pre-dir <EV> --pinned-rootfs /root/pinned-curlimages-curl-935d9100/rootfs` |
| `03-legacy-verifier-320.txt` | `bash manifests/sigstore/ct-enable/verify_ct_enable.sh <scaffold-0.6.125>` |
| `04-pinned-image-provenance.txt` | `sha256sum /root/img-work/curl-pinned.tar`; сверка config/слоёв по их именам; `chroot <rootfs> /bin/busybox --list`; diff с `scripts/pinned-image-applets.txt`; множество команд гейта по инвентарю |
| `05-clean-clone-verify.txt` | `python3 manifests/sigstore/ct-enable/verify_327_package.py --evidence <EV> --pinned-rootfs <rootfs> --chart <scaffold>` в свежем клоне ветки (SHA в шапке файла) |
| `06-negative-control-prefix-gate.txt` | та же матрица с `--gate-file <гейт до правки>`: должна покраснеть (иначе новые контроли ничего не доказывают) |
| `fulcio-*.json`, `trust-anchors-cm.json` | сохранённые объекты pre-state, байты `12-*`/`10` из #324 (не перезаписывались; те же sha256, что в индексах #327/#330) |
| `limited-*` | производные от рендера `320a+320b` (`01`); `limited-ct-objects.yaml` и `limited-fulcio-config-merge.json` байт в байт те же, что в #327/#330 — состав YAML не менялся, изменилось только тело init-контейнера в `limited-fulcio-patch.json` |
| `scripts/*` | копии инструментов комплекта на момент прогона; первоисточник — `manifests/sigstore/ct-enable/` |

Транскрипт `05` снят на коммите, в котором этого файла ещё нет, поэтому внутри него индекс считается
без строки `05`; коммит, добавляющий транскрипт, проверок не меняет — как в #327 (`08`) и #330 (`05`).

Chart: `sigstore/scaffold` 0.6.125, tree-sha256 `032783af9ea0cd88997149a3281d7344a2bfda549d895e9211a3d2d2c0d3e2a0`.
Образ гейта: `docker.io/curlimages/curl@sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40`
(amd64 manifest `sha256:43ebaa53d3806db6b1ce4353b6b26ae638ec1c167ee351524b05690f988bb20d`),
rootfs для chroot-прогона: `/root/pinned-curlimages-curl-935d9100/rootfs` (получение — `04`).
