# P8C #221 — live-деплой private Sigstore + сверка HTTPS trust anchors (#220)

Роль: engineer. Основание: наряд #221 (Tier 3), решение архитектора #220
(`decision-220.md`), ответ владельца #197 (комментарий id 14050). База: принятый
PR #206 @ `9e715329044b93c464814d1c7d52d10cc388d709`.

## Итог

Private Sigstore развёрнут live в кластере 192.168.194.38/.39/.40 (namespace
`sigstore`), HTTPS-маршрут и публикация trust anchors применены, публичные
отпечатки сверены по трём источникам. Fulcio/Rekor SERVING, тестовая подпись
(key-based) записана в приватный Rekor и проверена cosign v3.1.3.

## Фаза 1 — read-only инвентаризация

Кластер `kubernetes-admin@pak-portal` (k8s v1.36.2, 3×control-plane). До наряда:
namespace `sigstore` и развёртываний Fulcio/Rekor/Trillian/TUF — НЕТ. Envoy Gateway
v1.9.1 (GatewayClass `eg`, Gateway нет), cert-manager v1.21.0 (ClusterIssuer
контура нет), MetalLB `p6-ingress-pool` 172.30.140.110-119 (VLAN140), CoreDNS
`demo-pak.test` → BIND9 172.30.143.10. Регистры образов доступны с узлов.

## Фаза 2 — контур (решения за владельца)

- namespace `sigstore` (approved origins `*.sigstore.svc.cluster.local`).
- dns_zone `demo-pak.test`; FQDN fulcio/rekor/trust.demo-pak.test.
- GatewayClass `eg`; ClusterIssuer `sigstore-tls-ca` (CA контура, TLS CA ≠ Fulcio CA).
- visibility `10.244.0.0/16` (эмпирически: клиент приходит с pod-network, а НЕ
  172.30.140.x — SNAT Calico при MetalLB L2; `directSourceIP`).
- trust_image nginx-unprivileged (digest-pinned).

## Фаза 3 — bootstrap корней (офлайн на edge)

Fulcio root CA + intermediate CA (EC P-256, цепочка `openssl verify` OK, EKU
codeSigning на intermediate — иначе Fulcio v1.10.2 отказывает "certificate must
have extended key usage code signing"), ключ Rekor + SPKI. Приватные ключи — вне
Git; root key изолирован (Secret `fulcio-root-key`, не монтируется в под).

Отпечатки (DER SHA-256, опубликованы в `docs/architecture/trust-anchors/`):
- fulcio-root `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9`
- fulcio-int  `82ec9c20ba63190aaea044b66743fd26c23480bd84ff462623f61fd92f400b05`
- rekor SPKI  `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10`

## Фаза 4 — применение

1. namespace `sigstore`; ClusterIssuer `sigstore-tls-ca` (CA контура, Secret в
   cert-manager); bootstrap Secrets (`fulcio-server-secret`,
   `rekor-signer`, `fulcio-root-key`).
2. Базовый Sigstore #184: scaffold 0.6.125 (digest
   `2f6b5f4da8d699ad57d4ef9604f88026b65f2a239ed0dbd415fa5f48c19da1e6`) через
   `helm template` → `kubectl apply`; storageClass `piraeus-r2`; ingress chart
   отключён (overlay #206 даёт HTTPS).
3. Overlay #206: `kubectl apply -f rendered.yaml` (13 ресурсов).

## Фаза 5 — исправления, найденные при live (задокументированы)

1. Intermediate CA без EKU codeSigning → Fulcio crash. Исправлено (EKU добавлен,
   отпечатки перевыпущены).
2. PVC без storageClass (нет default) → Pending. Исправлено (`piraeus-r2`).
3. trust-сервер: nginx:alpine несовместим с non-root+readOnlyRootFilesystem+8080.
   Исправлено: nginx-unprivileged (digest) + emptyDir `/tmp` + fsGroup 65532.
4. Вторичная публикация `/.well-known/trust-anchors/` (тот же ConfigMap, те же
   GET/HEAD) добавлена в маршрут и том trust (решение #220).
5. visibility: фактический source клиента — pod-network (10.244.x.0), НЕ
   172.30.140.x. CIDR исправлен на `10.244.0.0/16`.

`offline_verify_https.py` после правок: 70/70 PASS.

## Фаза 6 — live-проверка (node-02, см. live-verify.txt)

- TLS: 3 сертификата cert-manager (READY), полная цепочка без `-k` (CA контура).
- Fulcio `/healthz` → `{"status":"SERVING"}`; Rekor `/api/v1/log` → валидный журнал.
- Trust anchors: `/anchors/v1/` == `/.well-known/trust-anchors/v1/` ==
  `docs/architecture/trust-anchors/v1/` (SHA-256 идентичны).
- Visibility: вне сегмента 403 (rbac_access_denied), в сегменте 200; POST→404,
  /admin→404.
- Тестовая подпись: cosign v3.1.3 sign-blob + tlog-upload → Rekor treeSize 0→1;
  verify-blob (key + trusted-root приватного Rekor) → "Verified OK".

## Откат (только собственные объекты)

`kubectl delete -f rendered.yaml` (13 ресурсов профиля) + удаление release
scaffold (ns `sigstore`). НЕ удаляются GatewayClass/cert-manager/envoy/MetalLB/
CoreDNS и namespace других сервисов.

## Ограничения (не скрываются)

- Keyless выдача Fulcio требует реальный OIDC-токен Forgejo Actions; без токена
  keyless-тест не выполнялся.
- SAN-выдача (#184 review-187 п.1) и CT-free (#184 review-187 п.2) — отдельные
  ARCHITECT DECISION REQUIRED; keyless verify затронут, key-based — OK.
- DNS demo-pak.test в BIND9 не регистрировался (внутренний маршрут проверен по
  /etc/hosts); регистрация — внешний шаг владельца/провайдера.
