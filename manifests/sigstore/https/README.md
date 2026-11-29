# HTTPS + trust anchors (наряд #203, спецификация #200)

Надстройка над приватным Sigstore (`../`, PR #184). Добавляет HTTPS-маршрут
Fulcio/Rekor/trust и публикацию проверяемых публичных якорей `/anchors/<version>/`.
Статус: ПОДГОТОВКА — применение BLOCKED до ответа владельца в PR #198.

| Файл | Назначение |
|---|---|
| `https-trust-anchors.md` | Наряд: п.1–п.5 спецификации, `plan → apply → verify → rollback`, BLOCKED |
| `circuit.yaml.example` | Параметры контура (шаблон; плейсхолдеры → fail-closed) |
| `profile.py` | Профиль: `render` / `plan` / `verify` (fail-closed на незаданный контур / чужой CA / изменённый якорь; `verify` требует отдельный доверенный реестр `--independent`) |
| `offline_verify_https.py` | Воспроизводимая офлайн-проверка (40 checks, CLI + готовый набор манифестов + негативные сценарии) |

## Быстрый старт (offline)

```sh
python3 manifests/sigstore/https/offline_verify_https.py   # 40 checks PASS
python3 manifests/sigstore/https/profile.py render \
  --circuit circuit.yaml --anchors-dir anchors/ \
  --independent trusted.json --out rendered.yaml           # fail-closed на <...>
```

`render` НЕ является развёртыванием; live evidence — отдельно (BLOCKED).
