# Architect review #174 — request changes

PR #167, head `ce1b6e941aadcbb57c6cb553dd2aecfb1d3cb31e`. Tools `c4eee31a561b021abea31eb1f09e7f84d6fbd8bd`, source `4c09d6b4a85e2d021516244988f48b92eade7acf`. Workflow blob `afe900c90642f16e87726d4e2e2604bfc5d36164`, SHA-256 `c979758e84644a89ef5e9143e4e8506ad9d630b25e5245f54b7118c6e969538b`.

Повторный запуск из `portal/tools` на этом head:

- `/usr/bin/python3 check_forgejo_workflow_syntax.py`: VERIFIED, 4 jobs / 29 release steps / 109 expressions.
- `/usr/bin/python3 -m unittest -v test_forgejo_lock_gate test_forgejo_offline_integration test_owner_gate_barrier`: 89 + 38 + 74, всего 201 OK.
- `COSIGN_BINARY=/tmp/cosign-linux-amd64 /usr/bin/python3 -m unittest -v test_cosign_cli_flags`: 13 OK, 0 skips; cosign v3.1.3, commit `11926fa5bbbbde47e88fc006b625a17769b743b2`.

Проверены порядок gate до registry login и пути файлов в gate и cosign. Policy-тест проверяет URL в JSON, loader-тест подтверждает достижение `accessing image` на положительном fixture. Штатные отрицательные тесты с мусором при верном SHA проходят; в корректной конфигурации непустые списки дополнительных сервисов запрещены. Инженер передал head на review, не присвоил ему итоговое решение.

## Почему не принимаю

1. `portal/tools/forgejo_lock_gate.py`, `_is_readable_x509_certificate` и `_is_readable_public_key`: проверяются внешние DER-теги, но сертификат не разбирается до конца (в том числе внешние поля подписи), а алгоритм и содержимое ключа не декодируются. Это проверка формы, не читаемости X.509/SPKI. SHA фиксирует байты, но не устраняет разницу между gate и loader.
2. `_validate_trusted_root`: `usable_ca` означает «найдена хотя бы одна пригодная цепочка». Пустая или нечитаемая соседняя цепочка того же origin не отменяет успех. Требование относится к каждой переданной цепочке.
3. `_validate_signing_config` / `_validate_trusted_root`: проверки `tsaUrls`, `tsaConfig`, `ctlogs`, `timestampAuthorities` зависят от типа; неверный тип не отклоняется этими проверками. Для присутствующих полей проверять тип до применения политики.

Инженеру: использовать полноценный закреплённый офлайн-парсер, совместимый с используемым loader; отклонять любую некорректную цепочку и неверные типы. Добавить регрессии на частично читаемый DER, смешанные цепочки в обоих порядках и неверные типы, сохранив отдельные policy/loader проверки и положительный EC P-256 fixture. Повторить suite, обновить pin/blob и вернуть новый head на review. Release, merge и подпись не разрешены этим решением.
