# Независимый канал сверки отпечатков (спецификация п.5)

Роль: engineer. Статус: подготовка (live BLOCKED).

## Правило

Ожидаемые отпечатки публичных якорей НЕ берутся с `trust`-ingress (это
передающий канал, а не источник доверия). Источник — **ранее закреплённый**
корень: доверенный реестр ключей или проверенные метаданные private TUF,
подписи которых сверяются от уже закреплённого корня (#162). Копия хеша
скачанного PEM на другой странице подтверждением НЕ является.

## Защищённая запись

`expected-fingerprints.pinned.json` — запись, доступная коннектору НЕЗАВИСИМО
от `trust`-ingress (отдельный канал/хранилище, не тот же ingress). Формат:

```json
{
  "source": {
    "id": "<trusted-registry-or-private-TUF-metadata-id>",
    "version": "<metadata-version>",
    "pinned_root_fingerprint": "<sha256 of the previously-pinned root>"
  },
  "anchors": [
    {"role": "fulcio-root-ca",         "fingerprint_sha256_der": "<64-hex>"},
    {"role": "fulcio-intermediate-ca", "fingerprint_sha256_der": "<64-hex>"},
    {"role": "rekor-public-key",       "fingerprint_sha256_der": "<64-hex>"}
  ]
}
```

Поля `source.id`, `source.version`, `source.pinned_root_fingerprint` и все
`fingerprint_sha256_der` заполняются ТОЛЬКО из доверенного источника после
bootstrap. Пока они пусты — **BLOCKED**: доверие при первом обращении не
устанавливается (no TOFU).

## Сверка (live, после ответа владельца)

1. Скачать якоря с `https://trust.<contour>/anchors/<version>/` (без `-k`).
2. Проверить цепочку Fulcio и соответствие открытого ключа Rekor действующему
   журналу.
3. Сравнить DER-отпечатки каждого якоря с `expected-fingerprints.pinned.json`.
4. Расхождение любого отпечатка или отсутствие доверенного источника =>
   ненулевой код / BLOCKED (не ACCEPT).
