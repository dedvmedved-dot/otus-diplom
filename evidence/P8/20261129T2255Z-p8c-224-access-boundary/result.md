# P8C #224 — доработка evidence по #223: граница доступа + HTTPS read-only протокол

Роль: engineer. Основание: наряд #224 (Tier 3, проход 2/2, без новой цепочки).
База: PR #222 @ `10844ea63932f5c3085307e67eb9f93e397d1420` (ветка
`engineer/221-live-deploy-sigstore`). Прод НЕ изменялся.

## Итог

На действующей неизменённой политике зафиксирована чистая пара наблюдений
границы доступа (после SNAT) и снят HTTPS read-only протокол с CA контура без
`-k`. Отдельно проверена маскировка внешнего клиента под разрешённый CIDR —
не проходит. Записи Rekor не создавались (только GET/HEAD).

## Политика (неизменна, подтверждена live)

- `SecurityPolicy/sigstore-client-visibility` (ns `sigstore`):
  `defaultAction: Deny`, единственное правило
  `allow-agreed-client-cidr` → `clientCIDRs: ["10.244.0.0/16"]`, targetRef —
  Gateway `sigstore-gateway`.
- `ClientTrafficPolicy/sigstore-client-ip`: `clientIPDetection: directSourceIP`
  (адрес клиента берётся из L3-источника соединения, НЕ из `X-Forwarded-For`).
- Gateway `sigstore-gateway` (class `eg`) @ `172.30.140.110`; listeners
  `fulcio-https`/`rekor-https`/`trust-https` (3×HTTPS:443, без HTTP).

## Граница доступа — пара наблюдений на ОДНОЙ политике (см. access-boundary.txt)

| клиент | реальный источник (до SNAT) | источник после SNAT (видит Envoy) | код | причина |
|---|---|---|---|---|
| разрешённый (node-02, VLAN140) | 172.30.140.102 | 10.244.184.0 ∈ 10.244.0.0/16 | 200 | via_upstream |
| разрешённый (node-03, VLAN140) | 172.30.140.103 | 10.244.254.64 ∈ 10.244.0.0/16 | 200 | via_upstream |
| запрещённый (mgmt 192.168.194.x) | 192.168.194.38 | 192.168.194.38 ∉ 10.244.0.0/16 | 403 | rbac_access_denied_matched_policy[DENY] |

SNAT-факт подтверждён по Envoy access log (`downstream_remote_address`):
клиенты, приходящие с узлов через pod-сеть, SNAT-ятся в pod-network
(10.244.x.x) и попадают в allow CIDR; клиент mgmt-сети приходит со своим
реальным адресом 192.168.194.x и отклоняется. Именно эта пара (а не
единичный 403) доказывает границу после SNAT на одной политике.

## Маскировка внешнего клиента под разрешённый CIDR — НЕ проходит

Запрещённый клиент (mgmt `192.168.194.38`) со спуфленным
`X-Forwarded-For: 10.244.190.1` → по-прежнему 403
(`rbac_access_denied_matched_policy[DENY]`). Envoy использует `directSourceIP`,
заголовок XFF в авторизацию не идёт (`x-forwarded-for` в логе =
`10.244.190.1,192.168.194.38`, решение принято по L3-источнику
`192.168.194.38`). FAIL (маскировка удалась) НЕ зафиксирован — граница
держится. Прод не менялся.

## HTTPS read-only, CA контура, без `-k` (см. https-readonly.txt)

- TLS: `--cacert` (CA контура `O=aiopslab, CN=otus-diplom contour TLS CA`,
  SHA-256 `3D:4E:C7:E0:…:96:DF`) → `ssl_verify_result=0` на всех трёх хостах
  (fulcio/rekor/trust), без `-k`.
- Четыре файла trust anchors получены GET по обоим префиксам
  (`/anchors/v1/` и `/.well-known/trust-anchors/v1/`), SHA-256 идентичны
  закоммиченным в `docs/architecture/trust-anchors/v1/`:
  - fulcio-root.pem        `f38e7fe6c8e11b24300624ba9591a4c3a455bbf600ebf7ebb9f2f5144312068c`
  - fulcio-intermediate.pem `97ee4ce723b365edb9df6b236da481d8eff4e2ead33207d452d295e2330eb091`
  - rekor.pem              `e5b443f022fdb510593a0c18899c42077bee11f0d534170042d366e3d66ca39d`
  - manifest.json          `57ecb4c852ead3fb08f1247063cfebc24eab5e7419fd4f2ac9d2448f67cfec31`
- Fulcio `/healthz` → `{"status":"SERVING"}` (200).
- Rekor публичные поля `GET /api/v1/log` → `rootHash`, `signedTreeHead`,
  `treeID`, `treeSize=1`, `inactiveShards` (без записей/credentials).
- GET/HEAD на обоих префиксах → 200.
- Негативные методы/пути: POST/PUT/DELETE/PATCH → 404 (route_not_found),
  `/admin`, `/metrics`, `/api`, path-traversal → 404; `HEAD /api/v1/log` → 405;
  `GET /anchors/v1/` → 403 (nginx autoindex off, read-only).

## Ограничения (не скрываются)

- Запись Rekor `treeSize=1` — от тестовой подписи #221 (key-based),
  создавалась в #221, в этом наряде НЕ создавалась (только GET/HEAD).
- SNAT-граница доказана для mgmt vs pod-network; внешний интернет-клиент до
  LB 172.30.140.110 не дотягивается (edge не маршрутизируется в VLAN140), что
  само по себе является дополнительной границей, но не предметом этого наряда.
- Keyless/SAN/CT — вне scope (отдельные ARCHITECT DECISION, #223).
