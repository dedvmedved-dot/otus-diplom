# P8C #203 — HTTPS Fulcio/Rekor + публикация trust anchors: offline-результат

Роль: engineer. Наряд #203 (spec #200, PR #202 @ d7f59b3c). База: engineer/182-private-sigstore-trust @ 223f26aded5af5e3d6a38d2d73554d1ca3a62d11.

## Результат
Подготовлен параметризованный профиль HTTPS-маршрута + публикации якорей
(`manifests/sigstore/https/`) и воспроизводимая офлайн-проверка (15 checks, PASS).
Применение и live evidence — BLOCKED (нет ответа владельца в PR #198).

## Что подготовлено
- `profile.py` — render/plan/verify (fail-closed: незаданный контур / чужой CA /
  изменённый якорь / конфликт ресурсов -> STOP, ненулевой код).
- `circuit.yaml.example` — параметры контура (шаблон; плейсхолдеры).
- `offline_verify_https.py` — 15 checks (offline-фикстуры, негативные сценарии).
- `https-trust-anchors.md` — plan → apply → verify → rollback, BLOCKED.

## Offline evidence
- offline-verify.txt  — 15/15 PASS (fixtures offline.test)
- negative-tests.txt  — STOP на плейсхолдерном контуре (render/plan/verify rc≠0)
- render-summary.txt  — render/plan/verify на валидной offline-фикстуре

## Границы
Без merge/main, dispatch/rerun, bootstrap, live, выпуска B. Секретов/ключей/JWT нет.
