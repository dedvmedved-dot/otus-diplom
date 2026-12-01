# evidence index — P8C #332 r2 (2026-12-01, ветка `engineer/327-ct-initgate-rollback`, PR #328)

Раунд r2 по замечанию архитектора в задаче #332 (комментарий на `4bbb55c`): на `4bbb55c` шаг 2a
(`tr -d <set> | wc -c`) не отличает ошибку `tr` от нулевого остатка, поэтому отказ строился на
статусе последней команды конвейера. Исправлено: чтение, фильтрация и подсчёт — три отдельные
команды, статус каждой проверяется до awk, счёт валидируется как число; ошибка любой из них —
безусловный отказ с диагностикой. Добавлены офлайн fault-тесты `tr`/`wc` на **корректном** теле
плюс passthrough-близнецы, доказывающие, что отказ вызван сбоем, а не подменой PATH. Подробно —
`docs/p8/332-r2-rework.md`.

Замечание r1 (#331) остаётся закрытым этим же гейтом: отказ на недопустимых управляющих байтах
**во всём** документе `get-roots`, допустимые пробелы между токенами не сломаны, тесты закреплены
в закреплённом образе, нормализация входа не превращает недопустимые байты в допустимый ввод.

Всё получено офлайн на этой машине. В кластер в этом раунде **не обращались**; содержимое Secret не
читалось, сертификат не выпускался, подписи, публикации anchors и dispatch/deploy не было; мутаций
контура нет (ни `apply`, ни `patch`, ни `delete`, ни `rollout`). Живые read-only транскрипты #327
остаются в `evidence/P8/20261201T102122Z-327-ct-gate-rollback/` и не перезаписывались.

Новый каталог, а не правка r1: `evidence/P8/20261201T114906Z-332-r1-ct-gate-json-ctlbytes/` остаётся
записью предыдущего раунда (там гейт 18584 байт `e1806cc4c529d520…` с конвейерным сканом),
этот каталог — пакет, который предлагается к допуску сейчас (`limited-fulcio-patch.json`
`7a49dc1307ef176d…`, гейт 20364 байт `4bf0cb07396e4ad5…`).

## Артефакты и транскрипты

| файл | байт | sha256 |
|---|---|---|
| `01-render-and-derivation.txt` | 8990 | `0493cccf6740bc998cb7c3f353ae888307b0e1d45dc406e0b63c2e98770e0eb3` |
| `02-gate-and-rollback-tests.txt` | 50711 | `a19fc3ee02745c37c020f9d60dae84e32788d72315ed911351031cc53999efea` |
| `03-legacy-verifier-320.txt` | 2951 | `327a828554780d6e9e232fdeb10ea1256184dcb11942c106f1e0308156a25560` |
| `04-pinned-image-provenance.txt` | 2250 | `347c34cecbc096715b8d0eeb7e364e36bd08540878f366f98dd4fd32a3cddb3e` |
| `05-clean-clone-verify.txt` | 5091 | `e8c6a2e4b98ce928b7d1f65671d7294791513769ef1ba5d6a4f9103421929d83` |
| `06-negative-control-prefix-gate.txt` | 46096 | `739bbb75158a341c9b74d1ab0cfe5df4c98c854634246c92e2674ab7175b91b9` |
| `fulcio-config-cm.json` | 1600 | `ba6a4b84206c719081338c1993015ff1962208dbf1ff30ad36e458bc6233ce3c` |
| `fulcio-deployment.json` | 11917 | `2deefc9361c557048972bbe8ce684a5e85e1746aaad217f47afb05f7fc5eb9b7` |
| `trust-anchors-cm.json` | 7559 | `8c18a0eab270317dd5fec61dc8dd1ba8c76b9a213e34021a0f19b411cd59c9ed` |
| `limited-fulcio-patch.json` | 22802 | `7a49dc1307ef176d6aec9b6f91c803aac9db9e4b726994f17cf4973fc545c702` |
| `limited-fulcio-config-merge.json` | 515 | `e386bc64c002134b050c576d5221f5d56e650c0e7621396ff3fa600f7becf908` |
| `limited-ct-objects.yaml` | 9577 | `92066b4bc66645584ccda02441748cbb13d237f6acb1f25a4752eb8de53d870c` |
| `limited-package.provenance.json` | 838 | `2013a298ff72e782f51d7aa3b5cb28e8c356610dc7b0137cc6d8b8821ca4a1c5` |
| `scripts/ctlog-get-roots-gate.sh` | 20364 | `4bf0cb07396e4ad571e904abcd7f4b02f6d41f77d49e184275fd24e048c7d89d` |
| `scripts/pinned-image-applets.txt` | 3765 | `f59a89dc39deddcd291c08353497467090e5a2159319662f1d2808c566e59a71` |
| `scripts/sync_320a_gate.py` | 7005 | `7696c564d67c6f29a981ae80818dd15ce30446931103a1c1c36931d7cd94a74c` |
| `scripts/build_limited_package.py` | 21963 | `96051b17a117bff61d232a0d0639449ce2d25ccba704b69dd3772aee703760af` |
| `scripts/preflight_prestate.py` | 17163 | `b3f113a0b08a0df781c663adcfe797da2d3d6c7aa9991895a92023abf249be13` |
| `scripts/rollback_fulcio_ct.py` | 13044 | `b1de494ef7ef689d9fc2890b72ada1f51219bc13674ce8e194f808d07cf34e8f` |
| `scripts/test_package_327.py` | 45366 | `af79f3dbe65862560c1597a552bada55b3f6a44a4726f2f8f42d85ea0bf3dbd1` |
| `scripts/fake_kubectl.py` | 7507 | `55577e8dc20d93c098cb9fc4b5153478853b48280a8a67deab2087972a941a7e` |
| `scripts/verify_327_package.py` | 14530 | `5932061112fc2a322d28e48c8eca7bcbc78fc8b9293e3566d163d4ea968fc028` |
| `scripts/verify_evidence_index.py` | 3388 | `8ee338849abfd4066ca6581a4c7000d79feb725503e55ca4000c8b04ae75bf54` |
| `scripts/live_targeted_gets.sh` | 7723 | `166e0fe61e014678579f3379fbd8be93ec5cdc633c4d4c764fc040ee27a4925d` |

## Что чем воспроизводится

| доказательство | команда |
|---|---|
| `01-render-and-derivation.txt` | `python3 manifests/sigstore/ct-enable/build_limited_package.py --baseline …/values-baseline.yaml --patch-dir …/ct-enable --chart <scaffold-0.6.125> --out-dir <EV>`, затем то же с `--check-dir <EV>` (побайтная сверка трёх производных артефактов и provenance) |
| `02-gate-and-rollback-tests.txt` | `python3 manifests/sigstore/ct-enable/test_package_327.py --kit …/ct-enable --package-dir <EV> --pre-dir <EV> --pinned-rootfs /root/pinned-curlimages-curl-935d9100/rootfs`; блок `A4` — fault-тесты `tr`/`wc` на `/ok` |
| `03-legacy-verifier-320.txt` | `bash manifests/sigstore/ct-enable/verify_ct_enable.sh <scaffold-0.6.125>` |
| `04-pinned-image-provenance.txt` | `sha256sum /root/img-work/curl-pinned.tar`; сверка config/слоёв по их именам; `chroot <rootfs> /bin/busybox --list`; diff с `scripts/pinned-image-applets.txt`; множество команд гейта по инвентарю |
| `05-clean-clone-verify.txt` | `python3 manifests/sigstore/ct-enable/verify_327_package.py --evidence <EV> --pinned-rootfs <rootfs> --chart <scaffold>` в свежем клоне ветки (SHA в шапке файла) |
| `06-negative-control-prefix-gate.txt` | та же матрица с `--gate-file <гейт 4bbb55c>`: должна покраснеть, включая три A4-контроля (на прежнем гейте сбой `tr`/`wc` давал `CT-GATE: OK`) |
| `fulcio-*.json`, `trust-anchors-cm.json` | сохранённые объекты pre-state, байты `12-*`/`10` из #324 (не перезаписывались; те же sha256, что в индексах #327/#330/r1) |
| `limited-*` | производные от рендера `320a+320b` (`01`); `limited-ct-objects.yaml` и `limited-fulcio-config-merge.json` байт в байт те же, что в r1 — состав YAML не менялся, изменилось только тело init-контейнера в `limited-fulcio-patch.json` |
| `scripts/*` | копии инструментов комплекта на момент прогона; первоисточник — `manifests/sigstore/ct-enable/` |

Транскрипт `05` снят на коммите, в котором этого файла ещё нет, поэтому внутри него индекс считается
без строки `05`; коммит, добавляющий транскрипт, проверок не меняет — как в #327 (`08`), #330 (`05`)
и #332 r1 (`05`).

Chart: `sigstore/scaffold` 0.6.125, tree-sha256 `032783af9ea0cd88997149a3281d7344a2bfda549d895e9211a3d2d2c0d3e2a0`.
Образ гейта: `docker.io/curlimages/curl@sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40`
(amd64 manifest `sha256:43ebaa53d3806db6b1ce4353b6b26ae638ec1c167ee351524b05690f988bb20d`),
rootfs для chroot-прогона: `/root/pinned-curlimages-curl-935d9100/rootfs` (получение — `04`).
