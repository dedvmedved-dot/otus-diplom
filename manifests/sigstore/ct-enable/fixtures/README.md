# Fixtures — P8C #352

## `fulcio-deployment.forward-window-339.json`

The **live** `Deployment/fulcio` object saved during the 02.12.2026 window
(#339) *after* the package was applied and the rollout completed. It is the
object whose pod template is `1a628dfd8181094eba0cb4fa1e86fe54c4262f540ca69cc2e0b63646bb4e8315`
— the sha that the offline derivation could not reproduce before #352.

| property | value |
|---|---|
| source | `evidence/P8/20261202T0900Z-339-ct-window/live-fulcio-deployment.json` @ `7a7d768e3fdbdc5916ab8f7a00c2580403120dfc` |
| source sha256 (file) | `be4fb94a6911958edc923d9432e04f38f1b6ac0b1b8de510b28dc7bac029bccf` |
| pod-template sha256 (canonical JSON) | `1a628dfd8181094eba0cb4fa1e86fe54c4262f540ca69cc2e0b63646bb4e8315` |
| byte-identical to the evidence copy | yes (`sha256sum` on both paths, `evidence/…/03-window-fixture-provenance.txt`) |

Why a copy and not a path into `evidence/`: the fixture is the *input* of the
derivation regression, and it must be unambiguous even if evidence directories
are reorganised. The copy is byte-identical, it is read-only, and the provenance
line above is machine-checked by `test_package_327.py` (section C0). Historical
evidence and the r2 package stay untouched — this file only adds a fixture; it
does not re-open the window, re-apply anything or change a byte of r2.

The object contains API-server defaulting (`terminationMessagePath`/`Policy` on
the two added init containers, `resources: {}`, `imagePullPolicy`), so the test
can prove that the fixed derivation reproduces it **without filtering the live
object**. A separate control flips one of those defaulted fields to a
non-default value and requires `DRIFT` (rc 20).
