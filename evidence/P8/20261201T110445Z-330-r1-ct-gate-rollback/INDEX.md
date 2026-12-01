# evidence index — P8C #330 (2026-12-01, ветка `engineer/327-ct-initgate-rollback`, реворк PR #328)

Реворк пакета #327 по двум замечаниям ревью #329 (`docs/p8/329-architect-review.md`, решение `7c79d72`):
структура `get-roots` и точная область отката. Описание — `docs/p8/330-rework.md`.

Всё получено офлайн на этой машине и на node-01. Живые обращения в кластер в этом раунде **не выполнялись**
(наряд: «только офлайн»); живые read-only транскрипты #327 остаются в
`evidence/P8/20261201T102122Z-327-ct-gate-rollback/` (`01-live-targeted-gets.txt` `f57e73bf…`,
`06-preflight-live.txt` `f4a1563a…`) и не перезаписывались. Содержимое Secret не читалось,
сертификат не выпускался, подписи, публикации anchors и dispatch/deploy не было; мутаций контура нет
(ни `apply`, ни `patch`, ни `delete`, ни `rollout`).

Новый каталог, а не правка #327: `evidence/P8/20261201T102122Z-327-ct-gate-rollback/` остаётся записью
того раунда (его `limited-fulcio-patch.json` `8433588…` — прежний гейт), этот каталог — пакет,
который предлагается к допуску сейчас.

## Артефакты и транскрипты

| файл | байт | sha256 |
|---|---|---|
| `01-render-and-derivation.txt` | 5038 | `667b8a6709d4ab3191d6ed9f3a36457cfefed860f424d466c2e2d8b38c3b29aa` |
| `02-gate-and-rollback-tests.txt` | 24687 | `698091e6839ffd112cc2dffcc7989acd50bc81f3dd3d0fbb8ea7285accd6a2d9` |
| `03-legacy-verifier-320.txt` | 1376 | `68b5f510a5bc5143eab55fcb4a8eb344581ebc72f72528d6c8cc5f6dc3a18626` |
| `04-pinned-image-provenance.txt` | 2619 | `3739022cc6d630425eeb707fc37eed45b6fea1d106103bdeaebce5f2858d157d` |
| `05-clean-clone-verify.txt` | 4660 | `800868eb8e8be52b31a2c270412785c69cab850d794d3d6593d2678c2aef8468` |
| `fulcio-config-cm.json` | 1600 | `ba6a4b84206c719081338c1993015ff1962208dbf1ff30ad36e458bc6233ce3c` |
| `fulcio-deployment.json` | 11917 | `2deefc9361c557048972bbe8ce684a5e85e1746aaad217f47afb05f7fc5eb9b7` |
| `trust-anchors-cm.json` | 7559 | `8c18a0eab270317dd5fec61dc8dd1ba8c76b9a213e34021a0f19b411cd59c9ed` |
| `limited-fulcio-patch.json` | 17380 | `8b8e7cb71a4f9872c849082a4de056b01a9c808e3a07cafaee9098316f1b4df3` |
| `limited-fulcio-config-merge.json` | 515 | `e386bc64c002134b050c576d5221f5d56e650c0e7621396ff3fa600f7becf908` |
| `limited-ct-objects.yaml` | 9577 | `92066b4bc66645584ccda02441748cbb13d237f6acb1f25a4752eb8de53d870c` |
| `limited-package.provenance.json` | 838 | `7a17c2a591b93dfb8894d6b58b6d99429702030851081991932bf2cb138a02cc` |
| `scripts/ctlog-get-roots-gate.sh` | 15076 | `6d4235c538081acc8f58b46e83ab25d70c810bb9952555f5d38ba8ce8a728cba` |
| `scripts/pinned-image-applets.txt` | 3765 | `f59a89dc39deddcd291c08353497467090e5a2159319662f1d2808c566e59a71` |
| `scripts/build_limited_package.py` | 21421 | `18b0c47a9cb5a7a1e873289bf827e3d05ea5e3437abb18df7d4cf7f32b5e16ca` |
| `scripts/preflight_prestate.py` | 17163 | `b3f113a0b08a0df781c663adcfe797da2d3d6c7aa9991895a92023abf249be13` |
| `scripts/rollback_fulcio_ct.py` | 13044 | `b1de494ef7ef689d9fc2890b72ada1f51219bc13674ce8e194f808d07cf34e8f` |
| `scripts/test_package_327.py` | 29118 | `654dcb59459a6cb262e1205b037bb6f5e0d5155dcf16d2f568c46be481ee4283` |
| `scripts/fake_kubectl.py` | 7507 | `55577e8dc20d93c098cb9fc4b5153478853b48280a8a67deab2087972a941a7e` |
| `scripts/verify_327_package.py` | 12615 | `3db48da2968affac08e8c2101bb20fca3907c6a898776b26cbec6708214b4c6d` |
| `scripts/verify_evidence_index.py` | 3388 | `8ee338849abfd4066ca6581a4c7000d79feb725503e55ca4000c8b04ae75bf54` |
| `scripts/live_targeted_gets.sh` | 7723 | `166e0fe61e014678579f3379fbd8be93ec5cdc633c4d4c764fc040ee27a4925d` |

