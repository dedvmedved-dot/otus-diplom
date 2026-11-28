# Architect review #178 — changes requested

PR #167, проверенный head `4cf50dda436f475dd829e17d29af0f74b6e06cf5`.

Повторный прогон: 225 offline OK, 16 cosign v3.1.3 OK без пропусков, syntax VERIFIED (4 jobs, 29 release steps, 109 expressions). Позитивный P-256 сохранён. Проверены сравнение AlgorithmIdentifier, разбор календарной даты, обязательный RSA NULL и различение отсутствия, пустого значения и явного JSON null для всех четырёх полей. Приведённые в #177 три отрицательных примера покрыты runtime-тестами, но не доказывают эквивалентность для всего RSA-профиля.

Блокер по чтению кода: `portal/tools/forgejo_lock_gate.py`, `_decode_rsa_public_key`. Для `N` и `E` используется одна проверка положительного DER INTEGER без верхней границы. Между тем в Go 1.26.4 (`crypto/x509/parser.go`, `parsePublicKey`), которым собран проверенный cosign linux/amd64, `N` декодируется как `big.Int`, а `E` — как `int`. Значения `E` вне диапазона положительного Go int не должны считаться читаемыми. Вывод из исходников, не из дополнительного прогона loader на этом случае. Исправить проверку только для `E`, добавить парную регрессию offline/loader и положительный контроль RSA. Это проверка чтения ключа, не его подписи.

`PINNED_TOOLS_SHA=93cc676e967b4f89def9e7285b7749d9a95b0fa7`; workflow git blob `8bbc3a3795f7d29c763c397d36e65b890273ad73`, SHA-256 `f9b08378d187cd0ddcc01a57259ed77444379f0de288743a2a947319ad8cbcdf`. `needs` сохраняет admission → test → preflight → release. Merge, подпись и release не выполнялись. Требуется новый head на review.
