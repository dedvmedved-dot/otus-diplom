# P8C #201 — HTTPS-маршрут и публикация якорей private Sigstore: результат

Роль: engineer (Hermes). Основание: наряд #200 / задача #201, спецификация
`docs/architecture/P8C_HTTPS_TRUST_200.md` (PR #202, head
`d7f59b3c69114c8e8f3ced6d9817e636bde2243e`).
База: `main` @ `53dcd7fc91e53979df687f43578bd75e0ff9c9cc`.

NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR (этот файл предшествует
своему коммиту и не может содержать собственный SHA).

## Что сделано (часть (а): что инженер реализует сам, без ручного оператора)

Новый пакет IaC `manifests/sigstore-https-trust/` — HTTPS-маршрут (Gateway/
HTTPRoute/cert-manager) и публикация публичных якорей (trust) для private
Sigstore, строго по спецификации п.1–5. Пакет только готовит IaC/валидатор/тесты;
применение и live evidence — BLOCKED (контур/ответственный за TLS не подтверждены
владельцем, #162 / PR #198).

1. **Идемпотентный профиль + plan→apply→verify→rollback** (`profile.yaml`,
   `render.py`, `plan-apply-verify-rollback.md`). Параметры: контур, имена/порты
   сервисов из действующего развёртывания (fulcio:80→5555, rekor:80→3000, ns
   `sigstore`), класс/listener входа (`eg`), issuerRef, ссылки на штатные
   хранилища. Без значений секретов. `render.py --plan` показывает изменения и
   STOP: пустой контур/DNS/issuer (rc=2), конфликт с существующим ресурсом
   (rc=3), apply при `meta.state != confirmed` (rc=4).

2. **DNS-имена** `fulcio`/`rekor`/`trust` в согласованной зоне demo-pak.test
   (A/AAAA/CNAME, FQDN+TTL фиксированы, видимость — согласованный сегмент).
   HTTPS:443 маршрутизирует по имени; `trust` — только статические публичные
   файлы GET/HEAD. Trillian/БД/метрики/admin не экспортируются; неизвестный host
   не попадает в backend (точные hostname на listener'ах, нет wildcard, нет
   HTTP-листенера).

3. **TLS** на штатном gateway (Envoy, класс `eg`), автоматическая выдача cert-
   manager для точных SAN (`fulcio/rekor/trust.<zone>`), issuerRef = разрешённый
   issuer (пусто → STOP; самоподписанный обход запрещён). TLS CA ≠ Fulcio CA.
   Ключи — в штатном Secret `sigstore-tls`, в Git не попадают.

4. **Публикация якорей** `/anchors/<version>/`: неизменяемые файлы + манифест
   (роль/имя/формат/версия/SHA-256 файла + отдельный SHA-256 DER сертификата /
   DER-SPKI ключа; схема `anchors/manifest.schema.json`). Указатель
   `current-version` — только после проверки полного набора; перекрытие версий
   при ротации и запрет возврата к отозванным ключам — документированы.

5. **Независимый канал** (`anchors/expected-fingerprints.pinned.json` +
   `independent-expected.md`): ожидаемые отпечатки из доверенного источника
   (реестр ключей / private TUF от ранее закреплённого корня); нет доверенного
   источника — BLOCKED (no-TOFU). Запись доступна коннектору независимо от
   trust-ingress.

## Офлайн-проверка (BLOCKED live отдельно)

`python3 manifests/sigstore-https-trust/offline_verify.py` — 11 проверок PASS
(exit 0): PROFILE (state=blocked), RENDER (5 файлов/10 ресурсов, fixture),
RENDER_STRUCT (контракт Gateway/HTTPRoute/Certificate/DNS/trust), ROUTES (точная
маршрутизация, unknown host без backend), PLAN_EMPTY (пустой контур/DNS/issuer →
STOP rc=2), PLAN_CONFLICT (конфликт → STOP rc=3), FOREIGN_CA (чужой issuer →
отказ), ANCHORS_MANIFEST (схема+SHA-256+DER), MODIFIED_ANCHOR (подмена файла →
отказ), ROLLBACK (только свои ресурсы), SECRET_SCAN (нет PEM/ключей/JWT/token).

## Границы

Без bootstrap, live-проверки, merge/main, dispatch/rerun, выпуска B и изменения
admission-политики. Подмена отсутствующего Sigstore новым bootstrap не
выполняется. Реальных корней/ключей/секретов/JWT в коммите нет. ACCEPT ставит
только архитектор по конкретному SHA после проверки всех live-условий.