## Что чем воспроизводится

| доказательство | команда |
|---|---|
| `01-render-and-derivation.txt` | `python3 manifests/sigstore/ct-enable/build_limited_package.py --baseline …/values-baseline.yaml --patch-dir …/ct-enable --chart <scaffold-0.6.125> --out-dir <EV>`, затем то же с `--check-dir <EV>` (побайтная сверка трёх производных артефактов и provenance) |
| `02-gate-and-rollback-tests.txt` | `python3 manifests/sigstore/ct-enable/test_package_327.py --kit …/ct-enable --package-dir <EV> --pre-dir <EV> --pinned-rootfs /root/pinned-curlimages-curl-935d9100/rootfs` |
| `03-legacy-verifier-320.txt` | `bash manifests/sigstore/ct-enable/verify_ct_enable.sh <scaffold-0.6.125>` |
| `04-pinned-image-provenance.txt` | `sha256sum curl-pinned.tar`; сверка index/amd64-manifest/config/layer-дайджестов; `chroot <rootfs> /bin/busybox --list`; diff с `scripts/pinned-image-applets.txt` |
| `05-clean-clone-verify.txt` | `python3 manifests/sigstore/ct-enable/verify_327_package.py --evidence <EV> --pinned-rootfs <rootfs> --chart <scaffold>` в свежем клоне ветки (SHA в шапке файла) |
| `fulcio-*.json`, `trust-anchors-cm.json` | сохранённые объекты pre-state, байты `12-*`/`10` из #324 (не перезаписывались; те же sha256, что в индексе #327) |
| `limited-*` | производные от рендера `320a+320b` (`01`); `limited-ct-objects.yaml` и `limited-fulcio-config-merge.json` байт в байт те же, что в #327 — состав YAML не менялся |
| `scripts/*` | копии инструментов комплекта на момент прогона; первоисточник — `manifests/sigstore/ct-enable/` |

Транскрипт `05` снят на коммите `8647942` **до** добавления самого файла `05` в эту таблицу, поэтому
внутри него индекс считается по 21 строке, а здесь — по 22 (`listed=21` в транскрипте). Коммит,
добавляющий транскрипт, проверок не меняет — как и в #327 (его `08`).

Chart: `sigstore/scaffold` 0.6.125, tree-sha256 `032783af9ea0cd88997149a3281d7344a2bfda549d895e9211a3d2d2c0d3e2a0`.
Образ гейта: `docker.io/curlimages/curl@sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40`
(amd64 manifest `sha256:43ebaa53d3806db6b1ce4353b6b26ae638ec1c167ee351524b05690f988bb20d`),
rootfs для chroot-прогона: `/root/pinned-curlimages-curl-935d9100/rootfs` (путь прогона; получение — `04`).
