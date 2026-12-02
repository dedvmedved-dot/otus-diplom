# evidence index — P8C #355 (2026-12-02)

Доводка PR #353 по решению архитектора #354 (`docs/p8/354-architect-review.md` @
`dd9e837b55ea4468a06326f532d867b0e393c377`), наряд
[#355](https://git.aiopslab.online/aiopslab/otus-diplom/issues/355). Кодовая ревизия
`52bc725eb4737d09a491ceb0fc846f8b3447919c`, база `architect/338-window` @
`7a7d768e3fdbdc5916ab8f7a00c2580403120dfc`, разбор — `docs/p8/352-forward-ttl-lock.md` §7.

Два исправления: (1) владение замком окна подтверждается capability-токеном, выданным при
захвате, а не совпадением run ID; `verify`/`release` без токена или с чужим — отказ 32 до
первого `kubectl` и до записи OUT, `release` удаляет только свой экземпляр. (2) Время в
`rollback_fulcio_ct.py` и `preflight_prestate.py` — только системное UTC: `--now` удалён,
`rollback --apply --now …` → rc 2 без вызовов кластера; инъекция часов осталась только внутри
офлайн-теста, положительный dry-run после реального дедлайна сохранён фикстурой в прошлом.

Всё получено **офлайн** на `fake_kubectl.py`: кластер не читался, окно не открывалось, Secret
не читался, мутаций и допуска нет; пакет r2 и исторические evidence не изменены ни на байт
(`04-r2-untouched.txt`). `PASS` относится только к офлайн-проверкам этого пакета; прошлый
`DRIFT` окна 02.12.2026 не переобъявлен успехом, PR не слит.

Чистый клон `52bc725`: `RESULT=PASS checks=434 failed=0` (`01-test-run.txt`) и
`PACKAGE=PASS checks=543 failed_steps=0` (`02-package-verify.txt`). Контроль непустоты на
ревизии `b86f3e4` — `03-prefix-negative-control.txt`: старый `release` удаляет подменённый
замок, старый `rollback --now --apply` выполняет мутацию, новый отказывает.

## Артефакты и транскрипты

| файл | байт | sha256 |
|---|---|---|
| `00-scope-and-inputs.txt` | 2790 | `1aa0348ba2f2aa1e67dec95f30830da39de300aedc9d0b2ab2343dd908b54dc0` |
| `01-test-run.txt` | 59094 | `e932dba74966c64d242c97a1abd0d8a6bce35abd3b8564ced05c84ff8036b949` |
| `02-package-verify.txt` | 5268 | `7c2cf8ddd75c007a369036b34244def336e6ca6055dce91d0e3fbc5e5fdd6edd` |
| `03-prefix-negative-control.txt` | 2552 | `f915f0180ddc5856a20c58843d1fdc287e672ef11b981bc7286d9746626359d1` |
| `04-r2-untouched.txt` | 1470 | `dfaaa184fad0e9e412ea448f92b2bdbcafc0fdd32f0fb8cde74df26ffff30dda` |
| `05-clean-clone-revision.txt` | 2165 | `bf54bfa4598cf9d2af244727486ed8796aea6671a8965f46fd1a89f5ce81eded` |
| `scripts/fulcio-deployment.forward-window-339.json` | 35305 | `be4fb94a6911958edc923d9432e04f38f1b6ac0b1b8de510b28dc7bac029bccf` |
| `scripts/prefix-negative-control.py` | 7581 | `b2975128ca6aaff5da0208af67b2f14ef41921d367104d308b3b0cf70dfe9171` |
| `scripts/preflight_prestate.py` | 36721 | `327c398afca65d7fa2a737d0dce07dcb50d1adde31488405ca9fe29750337e2e` |
| `scripts/rollback_fulcio_ct.py` | 16678 | `a0537c9575036be2a8e4d34c51a7e51fc367eed72944bd6262479defb91efd91` |
| `scripts/test_package_327.py` | 82544 | `98c9bcc3507cbbb89ae8f7671de3381b354c2f75dfbaa8b2aa0c4236e1b369d0` |
| `scripts/verify_327_package.py` | 19081 | `0ee62ac8343317b91b8a8480dee17388bd49d53d736c3915431be7065b3f2460` |
| `scripts/window_lock.py` | 17374 | `61698fc153a9a3b3648301e1a5d07d2508643ade4e4f7f498ec4acd39b31fff3` |
`scripts/` — точные копии файлов пакета на проверенной ревизии и скрипт контроля
непустоты (`prefix-negative-control.py`), которым получен `03-prefix-negative-control.txt`.
