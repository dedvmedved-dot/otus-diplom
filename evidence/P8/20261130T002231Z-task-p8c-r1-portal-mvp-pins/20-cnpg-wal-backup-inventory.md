# 20 — Read-only CNPG/WAL/backup inventory + selector diff (P8C #234 Part 2)

Role: engineer. UTC: 2026-11-30T00:2x. Collector: `kubectl` READ-ONLY via
SSH root@192.168.194.38 (node-01), KUBECONFIG=/etc/kubernetes/admin.conf.
NO apply, NO mutation. This is the existing-flow inventory the Architect
decision (§6) required before any baseline/NetworkPolicy mutation authorization.

## 1. CNPG cluster (actual)

- Cluster `portal-db` (ns portal): 3 instances, READY 3/3, "Cluster in healthy state", primary `portal-db-2`.
- Instances: portal-db-1 (replica, 10.244.254.108), portal-db-2 (primary, 10.244.190.50), portal-db-3 (replica, 10.244.184.22).
- Pod image: ghcr.io/cloudnative-pg/postgresql:17.10-system-trixie@sha256:ba9e4969… ; PG 17.10.
- Pod securityContext: runAsUser 26, runAsGroup 26, fsGroup 26, runAsNonRoot, seccomp RuntimeDefault.
- Containers per pod: `postgres` (5432 postgresql, 9187 metrics, 8000 status) + init `bootstrap-controller` + sidecar init `plugin-barman-cloud` (restartPolicy Always).

### Actual pod labels (selector ground truth)

Every CNPG instance pod carries:
- cnpg.io/cluster=portal-db
- cnpg.io/podRole=instance
- cnpg.io/instanceName=portal-db-{1,2,3}
- cnpg.io/instanceRole=primary|replica
- role=primary|replica
- app.kubernetes.io/name=postgresql, app.kubernetes.io/managed-by=cloudnative-pg,
  app.kubernetes.io/component=database, app.kubernetes.io/version=17

## 2. WAL / backup / S3 (actual)

- ScheduledBackup `portal-db-daily` (ns portal): schedule `0 0 2 * * *`, method=plugin, plugin `barman-cloud.cloudnative-pg.io`, target prefer-standby. Last backup completed 2026-11-29T02:00Z.
- ObjectStore CR `portal-db-backup` (objectstores.barmancloud.cnpg.io, ns portal):
  - endpointURL `https://s3-backup.demo-pak.test` → resolves to **172.30.143.10** (verified in-pod).
  - destinationPath `s3://portal-postgres-backup/`; compression gzip; `--addressing-style=path`.
  - WAL: archive gzip, `--addressing-style=path`; retentionPolicy 14d.
  - endpointCA secret `portal-barman-s3-ca` (key ca.crt); creds `portal-barman-s3-credentials` (ACCESS_KEY_ID/ACCESS_SECRET_KEY/AWS_REGION).
- archive_command (verified in-pod): `/controller/manager wal-archive --log-destination /controller/log/postgres.json %p` — i.e. instance-manager drives WAL archive through the `plugin-barman-cloud` sidecar → S3.
- barman-cloud plugin operator: deployment `barman-cloud` in **cnpg-system** (label `app=barman-cloud`), svc `barman-cloud:9090`, image plugin-barman-cloud@sha256:417449fe… . It patches the instance pods (adds the `plugin-barman-cloud` sidecar) via the API server — control-plane surface, NOT a pod-level ingress peer of the DB pods.
- CNPG operator: `cnpg-controller-manager` in cnpg-system, label `app.kubernetes.io/name=cloudnative-pg`; svc `cnpg-webhook-service:443`.

## 3. Namespace labels (actual, for namespaceSelector)

- portal: {kubernetes.io/metadata.name=portal}
- cnpg-system: {kubernetes.io/metadata.name=cnpg-system, app.kubernetes.io/name=cloudnative-pg}
- kube-system: {kubernetes.io/metadata.name=kube-system}
- envoy-gateway-system: {kubernetes.io/metadata.name=envoy-gateway-system}

## 4. Services + endpoints (actual)

- portal-db-r  (5432) selector {cnpg.io/cluster=portal-db, cnpg.io/podRole=instance}
- portal-db-ro (5432) selector {cnpg.io/cluster=portal-db, cnpg.io/instanceRole=replica}
- portal-db-rw (5432) selector {cnpg.io/cluster=portal-db, cnpg.io/instanceRole=primary}
- kube-dns (10.96.0.10, 53/UDP+TCP) selector {k8s-app=kube-dns}; 2 coredns pods.
- kubernetes svc 10.96.0.1:443; control-plane endpoints 172.30.140.101/102/103:6443.

