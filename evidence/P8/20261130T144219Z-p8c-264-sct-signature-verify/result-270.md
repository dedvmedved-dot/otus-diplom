# P8C #270 — проверка встроенного SCT в конечном сертификате (offline)

Role: engineer (hermes-5.187.1.37-engineer). UTC 2026-11-30.

Основание: задание #270. База — PR #265, коммит `0619b45f38a985a919da7360ba13f645c6f7f356`,
в котором embedded SCT-список явно давал `UNSUPPORTED` (review #268). Настоящий результат —
следующий отдельный шаг: реализована и воспроизводимо проверена проверка *встроенного*
SCT в конечном сертификате для обычного прямого issuer. Задачу #267 не переоткрывал;
продолжение review #268 не открывал.

## За владельца

Реализацию embedded-SCT-проверки веду в той же канонической директории SCT-верификации
`evidence/P8/20261130T144219Z-p8c-264-sct-signature-verify/` (именно её правил review #268
in-place), чтобы не плодить вторую копию реализации. Отдельная задача #270 — отдельный
результат с собственными evidence-файлами (`transcript-270.txt`, `result-270.md`) и
собственным SHA, без изменения замороженных файлов #264/#267 (`result.md`, `transcript.txt`
не тронуты). Отдельная ветка `engineer/270-embedded-sct-verify` и отдельный PR.

## Что сделано

RFC 6962 §3.2/§3.3: встроенный SCT — это **precert entry**. Журнал подписал
`PreCert = issuer_key_hash(issuer SPKI) + tbs_certificate`, где `tbs_certificate` — это
TBSCertificate конечного сертификата **без** SCT-списка расширения (в precert на его месте
стоял poison). Реализовано:

1. `sct_rfc6962.py`
   - `_strip_extensions_from_tbs()` — обобщение вычищения расширения из TBS;
   - `strip_poison_from_tbs()` (сохранено, поведение идентично) и новое
     `strip_sct_list_from_tbs()`;
   - `decode_embedded_sct_list_extn()` — раскрытие `SignedCertificateTimestampList ::=
     OCTET STRING` (extnValue → внутренний OCTET STRING → TLS-список);
   - `extract_sct_list_from_cert_der()` — извлечение списка SCT из DER сертификата;
   - `verify_embedded_sct_list(public_key, cert_der, issuer_public_key)` — проверка каждого
     SCT как precert entry (issuer_key_hash + TBS без SCT-списка).
2. `sct_tool.py`
   - `gen-embedded` — детерминированный фикстур (precert + SCT + конечный сертификат с
     встроенным SCT; один leaf-ключ, один serial, одно окно валидности);
   - embedded-путь в `verify` (`--entry-type x509` без `--sct`): требует `--issuer-cert`
     для не-self-issued сертификата, для self-issued берётся собственный ключ.
3. `test_sct_embedded.py` (новый) — positive + negative + структурные инварианты.
4. `crosscheck_openssl.py` — добавлен entry-type `embedded` (openssl-кросс-проверка).
5. `run.sh` — embedded-фикстуры, per-case exit codes, openssl-кросс-проверка, запуск нового
   harness'а, SHA всех файлов.

Регрессии detached SCT сохранены: `test_sct_verify.py` (10 тестов) и `test_sct_vectors.py`
(10 тестов) проходят без изменений их логики (удалён только устаревший
`test_case8_embedded_sct_present_but_unsupported`, т.к. #270 меняет это поведение; embedded
тесты вынесены в отдельный файл).

## Команды и exit codes

Воспроизводимый прогон: `bash run.sh` (в `evidence/P8/20261130T144219Z-p8c-264-sct-signature-verify/`).

| случай | ожидаемый rc | статус |
|---|---|---|
| valid-x509 | 0 | VALID |
| valid-precert | 0 | VALID |
| wrong-key | 2 | LOGID_MISMATCH |
| tampered-signature | 3 | SIGNATURE_INVALID |
| forged-logid-wrong-sig | 3 | SIGNATURE_INVALID |
| no-sct | 1 | NO_SCT |
| malformed-sct | 4 | MALFORMED |
| unsupported-algo | 5 | UNSUPPORTED |
| **embedded-valid** | **0** | **VALID** |
| **embedded-wrong-key (замена ключа журнала)** | **2** | **LOGID_MISMATCH** |
| **embedded-tampered-sig (изменение подписи)** | **3** | **SIGNATURE_INVALID** |
| **embedded-unsupported (неподдерживаемая форма)** | **5** | **UNSUPPORTED** |
| **embedded-no-sct (отсутствие SCT)** | **1** | **NO_SCT** |

Требуемые заданием исходы выполнены: корректная подпись precert проходит (rc 0); замена
ключа журнала (rc 2), изменение подписи (rc 3) и отсутствие SCT (rc 1) не проходят;
неподдерживаемые формы явно отклоняются (rc 5 — неподдерживаемый hash-алгоритм).

Отдельные harness'ы: `test_sct_verify.py` (10/10 OK), `test_sct_embedded.py` (7/7 OK),
`test_sct_vectors.py` (10/10 OK). Openssl-кросс-проверка: x509 PASS, precert PASS,
embedded PASS (публичный ключ журнала задаётся независимо — отдельный PEM, приватный ключ
верификатору не передаётся).

## SHA

SOURCE_SHA (коммит источника): `c1311a7006e64d0d4e17b2cf83fff3e9cd0b543a`

SHA-256 файлов (из `transcript-270.txt`):

```
ef0d89e2074c0b0d337b2a488a64cb67c835a5db6328278af2edb5a7848e4c29  sct_rfc6962.py
965ffdd40c0f312bf795594e40f670a4b328e049c79a44dc390a105f9727102c  sct_tool.py
9e4e9f6aed6876525dbe312c2e18f803e302488838871130c955013d3c3ad106  test_sct_verify.py
53cdd66ce81fc7e91a760d0fd9ce31d6a050784f48bb35be01651aae9a112da8  test_sct_embedded.py
a77f5779acc34813a78b2ce139884a167f5d0eb9a99b688b0081de50f772c8d7  test_sct_vectors.py
cae0d3b8b0dc452ce5baa034a85d61eaf3a6a6b771bf43224c717523f601bcb4  crosscheck_openssl.py
e69098af3fdb1c734714ebb3be2ee01d5525967d9b30a552b2c1e47f4837464a  run.sh
```

## Ограничения / безопасность

Только одноразовые локально сгенерированные ключи. Без публикации, dispatch, мутации
прода и изменения рабочих якорей. Верификация ведётся только по публичному ключу журнала;
приватный ключ журнала используется исключительно для локальной генерации тестового SCT.

## Транскрипт

Полный вывод прогона: `transcript-270.txt` (rc прогона = 0).
