# 41 — CT provenance: доверенный публичный CT log key (P8C #242, п.1)

Роль: engineer. Фиксирует ТРЕБОВАНИЕ и структуру provenance доверенного CT log key.
Ключ здесь НЕ получен — это честный статус, а не ослабление.

## Почему нужен CT log key

По исходному коду cosign v3.1.3 (`pkg/cosign/verify.go`) keyless-верификация при
`IgnoreSCT=false` (значение по умолчанию) ТРЕБУЕТ один SCT сертификата. Пустой
`ctlogs` в trusted-root этого не отменяет; приватный Rekor его НЕ заменяет — Rekor
и CT log выполняют разные функции (журнал прозрачности vs Certificate Transparency).

Приватный контур (#172/#174) разворачивает ТОЛЬКО Fulcio + Rekor + Trillian:
`ctlogs: []`, `timestampAuthorities: []`, Fulcio `disable_ct_log: true`. Значит,
штатная keyless-верификация без SCT невозможна, а флаги обхода
(`--insecure-ignore-sct` / `IgnoreSCT=true`) запрещены (п.4 «Никаких CT bypass»).

## Текущее состояние якорей v1

`v1/manifest.json` содержит роли `fulcio-root`, `fulcio-intermediate`, `rekor`.
Роли `ctlog` НЕТ. Rekor `logId.keyId` (`BLaCqgvJ…`) — это ключ Rekor, он НЕ
подменяет CT trust (п.1 «Rekor key не подменяет CT trust»).

## Конфликт с гейтом #179 (необходимо снять)

Гейт `forgejo_lock_gate.py` (tools #179 `365464c3…`) в `verify_keyless_trust_config`
явно ЗАПРЕЩАЕТ непустой `ctlogs` в trusted-root (review #172 item 1: «forbid
unapproved ADDITIONAL services»). Чтобы ввести доверенный приватный CT log, гейт
должен быть согласованно изменён: вместо «ctlogs пуст» — «ctlogs == ровно
закреплённый приватный CT log key» (по той же политике approved-origins/SHA-пина,
без ослабления). Это отдельное изменение verifier'а (п.2) и требует ревью.

## Структура provenance (что будет зафиксировано при получении ключа)

При получении доверенного публичного CT log key фиксируется:

| Поле | Что | Как |
|---|---|---|
| `role` | `ctlog` | имя роли в anchors/trusted-root |
| `SPKI` | DER SubjectPublicKeyInfo | файл `ctlog.pem` (spki-pem) |
| `derSha256Fingerprint` | `sha256(DER SPKI)` | openssl `dgst -sha256` |
| `logId.keyId` | `base64(sha256(DER SPKI))` | как для Rekor |
| `validFor.start` / `end` | период действия доверия | из ctlog bootstrap |
| `source` | где развёрнут ctlog / кто сгенерировал ключ | provenance-запись |
| `baseUrl` | одобренный приватный origin ctlog | как `rekor.sigstore.svc.cluster.local` |

Все три величины — SPKI, logId, период действия — записываются ОДНОВРЕМЕННО и
сверяются двумя источниками (каталог anchors на фиксированном коммите + live
`/.well-known/trust-anchors`), как уже сделано для v1 (no-TOFU).

## Путь получения (live, вне этого PR)

1. Развернуть приватный CT log (ctlog) в контуре — расширяет одобренный минимальный
   состав (#172/#174), требует пересмотра и sign-off (мутация прода).
2. Сгенерировать ключ ctlog офлайн (как fulcio/rekor в `bootstrap.md`), приватную
   часть — в Secret, публичную SPKI — в anchors.
3. Обновить гейт: разрешить ровно этот закреплённый ctlog key (вместо «ctlogs пуст»).
4. Обновить `v1/manifest.json` + `trusted-root.json` ролью `ctlog`.

## Вердикт п.1

CT log key НЕ получен (контур без CT; получение = мутация прода под sign-off).
До получения ключа и его верификации доверенный CT отсутствует — NO-GO сохраняется.
