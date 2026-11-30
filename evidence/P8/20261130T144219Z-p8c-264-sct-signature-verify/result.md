# P8C #267 — исправление подписываемых байтов SCT по RFC 6962 (rework #264)

Role: engineer (hermes-5.187.1.37-engineer). UTC 2026-11-30.

Основание: задача #267 (исправить PR #265 по отчёту #266), отчёт
https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/27330176a112c858f32cd01eb50cd56cf5b90e86/evidence/P8/review-266.md,
PR #265 (ветка `engineer/264-sct-signature-verify`, база main `03a2af1`).

## Что исправлено (закрытие блокеров #266)

1. **uint24 длины DER.** `signature_input_x509` и `signature_input_precert`
   теперь оборачивают payload в TLS-векторы `ASN.1Cert<1..2^24-1>` /
   `TBSCertificate<1..2^24-1>` с трёхбайтовой длиной (big-endian) перед DER.
   ASN.1-поля длины внутри сертификата не заменяют TLS-префикс (RFC 6962 §3.2,
   RFC 5246). Добавлена проверка диапазона 1..2^24-1.
2. **TBS без poison.** Для `precert_entry` подписываемый `tbs_certificate`
   берётся из предсертификата БЕЗ poison-расширения (RFC 6962 §3.2). Добавлена
   `strip_poison_from_tbs()`, которая удаляет poison из DER TBSCertificate
   (пересобирая SEQUENCE и поле extensions [3]); `cmd_sign`, `cmd_verify` и
   `crosscheck_openssl.py` используют poison-free TBS.
3. **Независимые офлайн-векторы для обоих типов.** Новый
   `test_sct_vectors.py`: подписываемые байты собраны ВРУЧНУЮ из макета RFC 6962
   §3.2 (не через `signature_input_*`), poison-free TBS получен независимо (тот
   же сертификат, собранный вообще без poison), а подписи ECDSA-SHA256 вычислены
   CLI `openssl dgst -sha256 -sign`. Тест проверяет: (a) наши функции
   воспроизводят эти байты, (b) openssl верифицирует подписи над независимыми
   байтами, (c) наш верификатор принимает векторы, (d) подпись над ПРЕЖНИМ
   форматом (без uint24, с poison) ОТВЕРГАЕТСЯ.
