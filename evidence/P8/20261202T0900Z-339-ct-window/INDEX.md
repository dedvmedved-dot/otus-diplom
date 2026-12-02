# INDEX — evidence/P8/20261202T0900Z-339-ct-window

Окно CT/Fulcio #339: 2026-12-02, 09:00–10:00 UTC. Исполнитель — `hermes-5.187.1.37-engineer`
(очередь Forgejo #339). Входы — только пакет r2
`evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault` @ `4320ff6ec1b4cb63b10cc6155d7af07cd6d16598`.

Каждый файл ниже перечислён с точным размером и sha256; проверка —
`python3 scripts/verify_evidence_index.py INDEX.md --allow-unlisted INDEX.md` из каталога r2
(ожидается `RESULT=PASS`, `unlisted=0`).

Происхождение файлов:
* `00-inputs.txt`, `01-preflight-pre.txt`, `02…08`, `preflight-forward.json`,
  `live-fulcio-deployment.json` — транскрипты сессии-владельца прогона;
  `01-preflight-pre.txt` восстановлен дословно из захвата терминала, см.
  `00-COLLISION-AND-RESTORATION.md` (sha256 утраченного `preflight-pre.json` =
  `e5c9dd70916a2650b9d05ca54319a509f730a2e6b31457f5834264ae5f09f686`, байты не восстановимы
  и не реконструировались).
* `00-DUPLICATE-FIRE-NOTICE.txt`, `00-drift-characterization.txt` — написаны дублирующей
  (read-only) сессией cron `8f61782758eb`; приведены как есть, доказательством допуска не являются.
* `dupe-fire-0901Z/` — дословные копии перезаписанных байтов дублирующей сессии.

| file | bytes | sha256 |
|---|---|---|
| `00-COLLISION-AND-RESTORATION.md` | 6701 | `74809844340df8ee9514ed0533c9f0f4ba96c97318aa61f2491c99c8d68c7026` |
| `00-DUPLICATE-FIRE-NOTICE.txt` | 2463 | `07e4eecdff1647eb0ce17a53805540045b1f0dec383ed4b79a9d2874a579eb2b` |
| `00-drift-characterization.txt` | 10778 | `c585efcee94d3854c74f9fc6e412cb96e43d4e264246bd10862dc01be6af3402` |
| `00-inputs.txt` | 445 | `744e7a505ad0b81e2010d1e02d46aa7be90e1d0a095d7949f06ab7ee2d0830cb` |
| `01-preflight-pre.txt` | 1630 | `01b92b135c518871b090de1546af3e27fb83d637091719c0ba229be9be3c6abf` |
| `02-apply-ct-objects.txt` | 591 | `e10bda46b658fc23818027536010c49140af0666be35e9c060019231ac34c658` |
| `03a-job-createctconfig.txt` | 106 | `467baf310af430ae5ffe3160ac50c11273fb927c00ce6728602284c46eae100a` |
| `03b-job-createtree.txt` | 208 | `f6ba77d86ac3e6160ab21fefc725cc506e4a7b19d39f77c88bc53978392ae98b` |
| `04-patch-fulcio-config.txt` | 599 | `58839b87443850841c384557a3d2af9cb3e42c1077630c0834fea5a3c1fd53fa` |
| `05-ct-gate.txt` | 1659 | `3fc82e05c04def6a849a449ecb78d8ea11e377fd280098edb8b65857a648f981` |
| `05-port-forward.log` | 944 | `380035ef8c2a700ce47c182079fef295a1b53016c61fb3ef7322b4784fca1ee4` |
| `05b-ct-gate-prefixed.txt` | 265 | `ca13abe3982d2d459ea217c7fa1e8a7626b30020fd5179672a24d108d1257fab` |
| `05b-port-forward.log` | 132 | `7d29dc06ad76dbf6d6281316d5dee57516a6a16907790947cd0f6d0dd0ca09ad` |
| `06-patch-fulcio-deployment.txt` | 86 | `046785baf61f4bc67d01eb6db9f572aa7c4602d608177b59ff1f2c06321a320c` |
| `07a-rollout.txt` | 644 | `988bf087029b38bd3d3c75a8fddae31cf2880e1e065e7db0f05db3543ce9a1b6` |
| `07b-preflight-forward.txt` | 4174 | `e9378f03ac7ec24e765ca31bdd2deb7ef0609dc0684c0396757c28eed2444474` |
| `07c-template-normalization.txt` | 338 | `045306457a5d8a6c59cda7f25a42b94059cf47196e8279c9a033a4c337bd9745` |
| `07d-fulcio-init-logs.txt` | 1294 | `a90e558521eba34b3caa32b938a77f289b5e335291fda310ef81d9428568f590` |
| `08-journal-and-tree.txt` | 3038 | `a0fa7751789792f8fef5e8c4fc58d57f8d1b9000175646b024a5aa576e0c1692` |
| `09-final-state.json` | 4746 | `a30434d1b375b82b67f2abf9ef5152c92891ef46067f03f74c0f3754403b5c60` |
| `09-final-state.python.txt` | 3956 | `59004ed1d37dbf303a9a58e09833f9ad95e0ef14decf047e299f00b0bd13bfcd` |
| `09-final-state.txt` | 158 | `4b0cafd739926ab5fe31b40eedef7ad7642894c613045091bd489fe0580945c2` |
| `dupe-fire-0901Z/00-stage0-inputs.dupe-fire-090122Z.txt` | 445 | `de1c65a827716f9db8ba687fe42e1dafe8f3faac2dd3904adf7a4e31c62c9571` |
| `dupe-fire-0901Z/01-preflight-pre.dupe-fire-090132Z.txt` | 3774 | `a496ee7beae0b6b662a65e070fee9919dcdcd93613e34a06a710fb713233a6d3` |
| `dupe-fire-0901Z/SHA256SUMS.dupe` | 509 | `63e878336d973a443ba06fb41b9f10cd96b31959b319b28f79bae6531fd6eb2c` |
| `dupe-fire-0901Z/preflight-pre.dupe-fire-090132Z.json` | 4401 | `abe32fb1f2419012a6e85d09ca6ccfa87bd6a727eb5cb4776de5b34da262a663` |
| `dupe-fire-0901Z/preflight-pre.overwritten-by-dupe-090132Z.json` | 4401 | `abe32fb1f2419012a6e85d09ca6ccfa87bd6a727eb5cb4776de5b34da262a663` |
| `live-fulcio-deployment.json` | 35305 | `be4fb94a6911958edc923d9432e04f38f1b6ac0b1b8de510b28dc7bac029bccf` |
| `preflight-forward.json` | 4746 | `a30434d1b375b82b67f2abf9ef5152c92891ef46067f03f74c0f3754403b5c60` |
