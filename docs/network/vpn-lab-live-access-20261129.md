# VPN-LAB и live-доступ к кластеру OTUS — runbook (29.11.2026)

Статус: VPN-LAB восстановлен, кластер достижим, приложение Portal (P8C) ещё не задеплоено.

## 1. Причина «live BLOCKED»

Проект долго висел на «offline/blocked», потому что VPN-LAB на edge 5.187.1.37 был выключен (юнит `vpn-office.service` не поднимался) — кластер (172.30.140.x / 192.168.194.x) был недостижим.

Корень падения: vpnc-script не мог создать `/var/run/vpnc/resolv.conf-backup.<pid>` (каталог отсутствовал) → openconnect поднимался и сразу умирал.

## 2. Фикс (выполнен 29.11.2026 на edge 5.187.1.37)

```bash
mkdir -p /var/run/vpnc
killall -9 openconnect
openconnect 195.133.241.149 --user=vpnuser05 --authgroup=VPN-LAB-USERS \
  --servercert='pin-sha256:xhQBKGPbE0U8aPlfDLRRfSMhMvJV0q6jx7YRZNfnuq8=' \
  --passwd-on-stdin --background < /etc/hermes/vpn_office_pass.txt
setsid bash /root/vpn-keepalive.sh &   # туннель рвётся каждые 2–3 мин — keepalive обязателен
```

После подъёма `tun0` (192.168.99.x) vpnc-script добавляет маршруты `172.30.0.0/16`, `192.168.194.0/24`, `192.168.99.0/24`, `10.0.0.0/8`, `172.16.0.0/16` (dev tun0). Отдельный туннель `tun6` (10.200.0.6/30 → 10.129.0.0/16) — путь к стендам Бреста, VPN-LAB не трогает.

## 3. Доступ к кластеру

- Узлы (SSH root, ключ `~/.ssh/id_ed25519`, без пароля с 01.11.2026; резерв `sshpass -f /etc/hermes/pak_root_pass.txt`):
  - node-01 = 192.168.194.38, node-02 = 192.168.194.40, node-03 = 192.168.194.39
- kubeconfig: `/etc/kubernetes/admin.conf`, context `kubernetes-admin@pak-portal` (на узлах).
- BMC IPMI: 172.100.10.38/40/39, creds `/etc/hermes/bmc_creds.txt`.

## 4. Состояние кластера (проверено 29.11.2026)

- 3 control-plane: node-01/02/03 Ready, Kubernetes 1.36.2, Astra Linux 1.8, containerd 2.3.3.
- Инфраструктура: Calico, LINSTOR/DRBD (piraeus), CloudNativePG 1.30.1, Envoy Gateway, MetalLB, Velero, cert-manager.
- namespace `portal`: PostgreSQL `portal-db` 3/3 healthy (primary portal-db-2).
- Приложение Portal (P8C) НЕ задеплоено — образ `ghcr.io/dedvmedved-dot/otus-diplom-portal`, digest `NOT_VERIFIED` (репродуцируемая сборка G2 не выпущена).

## 5. Публикация портала в интернет

- Требование ТР v4.0 / задания (Project №2): портал публичный, HTTPS из интернета.
- Домен `chaos.jmslearnops.ru` → A `5.187.1.37` (edge, публичный IP). Зона `jmslearnops.ru` на Spaceweb.
- План: build+push образа → deploy в `portal` → expose (NodePort/ingress на 192.168.194.x, т.к. VLAN140 172.30.140.x с edge не маршрутизируется) → reverse-proxy nginx на edge 5.187.1.37 + TLS Let's Encrypt.
