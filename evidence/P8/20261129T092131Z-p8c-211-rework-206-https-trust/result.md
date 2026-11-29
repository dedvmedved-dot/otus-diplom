# P8C #211 — rework #206 по review #210 (offline)

Роль: engineer. Наряд #211 (доработка #210). База PR #206 `engineer/203-https-trust-anchors`
@ `254100c21d1e50ac375f316af511aae4fb1636df`, база `223f26aded5af5e3d6a38d2d73554d1ca3a62d11`,
критерий — #202 `d7f59b3c69114c8e8f3ced6d9817e636bde2243e`, review — #210
`b0b4fb5f3b6dbb57c09f4d82530b99709ae1d00e`. Только offline; live BLOCKED.

## Что закрыто (4 блокера review #210 в `manifests/sigstore/https/profile.py`)

### 1. Публикация всех overlap-байтов + независимый отзыв
- `_verify_version_files()` проверяет ФАКТИЧЕСКИЕ байты каждого публикуемого набора —
  текущей версии И всех `overlapWith`-версий: строгий разбор PEM, SHA-256 канонического
  файла, DER-отпечаток, цепочка root→intermediate по роли.
- История отзыва применяется ко ВСЕМ публикуемым версиям, а не только к текущей.
- Добавлен НЕЗАВИСИМЫЙ список `revoked` в trusted record (schema `validate_trusted_record`);
  он объединяется с on-disk историей как авторитетный (скомпрометированное дерево не
  может стереть собственный отзыв и откатиться к скомпрометированному ключу).
- `render`/`plan` при заданном `--anchors-dir` ТРЕБУЮТ `--independent`; без него
  применимый комплект не выдаётся (STOP, ненулевой код).
- ConfigMap формируется ТОЛЬКО из уже проверенных канонических байтов
  (`build_anchor_configmap` использует `verified`, а не сырые файлы).

### 2. Только публичные данные (строгий публичный PEM)
- `_parse_single_pem()` разбирает РОВНО один PEM-объект: ноль/несколько блоков, приватный
  ключ, не-whitespace хвост, неканоничный base64 — всё STOP.
- Публикуется ТОЛЬКО канонический публичный объект, перекодированный из проверенного DER
  (никогда сырые байты файла); `manifest.sha256` сверяется с каноническим PEM.

### 3. Повторный plan: ReferenceGrant и серверный inventory
- Свой ReferenceGrant в разрешённом backend-namespace больше НЕ считается чужим контуром
  (сравнение по полной identity `kind+namespace+name` с набором, который мы сами рендерим).
- Hostname-конфликт исключает свои объекты по ПОЛНОЙ identity, а не по короткому списку имён.
- Сравнение существующего объекта с желаемым — по ЖЕЛАЕМЫМ полям: отбрасываются
  `status`, `metadata.resourceVersion/uid/generation/creationTimestamp/managedFields/selfLink`,
  `last-applied-configuration`, серверные поля Service (`clusterIP`/`clusterIPs`/`ipFamilies`/
  `ipFamilyPolicy`/`sessionAffinity`/`type`/`nodePort`). Повторный plan на серверном inventory
  → «no changes».

### 4. Схема и семантика политики CIDR целевой версии
- Убран несуществующий в CRD `SecurityPolicy.spec.ipBlock`. Вместо него —
  `SecurityPolicy.spec.authorization.defaultAction: Deny` + `rules[].principal.clientCIDRs`
  = `circuit.visibility` (запрет по умолчанию + разрешение согласованного CIDR).
- Добавлен `ClientTrafficPolicy.spec.clientIPDetection` (способ из `circuit.client_ip_detection`)
  — предпосылка сохранения адреса клиента.
- Оба объекта валидируются offline по ЗАКРЕПЛЁННОЙ схеме CRD целевой версии Envoy Gateway
  `v1.9.1` (`crd/securitypolicy-v1alpha1-v1.9.1.json`,
  `crd/clienttrafficpolicy-v1alpha1-v1.9.1.json`; provenance: upstream URL + SHA-256 полного
  CRD). Любое неизвестное поле (в т.ч. `ipBlock`) -> STOP.
- Предпосылки сохранения адреса клиента (topology LB: `externalTrafficPolicy: Local` без SNAT /
  доверенные hops XFF) — зафиксированы в `https-trust-anchors.md` и `circuit.yaml.example`
  как параметр контура, подтверждаемый владельцем в #198. НЕ заменяется утверждением о live
  enforcement.

## Offline-регрессии (из корня checkout, без сети/кластера)

- `/usr/bin/python3 -B manifests/sigstore/https/offline_verify_https.py`
  → `checks=51 passed=51 failed=0`.
- Публичный CLI по subprocess: `render` (0), `plan` (0), `verify --independent` (0),
  `verify` БЕЗ `--independent` (≠0), `render`/`plan` без `--independent` при `--anchors-dir`
  (≠0, нет применимого комплекта), `render` по изменённому якорю (≠0).
- Негативные: чужой CA / чужой Rekor SPKI, изменённый якорь, изменённые байты overlap-версии,
  приватный ключ, второй PEM-блок, хвост после END, не-allowlist имя, сломанный overlap,
  возврат к отозванному отпечатку (по истории И по независимому `revoked` из trusted record),
  чужое владение/контур/hostname, неподдерживаемый client-IP-detection, лишние методы,
  непубличные endpoints, неизвестный host (нет catch-all), TLS==Fulcio CA.
- `RENDER_CRD_SCHEMA` — SecurityPolicy + ClientTrafficPolicy валидны по закреплённой схеме v1.9.1.
- Secret-scan: PEM private key / compact JWT / PAT / AWS key — совпадений нет.

## Файлы
- `manifests/sigstore/https/profile.py` — профиль (все 4 блокера).
- `manifests/sigstore/https/offline_verify_https.py` — 51 check (позитив + негатив + CLI).
- `manifests/sigstore/https/crd/*.json` — закреплённые схемы CRD v1.9.1.
- `manifests/sigstore/https/circuit.yaml.example` — добавлен `client_ip_detection`.
- `manifests/sigstore/https/https-trust-anchors.md`, `README.md` — обновлены.

## Вне задания / BLOCKED
DNS, TLS без `-k`, read-only API, реальный ключ журнала, независимые отпечатки (live);
merge/main, bootstrap, dispatch/rerun, выпуск B, admission. Применение — только после
ответа владельца в #198.
