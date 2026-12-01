# evidence index — P8C #327 (2026-12-01, branch engineer/327-ct-initgate-rollback)

Все файлы получены на этой машине и на node-01; живые данные — только `get`/apiserver-proxy-GET
несекретных объектов. Содержимое Secret не читалось (перечислялись только имена), сертификат не
выпускался, подписи и публикации не было, мутаций контура нет (ни `apply`, ни `patch`, ни `delete`).

| файл | байт | sha256 |
|---|---|
| `01-live-targeted-gets.txt` | 7431 | `f57e73bfde10e0175ee1814bcf4138fd4769c9df2d757aeee4d5f8c8dfc9958f` |
| `02-gate-negative-positive.txt` | 4497 | `936c78f00718016d48252e7c4b650dd9b076b28ef03af9a4998a07c4dee55aa2` |
| `03-render-and-derivation.txt` | 2950 | `7b8b84770f7176fac02682be8bee92f6efded7b703a9e1bb4ca4a0e74c9b6276` |
| `04-rollback-offline-test.txt` | 2155 | `0f4b843f315ce231c213d8c805a6a82024551b8e86a08e17f4eb0276fa1301c7` |
| `05-legacy-verifier-320.txt` | 2483 | `d9ff6a5acc8e4c08f33591206aa7d5cd0e302135b0cd6dcb490b2f377b3c32e5` |
| `06-preflight-live.txt` | 1855 | `f4a1563a0b3076108328eb125171481af62c35da971b459c8c54a9d3dbbb43d9` |
| `07-index-completeness.txt` | 2515 | `d32d14f09cbda6583b996149b00b454e869a437b4386934534462190452bce66` |
| `08-clean-clone-verify.txt` | 3326 | `01b8ef31182d465e85b4d832e404f95e5da1de4adb456a3c4823cb720ffd6e61` |
| `fulcio-config-cm.json` | 1600 | `ba6a4b84206c719081338c1993015ff1962208dbf1ff30ad36e458bc6233ce3c` |
| `fulcio-deployment.json` | 11917 | `2deefc9361c557048972bbe8ce684a5e85e1746aaad217f47afb05f7fc5eb9b7` |
| `limited-ct-objects.yaml` | 9577 | `92066b4bc66645584ccda02441748cbb13d237f6acb1f25a4752eb8de53d870c` |
| `limited-fulcio-config-merge.json` | 515 | `e386bc64c002134b050c576d5221f5d56e650c0e7621396ff3fa600f7becf908` |
| `limited-fulcio-patch.json` | 6103 | `8433588314e24ca64b105ed8965e53e170017fed830da3e2689b5ee5c85e332e` |
| `limited-package.provenance.json` | 836 | `0d8c9eeb6231214fa894a8b5beb41a82e7bce1f197c7de3a7576374ceaac9403` |
| `trust-anchors-cm.json` | 7559 | `8c18a0eab270317dd5fec61dc8dd1ba8c76b9a213e34021a0f19b411cd59c9ed` |
| `scripts/ctlog-get-roots-gate.sh` | 4357 | `4b99f08b8ebfbc3c98779db5f14bc358cd0900a2bf05dd8fe926117707cc5c5c` |
| `scripts/fake_kubectl.py` | 6257 | `cfec809fbffbdd1bb8e2663fbe4ddbae65a8c6bbe140203e4af86d185e3c65dd` |
| `scripts/live_targeted_gets.sh` | 7723 | `166e0fe61e014678579f3379fbd8be93ec5cdc633c4d4c764fc040ee27a4925d` |
| `scripts/preflight_prestate.py` | 12528 | `b3842e4502c8d75a3cf0fdaff2e32f17b68f422227d819b58cbe3ddb0550d684` |
| `scripts/rollback_fulcio_ct.py` | 11828 | `b6a0fa371a80217e5e89a526c8d37932523623f0d05ca1c9c4d9afc2511c1637` |
| `scripts/test_package_327.py` | 17534 | `e7cac725cb52b55e6c510e897a5c29a511b1174d526db395492885689f13014f` |

## Что чем воспроизводится

| доказательство | команда |
|---|---|
| `01-live-targeted-gets.txt` | `ssh <node-01> 'export KUBECONFIG=/etc/kubernetes/admin.conf; bash -s' < manifests/sigstore/ct-enable/live_targeted_gets.sh` |
| `02`, `04` | `python3 manifests/sigstore/ct-enable/test_package_327.py --kit manifests/sigstore/ct-enable --package-dir <EV> --pre-dir <EV>` (A и B одного прогона) |
| `03` | `python3 manifests/sigstore/ct-enable/build_limited_package.py --baseline …/values-baseline.yaml --patch-dir … --chart <scaffold> --out-dir <EV>`; затем то же с `--check-dir <EV>` |
| `05` | `bash manifests/sigstore/ct-enable/verify_ct_enable.sh <chart>` |
| `06` | на node-01: `python3 preflight_prestate.py --pre-dir . --package-dir . --expect pre`; `python3 rollback_fulcio_ct.py --dry-run` |
| `08` | `python3 manifests/sigstore/ct-enable/verify_327_package.py --evidence <EV> --chart <scaffold>` в shallow-клоне ветки (SHA указан в шапке файла) |
| `07` | `python3 manifests/sigstore/ct-enable/verify_evidence_index.py evidence/P8/20261201T094338Z-324-ct-san-proof/INDEX.md --allow-unlisted-defaults` + негативный контроль на копии без leaf |
| `fulcio-*.json`, `trust-anchors-cm.json` | сохранённые объекты pre-state (байты `12-*` из #324; anchors — живое чтение 2026-12-01T10:21Z) |
| `limited-*` | производные от рендера `320a+320b` (`03`) |
| `scripts/*` | копии инструментов комплекта на момент прогона; первоисточник — `manifests/sigstore/ct-enable/` |

Chart: `sigstore/scaffold` 0.6.125, tree-sha256 `032783af9ea0cd88997149a3281d7344a2bfda549d895e9211a3d2d2c0d3e2a0`.
Гейт: `ctlog-get-roots-gate.sh`, 4357 байт, `sha256` — в таблице (`scripts/`).
