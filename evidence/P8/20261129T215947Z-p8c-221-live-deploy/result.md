# P8C #221 — live-деплой private Sigstore + сверка HTTPS trust anchors (#220)

Роль: engineer. Основание: наряд #221 (Tier 3), решение архитектора #220
(`decision-220.md`), ответ владельца #197 (комментарий id 14050). База: принятый
PR #206 @ `9e715329044b93c464814d1c7d52d10cc388d709`.

## Фаза 1 — read-only инвентаризация (выполнено, 2026-11-29)

Кластер `kubernetes-admin@pak-portal` (k8s v1.36.2, 3×control-plane
172.30.140.101-103). Ключевые факты:

- namespace `sigstore` ОТСУТСТВУЕТ; развёртываний Fulcio/Rekor/Trillian/TUF нет
  (подтверждено: `kubectl get pods -A | grep -iE 'sigstore|fulcio|rekor|trillian'` → NONE).
- Envoy Gateway v1.9.1 (GatewayClass `eg`, accepted; Gateway ресурсов пока нет;
  envoy-gateway Deployment Running). CRD SecurityPolicy/ClientTrafficPolicy v1alpha1
  присутствуют (совпадают с закреплённой схемой profile.py v1.9.1).
- cert-manager v1.21.0; issuers: только `cnpg-system/selfsigned-issuer`
  (Issuer). ClusterIssuer контура отсутствует → создаётся этим нарядом.
- MetalLB: pool `p6-ingress-pool` = 172.30.140.110-119 (VLAN140), L2Advertisement.
- CoreDNS: зона `demo-pak.test` → forward 172.30.143.10 (BIND9, ADR-005/010).
- Регистры образов ghcr.io/docker.io/gcr.io/quay.io доступны с node-01; helm chart
  репозиторий sigstore.github.io/helm-charts доступен.
- Топология: edge (5.187.1.37) достигает VLAN143 (172.30.143.10) и управления
  (192.168.194.x), НО НЕ VLAN140 (172.30.140.x) напрямую; node-01 достигает и
  VLAN140, и VLAN143. Внутренний маршрут проверяется с node-01 / внутри кластера.

## Фаза 2 — контур (решения за владельца)

| Параметр | Значение | Обоснование |
|---|---|---|
| namespace | `sigstore` | approved origins `*.sigstore.svc.cluster.local` (гейт/профиль #184) |
| dns_zone | `demo-pak.test` | ADR-005/010 (CoreDNS → BIND9 172.30.143.10) |
| FQDN | fulcio/rekor/trust.demo-pak.test | согласованная зона |
| GatewayClass | `eg` | Envoy Gateway v1.9.1 (уже развёрнут) |
| issuer | ClusterIssuer `sigstore-tls-ca` (CA контура) | создаётся нарядом; инженер = ответственный за TLS (владелец #197 п.3) |
| services | fulcio/rekor/trust, port 80 | имена/порты развёртывания PR #184 |
| visibility | `172.30.140.0/24` | согласованный внутренний сегмент (VLAN140) |
| client_ip_detection | `directSourceIP` | LB прозрачен по L4 (внутренний L2-маршрут) |
| trust_image | nginx@sha256:62223d64… | закреплён по digest (amd64) |

## Фаза 3 — bootstrap корней (выполнено, офлайн на edge)

Сгенерированы (bootstrap.md #184): Fulcio root CA + intermediate CA (EC P-256,
цепочка `openssl verify` OK), ключ Rekor + SPKI. Приватные ключи — ТОЛЬКО в
/root/otus-221-work/bootstrap (вне Git), root key изолирован от рабочего Secret.

Отпечатки (DER SHA-256), опубликованы в `docs/architecture/trust-anchors/`:

- fulcio-root:         `ddc5db37e14d5e68f117486211ca8a5337064489f361ff495fab8ac258371da9`
- fulcio-intermediate: `6c424e7c8488da200437ea5ae418350d60c2bdccb118cc984e8ed41eb53babc0`
- rekor (DER SPKI):    `04b682aa0bc91d0fc32614b803f13aabc04fdac31840d39e664794f9b1979e10`
- rekor keyId:         `BLaCqgvJHQ/DJhS4A/E6q8BP2sMYQNOeZkeU+bGXnhA=`

## Фаза 4 — HTTPS профиль (#206): render/plan/verify (офлайн, PASS)

`profile.py render/plan/verify` на подтверждённом контуре: 13 ресурсов
(Gateway 3×HTTPS:443, HTTPRoute×3, Certificate×3, ConfigMap trust-anchors,
Deployment/Service trust, NetworkPolicy, SecurityPolicy default-deny+CIDR,
ClientTrafficPolicy). `verify` = все проверки OK (см. verify.txt).

## Фаза 5 — применение (ПОСЛЕ sign-off владельца)

1. namespace `sigstore`; ClusterIssuer `sigstore-tls-ca` (CA контура, self-signed
   root → Secret в cert-manager, НЕ Fulcio CA).
2. Базовый Sigstore #184: `helm template` scaffold 0.6.125 (digest-pinned) →
   `kubectl apply`; Secret'ы bootstrap (fulcio-server-secret, rekor-signer,
   fulcio-root-key — root изолирован).
3. HTTPS overlay #206: `kubectl apply -f rendered.yaml` (13 ресурсов).
4. Публикация `/.well-known/trust-anchors` → `/anchors/v1/` (тот же trust-сервер).

## Фаза 6 — проверка (после apply)

- readiness Fulcio/Rekor (health endpoints, read-only API).
- TLS: SNI/hostname + полная цепочка без `-k` (3 сертификата от ClusterIssuer).
- trust anchors: загрузка `/anchors/v1/`, цепочка root→intermediate, Rekor key
  соответствует действующему журналу; совпадение DER-отпечатков с
  docs/architecture/trust-anchors/ (подмена одного файла → ненулевой код).
- visibility: SecurityPolicy default-deny + CIDR (запрос вне сегмента → 403).
- выдача + проверка тестовой подписи (см. ограничения ниже).

## Откат (только собственные объекты)

`kubectl delete -f rendered.yaml` (13 ресурсов профиля) + удаление release
Sigstore (scaffold, ns sigstore) + DNS-записи. НЕ удаляются: GatewayClass `eg`,
cert-manager, envoy-gateway-system, MetalLB, CoreDNS, namespace других сервисов.

## Ограничения (честно)

- SAN-выдача (#184 review-187 п.1) и CT-free (#184 review-187 п.2) — отдельные
  ARCHITECT DECISION REQUIRED, НЕ разрешены этим нарядом; фиксируются при проверке
  тестовой подписи, не скрываются.
- DNS-записи demo-pak.test → BIND9 (172.30.143.10) требуют доступа к S3 VM;
  внутренний маршрут проверяется без них (cluster DNS / --resolve).
