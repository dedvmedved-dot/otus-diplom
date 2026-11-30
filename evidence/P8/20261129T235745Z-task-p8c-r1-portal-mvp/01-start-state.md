# 01 — Start state (G0)

UTC: 2026-11-29T23:41–23:59Z. Role: engineer (Hermes). Task: #231 (P8C-R1 Portal MVP, release order #227).

## Git

- `git fetch origin main` → `origin/main` = `03a2af14027019803374bc4ed885af0fac8f29ee`
- `git rev-parse HEAD` = `03a2af14027019803374bc4ed885af0fac8f29ee` (clean checkout, matches)
- AUTHORITATIVE_REMOTE_MAIN_SHA_START = `03a2af14027019803374bc4ed885af0fac8f29ee`
- Work branch: `engineer/231-p8c-r1-portal-mvp` (created for this task)
- Release order doc: `docs/tasks/P8C_227_PORTAL_RELEASE_ORDER.md` @ commit
  `7ce66eba26a93381614c9332bda0b834c03004cf` (child of 03a2af1, not merged to main)
- Candidate PR #167 (`engineer/165-first-b-san-pin`) head `eefe3c28…`, merge-base
  `53dcd7f…`; pins.json from #228 @ `78740216…`.

## Runtime (read-only)

- 3/3 nodes Ready, v1.36.2, containerd 2.3.3, no pressure.
- CNPG `portal-db` 3/3 Ready, healthy, primary portal-db-2, PG 17.10, CA `portal-db-ca`.
- ScheduledBackup `portal-db-daily` (0 0 2 * * *), ObjectStore `portal-db-backup`, backups completed.
- Velero BSL `default` Available (validated 58s).
- Metrics API served; cert-manager CRDs + issuer present.
- GatewayClass `eg` Accepted; existing Gateway = `sigstore/sigstore-gateway` (172.30.140.110).
- MetalLB pool `p6-ingress-pool` 172.30.140.110-119 (portal can take .111+).
- NetworkPolicy: NONE in portal/envoy-gateway-system (no default-deny baseline).

## Registry / builder access

- Registry `git.aiopslab.online` reachable; engineer FORGEJO_TOKEN authenticates and
  CAN push/pull to `aiopslab/otus-diplom-portal` (verified with throwaway tag, deleted).
- Forgejo Actions runners list: NOT readable by engineer token ("user should be the
  owner of the repo") — runner registration is owner-gated.

## Result

G0 PASS — Git state agreed; baseline healthy; permitted deployment surface
identified; registry access confirmed. No drift.