## 5. Existing NetworkPolicy (baseline)

- `portal` ns: NONE. `cnpg-system` ns: NONE.
- Only NetworkPolicy cluster-wide: `sigstore/sigstore-https-ingress`.
- => default-deny baseline is ABSENT in `portal`. Introducing it isolates already-running CNPG pods (confirming the Architect's §6 concern).

## 6. Selector DIFF: candidate networkpolicy.yaml vs ACTUAL

| Candidate rule | Candidate selector | ACTUAL selector | Match |
|---|---|---|---|
| CNPG pod selector | cnpg.io/cluster=portal-db + cnpg.io/podRole=instance | same labels on all 3 pods | ✓ |
| operator→instance-manager 8000 (ingress) | ns cnpg-system + podSelector app.kubernetes.io/name=cloudnative-pg | cnpg-controller-manager carries that label | ✓ |
| barman plugin operator 9090 | NOT opened (comment: "control 9090 separate cnpg-system surface") | barman-cloud operator is in cnpg-system, API-only | ✓ (correctly out-of-scope) |
| S3 egress 172.30.143.10/32:443 | ipBlock 172.30.143.10/32 | s3-backup.demo-pak.test → 172.30.143.10 (freshness CONFIRMED) | ✓ |
| DNS egress | ns kube-system + k8s-app=kube-dns | coredns pods carry k8s-app=kube-dns | ✓ |
| API egress 10.96.0.1:443 + 3×/32:6443 | ipBlock tuples | kubernetes svc 10.96.0.1; endpoints 172.30.140.101/102/103 | ✓ |
| peer replication 5432/8000 | podSelector cnpg.io/cluster=portal-db+podRole=instance | same | ✓ |

**Verdict: 0 selector mismatches.** The candidate's selectors match the actual
runtime labels. The only caveats: (a) no baseline exists yet (additive apply is
still a mutation that first isolates CNPG), and (b) the S3 egress is an /32 IP —
a change of the S3 endpoint IP (DNS `s3-backup.demo-pak.test`) would require a
policy re-pin (freshness checked today, matches).

## 7. Apply order (proposed; NOT executed)

1. `p8c-cnpg-existing-flows` (CNPG pods allow-list) — FIRST, to give CNPG a full allow-list before any deny.
2. `baseline-allow-dns-egress` (namespace-wide DNS).
3. `baseline-default-deny-all` (namespace-wide deny) — only AFTER 1+2.
4. `p8c-portal-flows` + `p8c-migrator-flows` (app pods, before their workloads).
5. `p8c-portal-dataplane-flows` (envoy-gateway-system, egress-only) — with the Gateway.

## 8. Health control (during/after a hypothetical apply)

- Watch `kubectl get cluster portal-db -n portal` phase == "Cluster in healthy state".
- Watch instance-manager status port 8000 reachability and replication lag (no loss).
- Confirm WAL archiving continues (new backup object appears; `/controller/manager wal-archive` logs clean).
- Confirm a fresh ScheduledBackup `portal-db-daily-…` reaches phase=completed after apply.

## 9. UID-rollback (preconditioned delete-only)

- Rollback = delete ONLY the 5 new NetworkPolicy objects by their exact names
  (p8c-cnpg-existing-flows, baseline-default-deny-all, baseline-allow-dns-egress,
  p8c-portal-flows, p8c-migrator-flows, p8c-portal-dataplane-flows), UID-preconditioned
  (`kubectl get networkpolicy <name> -n <ns> -o jsonpath={.metadata.uid}` recorded
  before delete). NEVER mutate existing CNPG/Velero/S3/operator workloads.
- CNPG pods are NOT touched (they run as UID 26, Portal as 65532 — unrelated; rollback does not restart or relabel any pod).
- No namespace or CNPG/Velero/S3 mutation in rollback.

## 10. Disposition

Read-only inventory complete. NO apply performed. The Architect's §6 concern is
CONFIRMED: no default-deny baseline exists in `portal`, and the candidate's first
policy would isolate live CNPG pods — safe only with the full allow-list applied
FIRST and the health/UID-rollback controls above. Mutation authorization remains
an Architect/Owner decision (not taken here).
