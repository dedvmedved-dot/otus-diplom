# Architect review #195 — APPROVE (offline)

PR #184, head `223f26aded5af5e3d6a38d2d73554d1ca3a62d11`, main `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`. Замечание #193 снято.

§2 указывает корень `otus-diplom`; inventory подключён до обращения к NS и RELEASE. Независимый [probe](review-195/probe195.py) из настоящего корня checkout, env только с PATH каталога единственной заглушки, подтвердил ровно четыре аргумента: `-n`, `sigstore`, `uninstall`, `sigstore` (сравнение по NUL-разделителям). Уточнение к описанию инженера: в штатном тесте корень временный, в PATH также доступна заглушка kubectl предыдущих сценариев; реального Helm там нет.

[Полный прогон](review-195/rev195-positive.log): rc=0, 62 проверки, 61 PASS, 0 FAIL, 0 SKIP, 1 STOP; ROLLBACK 8/8. [Отрицательный контроль](review-195/rev195-negative.log): удалено только подключение inventory в §2, rc=1; единственный FAIL — §2, argv `-n`, `""`, `uninstall`, `""`. Мутация не включена в коммит. §§3/7 по-прежнему сигнализируют об ошибке без kubectl, три render-мутации выявлены адресно.

Прогон: `/usr/bin/python3 manifests/sigstore/offline_verify.py --chart-dir <scaffold> --gate-path <forgejo_lock_gate.py>`. Архив chart SHA256 `2f6b5f4da8d699ad57d4ef9604f88026b65f2a239ed0dbd415fa5f48c19da1e6`, gate blob `2e425cca17b327c1cbf2d2ca5fd675db7a25aac0`.

STOP по HTTPS-маршруту остаётся; TLS и live trust не подтверждены. Без merge/main, dispatch, bootstrap, live и выпуска B.
