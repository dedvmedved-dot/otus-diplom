# HTTPS-маршрут и публикация якорей private Sigstore — пакет IaC

Роль: engineer. Наряд #200 / задача #201 (спецификация
`docs/architecture/P8C_HTTPS_TRUST_200.md`). Статус: **подготовка** — применение
и live evidence **BLOCKED** до подтверждения контура владельцем (Единственный
вход владельца, #162 / PR #198). Пакет только готовит IaC, валидатор и тесты;
render НЕ выдаётся за развёртывание.

## Карта файлов

| Файл | Назначение |
|---|---|
| `profile.yaml` | Идемпотентный профиль конфигурации (параметры, БЕЗ секретов). `meta.state=blocked`; пустые DNS-цели/issuer — намеренно (BLOCKED). |
| `render.py` | Рендер шаблонов + `--plan` (STOP на пустом контуре/DNS/issuer, STOP на конфликте) + `--apply` (заблокирован до confirmed). |
| `templates/gateway.yaml.tpl` | Gateway Envoy (класс `eg`): ТОЛЬКО HTTPS 443, три listener'а с точными hostname, TLS Terminate → Secret `sigstore-tls`. |
| `templates/httproutes.yaml.tpl` | HTTPRoute по имени: fulcio/rekor/trust → свои Service; trust — только GET/HEAD `/anchors`. Нет trillian/БД/метрик/admin. |
| `templates/certificates.yaml.tpl` | cert-manager Certificate: точные SAN, issuerRef = разрешённый issuer, usage server auth. |
| `templates/dns-records.yaml.tpl` | Декларативные DNS-записи зоны demo-pak.test (BIND9 172.30.143.10): fulcio/rekor/trust, FQDN+TTL+тип. |
| `templates/trust-server.yaml.tpl` | Публикатор `trust` (nginx digest-pinned): ConfigMap якорей (заполняется при bootstrap) + nginx GET/HEAD-only + Service. |
| `anchors/manifest.schema.json` | Схема `/anchors/<version>/manifest.json` (роль/имя/формат/версия/SHA-256 + DER-отпечаток). |
| `anchors/README.md` | Раскладка якорей, неизменяемость, указатель версии, ротация, запрет возврата к отозванным ключам. |
| `anchors/independent-expected.md` | Независимый канал сверки отпечатков (п.5); no-TOFU. |
| `anchors/expected-fingerprints.pinned.json` | Защищённая запись ожидаемых отпечатков (пустая → BLOCKED). |
| `offline_verify.py` | Воспроизводимая офлайн-проверка пакета (см. ниже). |
| `rollback.sh` | Откат собственных ресурсов к сохранённой версии; общие ресурсы не трогает. |
| `plan-apply-verify-rollback.md` | Документированная последовательность. |

## Как это связано с пакетом sigstore (PR #184)

Пакет sigstore (Fulcio/Rekor/Trillian) — отдельный, на `manifests/sigstore/`
(PR #184, head `223f26aded5af5e3d6a38d2d73554d1ca3a62d11`). Этот пакет НЕ
подменяет его новым bootstrap; он только доводит HTTPS-маршрут и публикацию
якорей до спецификации. Имена/порты сервисов берутся из действующего
развёртывания: `fulcio` (port 80 → targetPort 5555), `rekor` (port 80 →
targetPort 3000) в namespace `sigstore`.

## Ключевые решения (без отклонений от спецификации)

- **HTTPS-only.** Gateway без HTTP-листенера; TLS Terminate на `sigstore-tls`;
  три listener'а с точными hostname → неизвестный host не попадает в backend.
- **Точные SAN.** `fulcio.<zone>`, `rekor.<zone>`, `trust.<zone>` в dnsNames
  Certificate; issuerRef — разрешённый issuer (пусто → plan STOP, самоподписанный
  обход запрещён). TLS CA ≠ Fulcio CA.
- **trust — статика.** Только GET/HEAD по `/anchors`; якоря неизменяемы, манифест
  с SHA-256 файла + отдельным DER/SHA-256 отпечатком; `current-version` — только
  после проверки полного набора.
- **Независимый канал.** Отпечатки сверяются с `expected-fingerprints.pinned.json`
  (доверенный источник), НЕ копией хеша со страницы trust; нет доверенного
  источника — BLOCKED (no-TOFU).

## Офлайн-проверка (воспроизводимая)

```sh
python3 offline_verify.py
```

Проверяет на текущем HEAD (без сети, без кластера): PROFILE, RENDER (структурный
контракт на fixture-профиле), RENDER_STRUCT, ROUTES (точная маршрутизация),
PLAN_EMPTY (пустой контур/DNS/issuer → STOP), PLAN_CONFLICT (конфликт → STOP),
FOREIGN_CA (чужой issuer → отказ), ANCHORS_MANIFEST (схема + SHA-256 + DER),
MODIFIED_ANCHOR (подмена файла → отказ), ROLLBACK (только свои ресурсы),
SECRET_SCAN (нет PEM/ключей/JWT/token). Exit 0 = PASS; live — BLOCKED отдельно.

## Чего здесь НЕТ (намеренно)

- Реальных корней/сертификатов/приватных ключей, секретов, JWT, токенов, kubeconfig.
- Merge в main, dispatch/rerun, выпуск B, изменение admission-политики.
- Подмены отсутствующего Sigstore новым bootstrap.
