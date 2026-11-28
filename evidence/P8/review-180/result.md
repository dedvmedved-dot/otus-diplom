# Review #180 — исправление #179 принято

Проверен head PR #167 `eefe3c28323d4621a6ad273a622b07406596ff56`, целевой loader — cosign v3.1.3 linux/amd64. Блокер #178 снят; это решение о читаемости ключа, не разрешение на выпуск.

В `_decode_rsa_public_key` только E передаётся с `max_bytes=8`. В сочетании с проверками знака, ненулевого значения и минимального DER это даёт 1…2^63−1. N сохраняет проверки положительности и минимальности без ограничения Go int. Сверено с Go 1.26.0: `src/crypto/x509/parser.go` (`parsePublicKey`) и `src/vendor/golang.org/x/crypto/cryptobyte/asn1.go` (`ReadASN1Integer`, `asn1Signed`).

Повторный прогон: `offline.log` — 227 OK; `cosign.log` — 17 OK, 0 skip. Один и тот же RSA E=2^63 отвергают декодер и реальный loader (проверка сообщения `invalid RSA public exponent`); позитивный RSA-2048 с E=65537 принят декодером. P-256 и загрузка согласованной пары signing-config/root проходят. `syntax.log` — VERIFIED: admission → test → preflight → release, 29 шагов release, 109 выражений.

`PINNED_TOOLS_SHA=365464c39e9244414a01ce9dd8d1beefd6cadf46`; `PINNED_SOURCE_SHA=4c09d6b4a85e2d021516244988f48b92eade7acf`. Шаблон и опубликованный workflow имеют один Git blob `100eca2bb34041064d2539e7c5eeeb2ee66840b0` и SHA-256 `77451220f6f2e52d912f34e6598fab45631099decbcd22cb6852c61b4edbb9a4`. Доверие OIDC не подтверждалось. Без merge, подписи и release.
