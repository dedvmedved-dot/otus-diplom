# HTTPS Fulcio/Rekor + публикация проверяемых trust anchors (spec #200)

Роль: engineer. Наряд #203 (спецификация `docs/architecture/P8C_HTTPS_TRUST_200.md`,
PR #202 @ `d7f59b3c69114c8e8f3ced6d9817e636bde2243e`). Статус: **ПОДГОТОВКА** —
профиль и офлайн-проверки готовы; применение и live evidence — **BLOCKED** до
ответа владельца в PR #198 (контур + ответственный за TLS).

Этот пакет — надстройка над приватным Sigstore (PR #184,
`manifests/sigstore/`). Он НЕ создаёт новый Sigstore и НЕ подменяет bootstrap;
он только добавляет HTTPS-маршрут (п.2/п.3) и публикацию публичных якорей
(п.4/п.5) поверх уже согласованных Fulcio/Rekor/Trillian.

## Единственный вход владельца (BLOCKED)

До ответа владельца в PR #198 параметры контура НЕ известны. Профиль
параметризован `circuit.yaml` (см. `circuit.yaml.example`) и fail-closed: любой
плейсхолдер `<...>` или отсутствующее значение -> STOP. НЕ выводить согласие из
наличия доступа к кластеру.

## Что делает профиль (п.1)