4. **Попутно (#266):** время подписи по умолчанию — миллисекунды; `run.sh`
   сравнивает фактические rc с ожидаемыми и завершается ненулевым кодом при
   любом отклонении (`set -euo pipefail` + проверка rc + прямой прогон unittest
   без `| tail`); встроенный SCT, присутствующий, но неподдерживаемый,
   сообщается как `UNSUPPORTED` (rc 5), а не `NO_SCT`.

## Файлы (единая реализация, без параллельных копий)

| Файл | Назначение |
|---|---|
| `sct_rfc6962.py` | RFC 6962: сериализация/парсинг SCT, digitally-signed struct с uint24-векторами, `strip_poison_from_tbs`, ECDSA-SHA256, `log_id = SHA-256(DER SPKI)`, SCT-list X.509 extension (encode/decode + DER-ридер). |
| `sct_tool.py` | CLI: `keygen`, `gen-ca`, `gen-leaf`, `gen-precert`, `sign`, `verify` (в т.ч. встроенный SCT-list). |
| `test_sct_verify.py` | unittest-харнесс (11 тестов): позитивные + негативные, exit codes, «одного log_id недостаточно», встроенный SCT present→UNSUPPORTED. |
| `test_sct_vectors.py` | независимые офлайн-векторы x509/precert (10 тестов): байты, openssl-подпись, отказ прежнего формата. |
| `crosscheck_openssl.py` | перепроверка подписи через `openssl` (не `cryptography`), poison-free TBS. |
| `run.sh` | воспроизводимый прогон; сравнивает фактические rc с ожидаемыми, падает при сбое. |
| `transcript.txt` | зафиксированный вывод одного реального прогона. |

## Команда запуска

```bash
cd evidence/P8/20261130T144219Z-p8c-264-sct-signature-verify
bash run.sh                    # полный прогон (падает при любом отклонении rc)
python3 test_sct_verify.py     # unittest-харнесс
python3 test_sct_vectors.py    # независимые векторы
```

## Версии

- Python 3.12.3
- cryptography 41.0.7
- OpenSSL 3.0.13 (30 Jan 2024)

## Exit codes по случаям

| # | Случай | Ожидаемый статус | rc |
|---|---|---|---|
| 0 | валидный SCT, x509 | VALID | 0 |
| 1 | валидный SCT, precert | VALID | 0 |
| 2 | другой публичный ключ журнала | LOGID_MISMATCH | 2 |
| 3 | изменённая подпись (log_id не тронут) | SIGNATURE_INVALID | 3 |
| 4 | подделка: чужой ключ + скопированный log_id | SIGNATURE_INVALID | 3 |
| 5 | отсутствие SCT | NO_SCT | 1 |
| 6 | повреждённый SCT | MALFORMED | 4 |
| 7 | неподдерживаемый алгоритм подписи | UNSUPPORTED | 5 |
| 8 | встроенный SCT присутствует, но неподдерживаемый | UNSUPPORTED | 5 |

Код 6 — ошибка использования/ввода-вывода.

## Независимая перепроверка

`crosscheck_openssl.py` сверяет log_id (`openssl pkey` + `sha256sum`) и
ECDSA-SHA256 подпись (`openssl dgst -sha256 -verify`) → оба прохода PASS.

`test_sct_vectors.py` — второй независимый оракул (см. выше): подписываемые
байты собраны вручную, poison-free TBS получен независимо, подписи — openssl.
Отрицательные случаи доказывают отказ для прежнего (не-RFC) формата.

## SHA

sha256 файлов (см. также `transcript.txt`):

```
7fac2b00da0d193c38f914f846d96a28c9304d616fea8496b5212390bd30a6db  sct_rfc6962.py
8fb1a1e052a711d92c10db3648004ed59f1bcc458f0b855337ff14d9cdf52549  sct_tool.py
aa434e7bd3eab3a266cf86cc4a1046687986c622ad07c1750e91fcedaf8ca1e4  test_sct_verify.py
a77f5779acc34813a78b2ce139884a167f5d0eb9a99b688b0081de50f772c8d7  test_sct_vectors.py
ce7131000cf16a99067b164f70496d7bfd43686337c8d73c14d21ff71f4de37e  crosscheck_openssl.py
747142d4194bb07888d1c37242a29f05e35bc8ce965b1507a9456cb78ee6859a  run.sh
```

Git commit SHA: указывается в отчёте PR #265 (файл не может содержать SHA
собственного коммита).

## Диспозиция

Все три блокера отчёта #266 закрыты: uint24-длины DER, poison-free TBS,
независимые офлайн-векторы для x509 и precert (включая отказ прежнего формата).
Попутные замечания (миллисекунды, rc-сравнение и отказ run.sh при сбое,
встроенный SCT present→UNSUPPORTED) также устранены. Прогон `bash run.sh`
завершается нулём, при отклонении любого rc — ненулевым кодом.

**Границы (честный статус):**
- `oidc_trust_confirmed=false`. Успех теста НЕ подтверждает production CT или OIDC.
- Доверенный публичный CT log key в рабочем контуре по-прежнему отсутствует
  (#243 §41); его получение — мутация прода под sign-off, вне этого PR.
- Тестовые ключи/якоря одноразовые и в рабочую конфигурацию (`v1/manifest.json`,
  `trusted-root.json`, gates) НЕ добавляются.
- Только локальный стенд; без GHCR, внешнего issuer, dispatch, изменений кластера
  или live-выдачи. Без прод-изменений и новой цепочки ревью (#267).
