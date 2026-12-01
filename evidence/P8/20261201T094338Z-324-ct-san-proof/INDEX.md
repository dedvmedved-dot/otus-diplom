# evidence index — P8C #324 (2026-12-01, branch engineer/324-ct-san-evidence)

Все файлы получены на этой машине; живые данные — только `get`/чтение несекретных объектов.
Secret не читались (перечислялись только имена), сертификат не выпускался, мутаций контура нет.

| файл | байт | sha256 |
|---|---|---|
| `01-prechange-verify.txt` | 2661 | `bf44b98edadb2ea8c2105f6c7081e9cece449075be7cc93b2c11d13566bd41c9` |
| `02-reverse-order-rehearsal.txt` | 2292 | `faec43b05fda400e16d6e0696a6fd1f36239d5b7a1013ea20401b35f501e8f97` |
| `03-apply-and-render.txt` | 6501 | `f2243443127eae3aa95a8372cf37087735e3d10d8f0bb15d927aab25b1f7d2ca` |
| `03-diff-applied.patch` | 4518 | `d57d2d669432c6d812e46c1101b86c22b33749af4faa398b4e002a3d41257a70` |
| `03-render-after.err` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `03-render-after.yaml` | 39538 | `c50c2786100ba9cb23d7cea5bbd4228c51fbb3e187f2b5521d674730d552f73d` |
| `03-render-before.err` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `03-render-before.yaml` | 29402 | `82c456b0f5441726de8f16be7a13d9f1e96a06b4d792862547c60b1cc1da15f6` |
| `03-values-patched.yaml` | 11504 | `3dcd01089e6f453cebdffa8ee36fe35017959565f418a1e6dbeeded7ca9cbda8` |
| `04-render-assertions.txt` | 3736 | `a329b1bd78db49213464aa5f95a69105d7f3d13ef50fc7b55afe7f31bebe6705` |
| `05-fresh-clone-verify.txt` | 2781 | `447f9af418cc7fa2f155916cd51ec171d2bb2ef6bccfd8b581f2b15ff24dd49e` |
| `06-live-readonly-snapshot.txt` | 9805 | `f4a5466b15cee4241cc1258568ad61684a0a2323392943922c50c8ff7dcd02e7` |
| `07-live-sct-san-spki.txt` | 3769 | `c434d0f92e510de5e8ec929b8ea6e294ce6e31365e312521c3891b11c4851ba8` |
| `08-live-prestate-details.txt` | 5110 | `da0240b3b6eab25b9340aa84f3d71b8ee8fb5cca13afdbf8f0641b9715935296` |
| `09-live-rekor-trust.txt` | 1881 | `7ddf6fede28ab9885e0d88615a0c5becd353777061acd5fa6f082ddbc21c065d` |
| `10-live-rollback-anchors.txt` | 2352 | `ec9170a03b3b012048d3a0691d5cc5ad62bc1c974e515bf6329bea51d060d07a` |
| `11-cert-sct-san-analysis.txt` | 2706 | `160211891e47562aab8b7e9f486df194a873ffd3545a96ab8f1174129722ac62` |
| `11-stand-issued-leaf.pem` | 1119 | `04d960f0524cb3e2fab1d40bfd28822c85ba490cf897577aa8252e16aab9de3b` |
| `12-live-fulcio-config-cm.json` | 1600 | `ba6a4b84206c719081338c1993015ff1962208dbf1ff30ad36e458bc6233ce3c` |
| `12-live-fulcio-deployment.json` | 11917 | `2deefc9361c557048972bbe8ce684a5e85e1746aaad217f47afb05f7fc5eb9b7` |
| `13-render-vs-live-divergence.txt` | 2841 | `6e47762bd792e23a9560a442e3370594b929e2c7a50cd04497fe5333d98f49be` |
| `14-limited-ct-objects.yaml` | 8339 | `e0aedcfda6546c68f3331c89e46f0633707b66245a831417a4e403becfa58b7c` |
| `15-limited-fulcio-patch.json` | 1032 | `3508b76628397fc1428d235d671f8edfe07f3593f3405c9bbe0ced084383a197` |
| `16-clean-clone-reproduction.txt` | 1721 | `9345926c306445b7f139aae0dc6c31a9ae775ddcf3e4b484d0c1366ed717c6c4` |
| `scripts/analyse_certs.py` | 4164 | `3615ae4ddabd11a0082a5625439689284a0c07d76ec867fbdfa3ec2bee29a4fb` |
| `scripts/apply_in_worktree.sh` | 5527 | `dcfba995820140e9a9d77f4dc77b7bfcd76b0ccda252c9b20429d2e51256aa1a` |
| `scripts/assert_render.py` | 7470 | `6474bbf9595e79466479d2feb0ebd80fe15fcb26fbec85b34457da9f487c68cb` |
| `scripts/divergence.py` | 4563 | `89c33087e2e85a1773c7acb258329451f6227451b2bea87117c78a087ef13329` |
| `scripts/live_prestate.sh` | 2959 | `730bea805b5c2472b35f84175a27b962f80e01f6cec022f92c1390e82053940b` |
| `scripts/live_rekor_trust.sh` | 1526 | `21b90a89c52ee7a78d715c69c9b4624788f4ea76fe7f2d29a502c455b86cb069` |
| `scripts/live_rollback_anchors.sh` | 3033 | `3d120a7861d0746d5525ca9274c3da1b8a14a47142942101f26ee6da611cfca0` |
| `scripts/live_snapshot.sh` | 4698 | `52d4d28401435983791993d613bfb8f4b9d2780873d2f96914af0deb0d3a9c7b` |
| `scripts/live_snapshot2.sh` | 3169 | `f1473d82bba4cb0bffc4345535caef89976319896708d292b90245ade392c7ec` |
| `scripts/redact_render.py` | 1281 | `df992e5c2cf0686274d3e6cb5d20a77c688b0bd8abfffe4b352a977026db5694` |
| `scripts/rehearse_reverse.sh` | 2691 | `68e7add9100be7065a762a99acf062724c8e317581ea242602e1502a562f8469` |