Единый профиль `circuit.yaml` + одна документированная последовательность
`plan → apply → verify → rollback`. Параметры: подтверждённый контур, имена
сервисов/портов действующего развёртывания (PR #184), класс/listener входа,
issuerRef, политика доступа/продления, видимость. **Без значений секретов.**

`plan` показывает изменения и прекращает работу (STOP, ненулевой код) при:
- пустом/неподтверждённом входе (плейсхолдер в `circuit.yaml`);
- несовпадении контекста (FQDN вне подтверждённой DNS-зоны);
- конфликте с существующим ресурсом (hostname уже занят чужим Gateway/HTTPRoute/Ingress).

Повторный `plan` без изменений — «no changes» (идемпотентность). Профиль НЕ
подменяет отсутствующий Sigstore новым bootstrap: Services `fulcio`/`rekor`
приходят из действующего развёртывания PR #184.

## Имена и маршрутизация (п.2)

- Имена `fulcio`, `rekor`, `trust` заводятся в согласованной зоне (`dns_zone`) как
  A/AAAA/CNAME по типу адреса (записи в `circuit.dns`, TTL фиксируется).
- HTTPS:443 маршрутизирует по имени к соответствующему Service:
  `fulcio.<contour>` -> Service `fulcio`, `rekor.<contour>` -> Service `rekor`,
  `trust.<contour>` -> Service `trust` (только `/anchors/`).
- `trust` отдаёт ТОЛЬКО статические публичные файлы через GET/HEAD; метод-запрет
  на сервере (nginx: не-GET/HEAD -> 405), HTTPRoute `matches` явно задаёт
  `method: GET` + `method: HEAD`, маршрут ограничен префиксом `/anchors/`.
- НЕ экспортируются Trillian, БД, метрики, административные сервисы (в маршруте
  их нет; NetworkPolicy закрывает ingress).
- Неизвестный host НЕ попадает в backend: у Gateway listeners задан точный
  `hostname`, HTTP-route без совпадения hostname не матчится.
- HTTP **отключён**: у Gateway ТОЛЬКО HTTPS-слушатели (порт 443), порта 80 нет.
- Видимость клиентов ограничена согласованным сегментом (`circuit.visibility`,
  валидный CIDR) через Envoy Gateway `SecurityPolicy` — политику АВТОРИЗАЦИИ с
  запретом по умолчанию (`authorization.defaultAction: Deny`) и разрешением
  согласованного CIDR (`rules[].principal.clientCIDRs`), а НЕ устаревший
  `spec.ipBlock` (не существует в CRD целевой версии v1.9.1). Адрес клиента
  сохраняется через `ClientTrafficPolicy` (`clientIPDetection`, способ из
  `circuit.client_ip_detection`); предпосылки сохранения адреса — отдельно
  (BLOCKED до топологии LB в #198). backend `namespace` сервиса учитывается
  (cross-namespace -> `namespace` в backendRef + ReferenceGrant).

## TLS (п.3)

- TLS терминируется на штатном Gateway (Envoy Gateway, GatewayClass из
  `circuit.gateway_class`), сертификаты — cert-manager `Certificate` (3 шт.:
  fulcio/rekor/trust), `dnsNames` = точные FQDN, `issuerRef` = назначенный
  владельцем issuer (`circuit.issuer`).
- Закрытые ключи создаются и остаются в штатном хранилище (cert-manager Secret);
  в Git их нет.
- Продление: `duration`/`renewBefore` из `circuit.tls_renewal`. Сигнал ошибки —
  статус `Certificate` (Ready=False); адресат — ответственный за TLS (владелец).
- Если разрешённого issuer/прав автоматики нет — STOP с конкретной причиной
  (fail-closed в `profile.py render`), самоподписанный обход НЕ создаётся.
- TLS CA НЕ используется как Fulcio CA (разные материалы: TLS-сертификат от
  cert-manager, Fulcio CA — из bootstrap PR #184).

## Публикация trust anchors (п.4)

Из авторитетного хранилища действующего private Sigstore извлекаются **ТОЛЬКО
публичные** материалы (НЕ ключи из TLS-handshake, НЕ публичный Sigstore):
- Fulcio root (X.509 PEM);
- Fulcio intermediate (X.509 PEM);
- ключ Rekor (PEM SubjectPublicKeyInfo, публичный).

Они публикуются по `/anchors/<version>/` как неизменяемые файлы + манифест:

```
/anchors/
  current.json                    # указатель текущей версии
  v1/
    fulcio-root.pem
    fulcio-intermediate.pem
    rekor.pem
    manifest.json                 # роль/имя/формат/версия/SHA-256 файла +
                                  # отпечаток SHA-256 DER сертификата / DER-SPKI ключа
```

`manifest.json` (mediaType `application/vnd.otus-diplom.sigstore-anchor-manifest+json;version=1`):

| Поле | Значение |
|---|---|
| `anchors[].role` | `fulcio-root` / `fulcio-intermediate` / `rekor` |
| `anchors[].name` | имя файла |
| `anchors[].format` | `x509-pem` (Fulcio) / `spki-pem` (Rekor) |
| `anchors[].sha256` | SHA-256 файла (целого PEM) |
| `anchors[].derSha256Fingerprint` | SHA-256 DER сертификата / DER-SPKI ключа |
| `revoked` | отпечатки/роли, отозванные — публиковать ЗАПРЕЩЕНО |
| `overlapWith` | версии, остающиеся валидными при ротации |
| `independentSource` | id/version независимого источника (документация; отпечатки — в ОТДЕЛЬНОЙ доверенной записи, не в манифесте) |

Правила:
- Указатель `current.json` обновляется ТОЛЬКО после проверки ПОЛНОГО набора
  (все SHA-256 + DER-отпечатки + независимый источник + цепочка root->intermediate).
- При ротации публикуется новая версия с `overlapWith` на прежнюю; возврат к
  версии с отозванными ключами ЗАПРЕЩЁН (валидатор отказывает).
- **Строгий публичный PEM** (#210 п.2, #215 п.3, #219 п.2): каждый файл разбирается
  РОВНО как один публичный объект требуемого типа (`CERTIFICATE`/`PUBLIC KEY`);
  лишнее содержимое (второй блок, хвост, комментарии), приватный ключ, неканоничный
  base64 -> STOP. DER проверяется КАНОНИЧНО во ВСЁМ объекте: каноничность base64
  (перекодировка == очищенный вход), РОВНО один DER SEQUENCE без остатка, минимальные
  длины каждого вложенного TLV (короткая форма для значения <128 и минимальное число
  октетов длинной формы — лишний ведущий нулевой октет отклоняется), минимальные
  INTEGER без избыточных ведущих байт, и подтверждение типа openssl (X.509 для
  `CERTIFICATE`, SubjectPublicKeyInfo для `PUBLIC KEY`, в т.ч. Rekor SPKI). Публикуются
  ТОЛЬКО каноничные публичные объекты, перекодированные из ПРОВЕРЕННОГО DER (никогда
  сырые байты файла).
- **Фактические байты всех публикуемых наборов** (#210 п.1, #215 п.2): проверяются
  файлы ТЕКУЩЕЙ версии И всех `overlapWith`-версий (SHA-256 канонического PEM +
  DER-отпечаток + цепочка root->intermediate по роли) против независимых
  отпечатков **по версии и роли** (каждая публикуемая версия обязана иметь
  предварительно доверенный pin). ConfigMap формируется ТОЛЬКО из уже
  проверенных канонических байтов. При отсутствии `--independent` или при
  отсутствии pin для какой-либо версии `render`/`plan` НЕ выдают применимый
  комплект (STOP).
- Публикуются только файлы, перечисленные в `anchors` манифеста (+ `manifest.json`
  и `current.json`), по allowlist имён (`fulcio-root.pem` / `fulcio-intermediate.pem`
  / `rekor.pem`); ConfigMap использует ПЛОСКИЕ ключи (без `/`) и `items`-проекцию
  томов. Приватные ключи / чужие блоки PEM отклоняются.
- Возврат к отозванному ключу запрещён по доверенной истории ВСЕХ опубликованных
  версий (текущей и overlap), дополненной независимым списком `revoked` из trusted
  record (#210 п.1). История сопоставляется И по отпечатку, И по роли (#215 п.1);
  повреждённая историческая запись — STOP, а не молчаливый пропуск её отзывов.
  Структура и тип/содержимое `revoked` каждой исторической записи (включая старые
  версии вне overlap) проверяются ДО агрегации: синтаксически корректная, но
  структурно повреждённая запись (пустой объект, `revoked` неверного типа) —
  диагностический STOP в `render` без ConfigMap (#219 п.1).

## Независимый канал (п.5)

Ожидаемые отпечатки берутся из исходного доверенного реестра ключей или
проверенных метаданных private TUF, со сверкой подписей от **ранее закреплённого**
корня. Это ОТДЕЛЬНАЯ доверенная запись `trusted record` (mediaType
`application/vnd.otus-diplom.sigstore-trusted-record+json;version=1`), передаваемая
в `profile.py verify --independent trusted.json` и привязывающая ВСЕ роли
(`fulcio-root` / `fulcio-intermediate` / `rekor`) **для КАЖДОЙ публикуемой версии**
(текущей и каждой `overlapWith`-версии), DER-отпечатки и (опционально) независимый
список отозванных отпечатков/ролей `revoked`. Отпечатки в записи ключуются по
версии (`pinnedFingerprints: {"v1": {role: fp}, "v2": {role: fp}, ...}`); отсутствие
записи для публикуемой версии — STOP до выдачи ConfigMap (#215 п.2). Манифест
якорей несёт только `independentSource.id/version` (документация) — отпечатки НЕ
берутся из проверяемого манифеста (эталон отделён от проверяемого артефакта).
Запись доступна коннектору независимо от `trust`-ingress. Копия хеша скачанного
PEM на другой странице НЕ является подтверждением. Нет предварительно доверенного
источника — **BLOCKED**: `verify` без `--independent` возвращает ненулевой код
(доверие при первом обращении НЕ устанавливается).

## Последовательность plan → apply → verify → rollback

Требуемое: `circuit.yaml` (подтверждён владельцем), каталог якорей `anchors/`,
`python3` + `pyyaml`.

### plan

```sh
python3 manifests/sigstore/https/profile.py plan \
  --circuit circuit.yaml \
  --anchors-dir anchors/ \
  --independent trusted.json \
  --inventory inventory.yaml
```

Показывает CREATE/UPDATE и останавливается (STOP) на пустом входе, несовпадении
контекста или конфликте. Повторный прогон — «no changes».

### render (валидация до применения)

```sh
python3 manifests/sigstore/https/profile.py render \
  --circuit circuit.yaml --anchors-dir anchors/ --independent trusted.json --out rendered.yaml
python3 manifests/sigstore/https/profile.py verify \
  --circuit circuit.yaml --anchors-dir anchors/ --independent trusted.json
```

`render` НЕ является развёртыванием; `verify` fail-closed (ненулевой код при
любом несоответствии якорей).

### apply (BLOCKED до ответа владельца; исполняется оператором)

```sh
kubectl apply -f rendered.yaml
# + DNS-записи circuit.dns (A/AAAA/CNAME) в согласованной зоне
```

Этим нарядом apply НЕ выполняется.

### verify (клиентская сторона, live BLOCKED)

После применения: DNS → ожидаемая цель; SNI/hostname и полная TLS-цепочка без
`-k`; read-only ответы API Fulcio/Rekor; загрузка всех якорей, проверка цепочки
Fulcio и соответствия ключа Rekor действующему журналу; совпадение независимых
отпечатков. Подмена одного файла обязана завершать проверку ненулевым кодом
(`profile.py verify`). Повторный `plan` не предлагает изменений.

### rollback (собственные DNS/route/публикация, БЕЗ удаления общих ресурсов)

```sh
kubectl delete -f rendered.yaml          # только объекты этого профиля
# DNS-записи circuit.dns — восстановить сохранённую исправную версию
# namespace sigstore и Service fulcio/rekor (PR #184) НЕ удаляются
```

Откат НЕ трогает общие ресурсы (namespace, Services PR #184, cert-manager issuer).

## Офлайн-проверки (воспроизводимые)

`python3 manifests/sigstore/https/offline_verify_https.py` (без сети/кластера),
прогоняет профиль ЧЕРЕЗ публичный CLI (render/plan/verify) и проверяет ГОТОВЫЙ
набор манифестов, а не только функции валидатора:

- `CIRCUIT_*` — подтверждённый контур проходит; плейсхолдер, невалидный CIDR
  видимости, не cert-manager issuer, неподдерживаемый способ client-IP-detection
  -> STOP (fail-closed).
- `RENDER_*` — Gateway 3×HTTPS (без HTTP) с точным hostname; 3 HTTPRoute;
  3 Certificate; trust GET/HEAD `/anchors/` только; ConfigMap с ПЛОСКИМИ ключами
  (без `/`); volume с `items`-проекцией; trust Service port из circuit;
  SecurityPolicy `authorization.defaultAction: Deny` + `clientCIDRs` (без
  `ipBlock`); ClientTrafficPolicy с `clientIPDetection`; обе политики валидны по
  закреплённой схеме CRD v1.9.1; managed-by label на всех объектах.
- `PLAN_*` — CREATE на пустом inventory; идемпотентность; STOP на чужом hostname;
  STOP на чужом владении (тот же identity без managed-by); STOP на чужом контуре;
  свой ReferenceGrant в backend-namespace не чужой + повторный plan «no changes»;
  серверный inventory (status/resourceVersion/uid/generation/clusterIP) -> «no
  changes» (сравниваются желаемые поля).
- `ANCHORS_*` — позитив + trusted record; чужой CA/чужой Rekor SPKI -> STOP;
  изменённый якорь -> STOP; отозванный ключ -> STOP; приватный ключ -> STOP;
  не-allowlist имя файла -> STOP; сломанный overlap -> STOP; ИЗМЕНЁННЫЕ байты
  overlap-версии -> STOP; второй PEM-блок / хвост после END -> STOP; возврат к
  отозванному отпечатку (по истории И по независимому `revoked` из trusted
  record) -> STOP.
- `CLI_*` — `profile.py render/plan/verify` по subprocess; `verify` без
  `--independent` -> ненулевой код; `render`/`plan` без `--independent` при
  заданном `--anchors-dir` -> ненулевой код (нет применимого комплекта); render
  по изменённому якорю -> STOP.
- `NEG_*` — неизвестный host (нет catch-all), лишние методы (нет POST/PUT/DELETE),
  непубличные endpoints (нет admin/БД/metrics/trillian), cross-namespace backend.
- `TLS_VS_FULCIO_SEPARATED` — TLS issuer (cert-manager) отделён от Fulcio CA.
- `SECRET_SCAN` — PEM/JWT/token отсутствуют.

Тестовые входы маркированы offline (фикстуры `offline.test`). Это НЕ live evidence.

## Чего здесь НЕТ (намеренно)

- Приватных ключей, секретов, JWT, kubeconfig, дампов Secret.
- Merge/main, dispatch/rerun, выпуска B, изменений admission-политики.
- Обращений к публичному Sigstore (`*.sigstore.dev`) и извлечения ключей из
  TLS-handshake.
