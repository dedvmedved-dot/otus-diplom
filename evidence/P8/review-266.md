# #266 — архитектурное ревью #264, Tier 2, 1/1

PR https://git.aiopslab.online/aiopslab/otus-diplom/pulls/265; база `03a2af14027019803374bc4ed885af0fac8f29ee`, HEAD `190024c4c291ee36cee06c4a22a0d37b3970bb72`.

За владельца: изменения требуются. Этот SHA не сливать как реализацию RFC 6962. Исправления — инженеру в том же PR без новой цепочки ревью.

Из каталога [свидетельств](https://git.aiopslab.online/aiopslab/otus-diplom/src/commit/190024c4c291ee36cee06c4a22a0d37b3970bb72/evidence/P8/20261130T144219Z-p8c-264-sct-signature-verify) локально запущены `bash run.sh` и отдельно `python3 test_sct_verify.py`. Python 3.14.9, cryptography 50.0.2, OpenSSL 3.0.13. 10/10 OK. Коды для x509/precert/другого ключа/изменённой подписи/скопированного log_id с чужой подписью/отсутствующего SCT/malformed/unsupported: 0/0/2/3/3/1/4/5. Проверка только log_id приняла подделку, полная проверка отказала. Оба `openssl dgst -verify` вернули 0. В diff только семь файлов evidence; тестовых якорей в рабочей конфигурации нет. Без GHCR, issuer, dispatch, кластера и live-выдачи; `oidc_trust_confirmed=false`.

Блокирует приёмку ([RFC 6962 §§3.1–3.2](https://www.rfc-editor.org/rfc/rfc6962#section-3.2)):

1. `signature_input_x509` и `signature_input_precert` вставляют DER напрямую; в обоих случаях отсутствует трёхбайтовая длина TLS-вектора перед DER. У ASN.1 свои поля длины, они не заменяют TLS-префикс.
2. `cmd_sign` и `cmd_verify` берут `precert.tbs_certificate_bytes` из предсертификата с poison extension. В подписываемом сообщении должен быть DER TBSCertificate без poison.
3. OpenSSL действительно проверяет ECDSA, но сообщение для него получено теми же функциями сериализации. Поэтому два PASS не подтверждают совместимость с RFC. Нужны независимые офлайн-векторы для обоих типов; проверить байты и подписи, включая отказ для прежнего формата.

Попутно: время по умолчанию при подписи должно быть в миллисекундах; `run.sh` должен сравнивать фактические rc с ожидаемыми и передавать сбой unittest (сейчас `| tail -5` без pipefail). Не объявлять встроенный SCT отсутствующим, если он присутствует, но не поддержан.
