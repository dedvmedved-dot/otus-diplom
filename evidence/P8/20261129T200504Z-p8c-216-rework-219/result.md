# P8C #216 (reopen, review #219) — rework двух блокеров: offline-результат

Роль: engineer. Наряд #203 (spec #200). База review: PR #206 @
`7113d70257c00772b1585fed686118fbfef685d5` (был `d24624726d6abb0bcbc8b1c1285e611e6b267b3c`);
критерий исправлений — review #219 `8acc98043052d091d1cc279464c51c45dd0b07b7`
(`docs/architecture/review-219.md`). Статус: ПОДГОТОВКА — профиль НЕ применяется и НЕ
сливается; live BLOCKED (#198). Без merge/apply/DNS/TLS/вызовов к кластеру.

## Что исправлено (два оставшихся блокера review #219)

1. **Структура исторических записей до агрегации отзывов** (`profile.py`):
   - `_all_version_manifests` теперь прогоняет КАЖДУЮ историческую запись (в т.ч.
     старые версии вне `overlapWith`) через `_validate_manifest_schema` ДО агрегации
     `revoked`. Синтаксически корректная, но структурно повреждённая запись (пустой
     объект `{}`, отсутствие `mediaType`/`version`/`anchors`) — диагностический STOP,
     а не молчаливая «история без отзывов».
   - `_validate_manifest_schema` дополнительно проверяет ТИП и СОДЕРЖИМОЕ `revoked`:
     каждый элемент обязан быть строкой и либо ролью из `ANCHOR_ROLES`, либо 64-hex
     отпечатком. `revoked`-строка больше не итерируется посимвольно.
   - Корректная история по-прежнему допускает ротацию (положительный тест сохранён).

2. **Строгий DER: минимальные длины и каноничность во ВСЁМ объекте** (`profile.py`):
   - `_parse_der_tlv` дополнен проверкой минимальности ЧИСЛА октетов длинной формы:
     `length < 256^(nbytes-1)` (лишний ведущий нулевой октет) — STOP.
   - Новые `_verify_der_canonical` / `_walk_der_tlvs` / `_verify_minimal_integer`
     рекурсивно проверяют ВЕСЬ объект: ровно один SEQUENCE без остатка, минимальные
     длины каждого вложенного TLV, минимальные INTEGER (без избыточных ведущих
     `0x00`/`0xFF`), без indefinite length. Открытый (lenient) `openssl -noout`
     больше не является доказательством каноничности.
   - Публикуется только проверенное представление (каноничный DER, прошедший
     полную проверку + подтверждение типа openssl); сырые входные байты — никогда.
   - Существующие положительные X.509/SPKI и проверка хвоста сохранены.

## Offline-регрессии (по каждому отказу)

Добавлены в `offline_verify_https.py` (функция `check_rework_219`), 8 новых проверок:

| Проверка | Отказ из #219 |
|---|---|
| `R219_HISTORY_EMPTY_OBJ` | п.1 — пустой объект `{}` не «история без отзывов» |
| `R219_HISTORY_REVOKED_STRING` | п.1 — `revoked` неверного типа (строка) |
| `R219_HISTORY_VALID_ROTATION` | п.1 — корректная история допускает ротацию |
| `R219_CLI_HISTORY_NONZERO` | п.1 — CLI render по повреждённой истории ≠0 |
| `R219_DER_LEN_EXTRA_OCTET` | п.2 — лишний октет длины (неканоничное число октетов) |
| `R219_DER_LEN_LONGFORM_SMALL` | п.2 — длинная форма для короткого значения |
| `R219_DER_NESTED_LEN` | п.2 — рекурсивная проверка вложенных длин |
| `R219_CLI_DER_LEN_NONZERO` | п.2 — CLI render по неканоничной длине ≠0 |

## Вывод suite

```
checks=70 passed=70 failed=0
OFFLINE_HTTPS_ANCHORS_VERIFICATION = PASS (offline fixtures; live BLOCKED)
```

## Evidence

- `offline-verify.txt`   — 70/70 PASS (62 прежних + 8 новых R219_*).
- `negative-tests.txt`   — CLI STOP/ненулевой код (rc=2): пустой объект истории,
  `revoked`-строка, лишний октет длины, длинная форма для короткого значения.
- `render-summary.txt`   — render/plan/verify на валидной offline-фикстуре (rc=0).

## Границы

Без merge/main, dispatch/rerun, bootstrap, live, apply, DNS/TLS и вызовов к
кластеру. Live BLOCKED до ответа владельца в #198. Секретов/ключей/JWT нет
(SECRET_SCAN PASS).
