# evidence index — P8C #352 (2026-12-02)

Пакет исправлений после #350: офлайн-деривация forward с API-defaulting, TTL-учёт Job-ов и
эксклюзивность запуска окна. База — merge `7a7d768e3fdbdc5916ab8f7a00c2580403120dfc`,
решение — `docs/p8/350-architect-decision.md` @ `861f9b9a6c977d9248f113354869f1c9717d586a`,
разбор — `docs/p8/352-forward-ttl-lock.md`.

Всё получено **офлайн** на `fake_kubectl.py`: в кластер не обращались, окно не открывали,
содержимое Secret не читали, сертификат не выпускали, подписи/anchors/Portal/dispatch не
затрагивали, мутаций контура нет. Пакет r2 и исторические evidence **не изменены ни на байт**
(`04-r2-untouched.txt`: `git diff --quiet` rc 0). Прошлый `DRIFT` окна 02.12.2026 не
переобъявлен успехом; `PASS` ниже относится только к офлайн-проверкам этого пакета.

Чистый клон `6af735c` (без правок рабочего дерева): `PACKAGE=PASS checks=505 failed_steps=0`
(`02-package-verify.txt`) и `RESULT=PASS checks=405 failed=0` (`01-test-run.txt`).

## Артефакты и транскрипты

| файл | байт | sha256 |
|---|---|---|
| `00-scope-and-inputs.txt` | 1686 | `03f3382153dc96755491bb136222f008d74d52e1952beca1bf335783e0501090` |
| `01-test-run.txt` | 56705 | `308682c45daab7790da9a82f9a0875f46a8b6d07568fd1056f6fd3739ead1802` |
| `02-package-verify.txt` | 4709 | `1ea8fb6df1db33ae854315f19564be7869d9a8dd30e2cb9f1736d2e8232c630c` |
| `03-window-fixture-provenance.txt` | 793 | `d6839a56e5e34b521d4d173d6083aa8943aee522ca68ab78cf74c958d67eba7c` |
| `04-r2-untouched.txt` | 1112 | `f1f3dee05bc85a3233461b704ea286900a6c1a3a8491769b7cd64bcb300b5ee5` |
| `05-clean-clone-revision.txt` | 890 | `38d0426d581121dfe5036836b0b0555a1f3e15925d074759ab26b3998f6d2b99` |
| `scripts/fulcio-deployment.forward-window-339.json` | 35305 | `be4fb94a6911958edc923d9432e04f38f1b6ac0b1b8de510b28dc7bac029bccf` |
| `scripts/preflight_prestate.py` | 35853 | `e7a609a815a6369836e4c1c98320cf634d296288b3004be9baa624fc8bf913a3` |
| `scripts/rollback_fulcio_ct.py` | 15206 | `c2d6f59089b3635b44ee0ae83c06e96f563b21b7f429277d960ca5de446e4ce7` |
| `scripts/test_package_327.py` | 71798 | `82230606d8e6be69f5f63905b8510876375b62744c182aa66a938e339d2e9ee0` |
| `scripts/verify_327_package.py` | 16801 | `bb0cab0b5e82123ef8192f802641ac65fe90844a2a748584fd4d30f726df8328` |
| `scripts/window_lock.py` | 10253 | `d146e0c7b1931758c4a183a2bc350dae91e6130f544b8f7bf50207e8605d622d` |
`scripts/` — точные копии файлов пакета на проверенной ревизии; `fulcio-deployment.forward-window-339.json`
— побайтная копия живого объекта окна (источник и sha — `03-window-fixture-provenance.txt`).
