# P8C #216 — rework review #215 к PR #206: offline-результат

Роль: engineer. Наряд #203 (spec #200). База review: PR #206 @
`d24624726d6abb0bcbc8b1c1285e611e6b267b3c` (base `223f26aded5af5e3d6a38d2d73554d1ca3a62d11`),
критерий #202 `d7f59b3c69114c8e8f3ced6d9817e636bde2243e`. Статус: ПОДГОТОВКА —
профиль НЕ применяется и НЕ сливается; live BLOCKED (#198).

## Что исправлено (четыре замечания review #215)

1. **Отзыв по роли в агрегированной истории** (`profile.py`):
   - `_verify_version_files` теперь сопоставляет с доверенной историей отзыва
     (`hist_revoked`) **и роль, и отпечаток** для каждой публикуемой версии, а не
     только отпечаток (строки 552–560 в ревью). Отзыв роли из независимой записи
     или из overlap-истории теперь запрещает публикацию этой роли во всех версиях.
   - `_all_version_manifests` больше НЕ заменяет повреждённую историческую запись
     пустым словарём `{}`: нечитаемый `manifest.json` исторической версии — STOP
     (revocation history unreadable), а не молчаливый пропуск её отзывов.

2. **Независимое доверие overlap по версии и роли**:
   - Схема `trusted record` изменена: `pinnedFingerprints` теперь ключуется ПО
     ВЕРСИИ (`{"v1": {role: fp}, "v2": {role: fp}, ...}`) и связывает все три роли
     для КАЖДОЙ публикуемой версии (текущей и каждой overlap-версии).
   - `_analyze_anchors` требует pin для каждой версии: отсутствие записи — STOP до
     выдачи ConfigMap; происхождение старых якорей проверяется независимо, а не
     только самосогласованностью overlap-манифеста.
   - Проверены положительная ротация с разными ключами по версиям и отрицательный
     случай (версия без pin).

3. **Строгий DER/base64** (`_parse_single_pem` / `strict_pem_object` / новые
   `_parse_der_tlv`, `_verify_der_type`):
   - Проверка каноничности base64: `b64encode(der) == очищенный вход`, иначе STOP.
   - Разбор РОВНО одного DER нужного типа без остатка: один SEQUENCE (без хвоста,
     без indefinite/non-minimal length) + подтверждение типа openssl (X.509 для
     `CERTIFICATE`, SubjectPublicKeyInfo для `PUBLIC KEY`, в т.ч. Rekor SPKI).
   - Публикуется каноничная сериализация только ПРОВЕРЕННОГО объекта.

4. **Service drift** (`_comparable`): поле `type` больше не отбрасывается
   безусловно. Серверный default `ClusterIP` нормализуется к отсутствию (повторный
   plan идемпотентен), но НЕ-default `type` (LoadBalancer/NodePort/ExternalName)
   сохраняется как фактическое изменение экспозиции — `plan` сообщает обновление,
   а не `no changes`. Положительный тест серверных defaults сохранён.

## Offline-регрессии (по каждому отказу)

Добавлены в `offline_verify_https.py` (функция `check_rework_215`), 11 новых проверок:

| Проверка | Отказ из #215 |
|---|---|
| `R215_INDEP_ROLE_REVOKED` | п.1 — отзыв роли из независимой записи |
| `R215_OVERLAP_ROLE_REVOKED` | п.1 — отзыв роли из overlap-истории |
| `R215_CORRUPT_HISTORY` | п.1 — повреждённая историческая запись не `{}` |
| `R215_ROTATION_POSITIVE` | п.2 — ротация с разными ключами + pins по версиям |
| `R215_MISSING_VERSION_PIN` | п.2 — версия без подтверждённого pin |
| `R215_NONCANONICAL_BASE64` | п.3 — неканоничный base64 |
| `R215_DER_TRAILING` | п.3 — DER с хвостом (неполное потребление) |
| `R215_DER_WRONG_TYPE` | п.3 — чужой DER-тип под верной меткой |
| `R215_CLI_DER_NONZERO` | п.3 — ненулевой код CLI без полного комплекта |
| `R215_SERVICE_DEFAULT_TYPE` | п.4 — серверный default ClusterIP идемпотентен |
| `R215_SERVICE_LOADBALANCER` | п.4 — LoadBalancer — изменение, не `no changes` |

## Вывод suite

```
checks=62 passed=62 failed=0
OFFLINE_HTTPS_ANCHORS_VERIFICATION = PASS (offline fixtures; live BLOCKED)
```

## Evidence
- `offline-verify.txt`   — 62/62 PASS.
- `negative-tests.txt`   — STOP/ненулевой код: плейсхолдерный контур, render без
  `--independent`, отзыв роли, overlap без pin, чужой DER-тип, LoadBalancer drift.
- `render-summary.txt`   — render/plan/verify на валидной offline-фикстуре (rc=0).

## Границы
Без merge/main, dispatch/rerun, bootstrap, live, apply, DNS/TLS и вызовов к
кластеру. Live BLOCKED до ответа владельца в #198. Секретов/ключей/JWT нет.
