# evidence index — P8C #356 (2026-12-02)

Доводка PR #353 по решению архитектора #356 (`docs/p8/356-architect-review.md` @
`276466a7c88a3d147ce990915045a746d4961870`), наряд
[#357](https://git.aiopslab.online/aiopslab/otus-diplom/issues/357). Кодовая ревизия
`9dbdb3a918c73f49285d2f3245afc57d1ac9c006`, база `architect/338-window` @
`7a7d768e3fdbdc5916ab8f7a00c2580403120dfc`, разбор — `docs/p8/352-forward-ttl-lock.md` §8.

Два исправления в `window_lock.py`. (1) Проверка владельца и удаление замка были разными
операциями: перекрывающийся `release` (обёртка `run` и её дочерняя команда штатно имеют одно
право) мог удалить замок преемника, опубликованный между проверкой `instance` и `unlink`.
Теперь все писатели берут `flock(LOCK_EX)` на постоянном, никогда не удаляемом inode
`.window-gate` в каталоге замка: `acquire` публикует под ним, `release` перечитывает,
проверяет `instance`/`token_sha256` и делает `unlink` под тем же захватом. (2) Прямой
`acquire` без канала выдачи capability (без `--token-file`, не из `run`) отвергается с
rc 35 (`TOKEN_CHANNEL_REQUIRED`) до создания каталога, замка и токена; `run` остаётся
in-memory каналом (`P8C_LOCK_TOKEN`), capability не печатается ни одной подкомандой.

Всё получено **офлайн** на `fake_kubectl.py`: кластер не читался, окно не открывалось,
Secret не читался, мутаций и допуска нет; пакет r2 и исторические evidence не изменены ни на
байт (`04-r2-untouched.txt`). `PASS` относится только к офлайн-проверкам этого пакета;
прошлый `DRIFT` окна 02.12.2026 не переобъявлен успехом, PR не слит.

Чистый клон `9dbdb3a`: `RESULT=PASS checks=443 failed=0` (`01-test-run.txt`) и
`PACKAGE=PASS checks=558 failed_steps=0` (`02-package-verify.txt`). Контроль непустоты на
`window_lock.py` ревизии `52bc725` — `03-prefix-negative-control.txt`: 7 из 9 проверок #356
падают, включая удаление замка преемника и `acquire` без канала с rc 0; на исправленном коде
падений нет.

## Артефакты и транскрипты

| файл | байт | sha256 |
|---|---|---|
| `00-scope-and-inputs.txt` | 3256 | `9e726e292ccc171005fe315ef3fb44c0f7039c104883cbcaa0b24306ced6b554` |
| `01-test-run.txt` | 60119 | `bbc45ae6d77ce29869a7c78aeb2eaab8ad9a6793132c7435272414f7e5eb47d7` |
| `02-package-verify.txt` | 5824 | `35675db084ab18e59c8d6c7517b6e4c3ce59aeaf58a8ce3a4ed8bcc8e6b3c67a` |
| `03-prefix-negative-control.txt` | 61034 | `bf547228348abe5256175e4b6202d8c452905693490fae6f79a87bd199009f46` |
| `04-r2-untouched.txt` | 990 | `8ee9173bf1152649451a99cc1d1a9bfcdc6aceff4fbdb05b2c71b96a55f7a750` |
| `05-clean-clone-revision.txt` | 4063 | `9f0bcd4670470027bd793040a8faebe71d88c23c42228e00d1ed93f9f7a1a763` |
| `scripts/prefix-negative-control.sh` | 1183 | `1132b0321d2439e939480123ca05ce62365396157982cefb6f8b52f1a6a0e42e` |
| `scripts/test_package_327.py` | 92131 | `38064b77e84cd2120595bddcb2cc7c45c9d151952ae8b3cbe7560b7cee21435a` |
| `scripts/verify_327_package.py` | 21293 | `a4d684e68707332bef97f6500d41f45ba014e28aca26c7cd41480876b243635e` |
| `scripts/window_lock.py` | 23043 | `89e866fdb73d904a9a64cdb3287d79ab265eeac44bf66d88fec869afcd060d59` |
`scripts/` — точные копии проверенных файлов пакета на ревизии `9dbdb3a` и скрипт контроля
непустоты (`prefix-negative-control.sh`), которым получен `03-prefix-negative-control.txt`
(воспроизводим: повторный прогон даёт тот же вердикт, различаются только случайные instance).