## Что чем воспроизводится

| доказательство | команда |
|---|---|
| `01-prechange-verify.txt` | `bash manifests/sigstore/ct-enable/verify_ct_enable.sh /tmp/chart324/scaffold` на чистом клоне до изменений |
| `02-reverse-order-rehearsal.txt` | `bash scripts/rehearse_reverse.sh manifests/sigstore/ct-enable` |
| `03-*`, `04-render-assertions.txt` | `bash scripts/apply_in_worktree.sh $PWD <evidence> /tmp/chart324/scaffold` |
| `05-fresh-clone-verify.txt` | тот же verifier в свежем `--depth 1 --single-branch` клоне `08d632e` |
| `06`–`10` | `scripts/live_*.sh` (read-only `kubectl get` + apiserver proxy) на node-01 |
| `11-cert-sct-san-analysis.txt` | `python3 scripts/analyse_certs.py` по стендовому leaf и опубликованным CA |
| `13-render-vs-live-divergence.txt` | `python3 scripts/divergence.py 12-live-fulcio-deployment.json 03-render-after.yaml …` |
| `14`, `15` | производные от `03-render-after.yaml` (объекты CT и JSON-patch Fulcio), **не применены** |
| `16-clean-clone-reproduction.txt` | все три прогона в свежем клоне ветки: verifier 32/32, репетиция PASS, apply+render PASS 40/40 |

Chart: `sigstore/scaffold` 0.6.125, tree-sha256 `032783af9ea0cd88997149a3281d7344a2bfda549d895e9211a3d2d2c0d3e2a0`.

Secret-блоки в `03-render-*.yaml` заменены на `<redacted>` (chart генерирует их случайно);
sha256 сырого и редактированного рендера — в `03-apply-and-render.txt`.
