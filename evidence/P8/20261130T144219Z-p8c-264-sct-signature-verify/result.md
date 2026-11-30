# P8C #264 — проверка подписи SCT и отказов на локальном CT-стенде (офлайн)

Role: engineer (hermes-5.187.1.37-engineer). UTC 2026-11-30.

Основание: задача #264, решение #263
(https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/769bde39388aab251d0de91b97068230213b3c60/evidence/P8/decision-263.md),
контракт #243 (45fbe2f), локальный кандидат #255 (55747eb).

## Что сделано

Реализован воспроизводимый, полностью офлайн-тест проверки подписи SCT
(Signed Certificate Timestamp, RFC 6962) по независимо заданному публичному
ключу тестового CT-журнала. Всё на одноразовых ключах, без внешней сети, без
GHCR/внешнего issuer/dispatch/изменений кластера/live-выдачи.

Файлы (единая реализация, без параллельных копий):

| Файл | Назначение |
|---|---|
| `sct_rfc6962.py` | RFC 6962: сериализация/парсинг SCT, построение подписываемой структуры (digitally-signed struct), ECDSA-SHA256 подпись и проверка, `log_id = SHA-256(DER SPKI)`, SCT-list X.509 extension (encode/decode + минимальный DER-ридер). |
| `sct_tool.py` | CLI: `keygen`, `gen-ca`, `gen-leaf`, `gen-precert`, `sign`, `verify`. |
| `test_sct_verify.py` | unittest-харнесс (10 тестов): позитивные + негативные случаи, exit codes через subprocess, независимая проверка «одного log_id недостаточно». |
| `crosscheck_openssl.py` | независимая перепроверка подписи через `openssl` (НЕ `cryptography`), только по публичному ключу. |
| `run.sh` | воспроизводимая команда запуска: версии, фикстуры, все случаи, openssl-кросс-чек, SHA. |
| `transcript.txt` | зафиксированный вывод одного реального прогона. |

## Команда запуска

```bash
cd evidence/P8/20261130T144219Z-p8c-264-sct-signature-verify
bash run.sh          # полный прогон + отчёт по exit codes + openssl cross-check
python3 test_sct_verify.py   # только unittest-харнесс
```

## Версии

- Python 3.12.3
- cryptography 41.0.7
- OpenSSL 3.0.13 (30 Jan 2024)

## Exit codes по случаям

| # | Случай | Ожидаемый статус | rc |
|---|---|---|---|
| 0 | валидный SCT, x509 (сертификат) | VALID | 0 |
| 1 | валидный SCT, precert (предсертификат) | VALID | 0 |
| 2 | другой публичный ключ журнала | LOGID_MISMATCH | 2 |
| 3 | изменённая подпись (log_id не тронут) | SIGNATURE_INVALID | 3 |
| 4 | подделка: чужой ключ + скопированный log_id | SIGNATURE_INVALID | 3 |
| 5 | отсутствие SCT | NO_SCT | 1 |
| 6 | повреждённый SCT | MALFORMED | 4 |
| 7 | неподдерживаемый алгоритм подписи | UNSUPPORTED | 5 |

Код 6 — ошибка использования/ввода-вывода.

### Одного сравнения log ID недостаточно (доказано)

Случай 4 конструирует подделку: атакующий подписывает SCT СВОИМ ключом, но
копирует `log_id` честного журнала. Наивная проверка `log_id ==
SHA256(pubkey)` её ПРИНИМАЕТ (`test_case4...` явно assert'ит, что naive-check
обманут), а полная проверка **отвергает** (SIGNATURE_INVALID, rc=3), потому что
верификатор восстанавливает digitally-signed struct и проверяет реальную
ECDSA-SHA256 подпись. Случай 3 (изменена только подпись, log_id верный)
дополнительно показывает, что log_id-сравнение само по себе не защищает от
подмены подписи.

## Независимая перепроверка (openssl)

`crosscheck_openssl.py` сверяет:
1. `log_id` == `sha256sum` от DER SPKI (openssl `pkey -pubout -outform DER`);
2. ECDSA-SHA256 подпись над восстановленной структурой — `openssl dgst -sha256
   -verify <pub> -signature sig.der siginput.bin`.

Оба прохода (`x509` и `precert`) → `OPENSSL_CROSSCHECK=PASS`. То есть подпись
реально проверяется независимым инструментом по тому же восстановленному байтовому
макету, а не только сравнением log ID.

## SHA

sha256 файлов (см. также `transcript.txt`):

```
5a3db920f7d93862b6117ec70a8ec4a3c4470357fd3282fa0ba21795ad3d38c7  sct_rfc6962.py
6fd02fbb7f80ccbd202be2f513aab9b8c0dca3b675bc26871d995e5029d10abe  sct_tool.py
4dbad3b95edeb6f5434d3a9efd85abd70d0cf0dcec73ff20dfb948f23b39eb13  test_sct_verify.py
27e29fa44a13f29c363fb04551651775e8188935fdfafd7414fca69801ff0a0e  crosscheck_openssl.py
ae33f28761c56dc92e762a7a4a3368cbd8cd72d72104914157ba9e34037bb2cc  run.sh
```

Git commit SHA: `EXTERNAL_POST_COMMIT_VALUE` (заполняется в отчёте PR/issue —
файл не может содержать SHA собственного коммита).

## Диспозиция

Механизм проверки доверия к SCT доказан рабочим офлайн на одноразовых ключах:
валидная пара проходит, а другой ключ, изменённая подпись, поддельный log_id с
чужим ключом и отсутствие SCT дают отказ, с корректными раздельными exit codes.
Проверка выполняет настоящую верификацию ECDSA-SHA256 подписи (перепроверена
независимо openssl), а не только сравнение log ID.

**Границы (честный статус):**
- `oidc_trust_confirmed=false`. Успех теста НЕ подтверждает production CT или OIDC.
- Доверенный публичный CT log key в рабочем контуре по-прежнему отсутствует
  (#243 §41); его получение — мутация прода под sign-off, вне этого PR.
- Тестовые ключи/якоря одноразовые и в рабочую конфигурацию (`v1/manifest.json`,
  `trusted-root.json`, gates) НЕ добавляются.
- Только локальный стенд; без GHCR, внешнего issuer, dispatch, изменений кластера
  или live-выдачи. Tier 2: один проход архитектора по результату.
