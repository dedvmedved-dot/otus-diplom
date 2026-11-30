# 08 — Effective NetworkPolicy (portal namespace)

UTC: 2026-11-29T23:59Z. Collector: `kubectl get networkpolicy -A` (read-only).

## Finding

- `kubectl get networkpolicy -n portal` → **No resources found**.
- `kubectl get networkpolicy -n envoy-gateway-system` → **No resources found**.
- Only NetworkPolicy in the cluster: `sigstore/sigstore-https-ingress`.

## Contract impact

TASK_P8C_R1_PORTAL_MVP §6 (NetworkPolicy) states:
> Перед новыми Pods проверить существующий default-deny. Не применять новый
> namespace-wide deny так, чтобы неожиданно заблокировать CNPG. Если baseline
> отсутствует в portal, STOP для отдельного согласования его безопасного
> введения с полным existing-flow inventory.

**There is NO default-deny baseline in the `portal` namespace.** CNPG `portal-db`
runs without a namespace-wide default-deny today. The Portal manifests
(`portal/manifests/networkpolicy.yaml`) are **additive app-scoped** policies
(Portal/migrator selectors) — they do NOT introduce a namespace-wide deny and do
not narrow the existing (absent) baseline.

## Disposition

Introducing a default-deny in `portal` would risk blocking CNPG / existing flows
and requires a separate full existing-flow inventory (NOT performed in this task,
which is scoped to build + prepare). The additive Portal NetworkPolicy set is the
safe, contract-allowed approach for the Portal MVP. This is flagged as a known
state for the Architect; it is not a silent PASS of "default-deny present".

## Allowlist flows (target, from portal/manifests/networkpolicy.yaml)

- Portal/migrator → CoreDNS UDP/TCP 53 (known namespace/pod selectors)
- Portal → Kubernetes API Service 443 + control-plane endpoints 6443 (exact /32, Calico/DNAT aware; no 0.0.0.0/0)
- Portal/migrator → CNPG pods TCP 5432 (reciprocal allow from app labels only)
- Portal → CNPG pods TCP 9187 (metrics; reciprocal allow)
- Portal Gateway dataplane → Portal TCP 8080 (dataplane egress scoped to backend/DNS/xDS)
- migrator SA: no Kubernetes API egress
- No Portal egress to S3 / BMC / node SSH / Internet / arbitrary pod networks

Result: **NetworkPolicy baseline ABSENT in portal → additive-only approach; default-deny introduction deferred to a dedicated existing-flow inventory (out of this task's scope).**
