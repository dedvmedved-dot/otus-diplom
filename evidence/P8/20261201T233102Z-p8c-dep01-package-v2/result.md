# #341 / #340 — DEP-01 + SCL: live inventory (refresh) and review-v2 execution package

Run: 2026-12-01T23:31Z … 2026-12-01T23:48Z · host 337424.fornex.cloud (Edge) + node-01
en (KUBECONFIG=/etc/kubernetes/admin.conf, ctx `kubernetes-admin@pak-portal`, v1.36.2)
Role: engineer (cluster part of #340). **Mutations in this run: 0.**

## Verdict

The cluster part cannot be executed yet, and that is a decision made by the gate, not a
blocked ticket: `GATE=CLOSED reason=versions.lock-image.digest=NOT_VERIFIED (release not
consumed)`. `portal/versions.lock` on `main` still points at
`ghcr.io/dedvmedved-dot/otus-diplom-portal` with `digest: NOT_VERIFIED`, `images.lock` has
no portal entry, the Forgejo registry serves only `aiopslab/fulcio`
(`aiopslab/otus-diplom-portal` → 404 `NAME_UNKNOWN`), and release PR #342 is unmerged
(open, mergeable, head `ce5001cc35c6`).

What was delivered instead is everything that does not depend on the release: a fresh
read-only inventory, and a rewritten DEP-01/SCL package that closes all four review
findings of #343 plus a 23-check offline harness with the negative tests that were
demanded. Every live-runnable path was exercised read-only against the real API server.

## Review findings (PR #343, REQUEST_CHANGES @ 23:26Z) → what changed

| # | finding | fix | proof |
|---|---|---|---|
| 1 | rollback did GET uid, then DELETE by name; create_obj re-GET the uid | delete is now one API call with `DeleteOptions.preconditions.uid` (`k_delete_uid` → `kubectl delete --raw .../kind/name -f -`); uid is taken from the **create response** | `43-live-uid-precondition-proof.txt` (foreign uid → 409 Conflict, object intact, uid unchanged); T07/T09 |
| 2 | a create error after S2a bypassed `hard`/rollback and left deny in place | single unwind path in an `EXIT` trap; `abort` is the only failure exit; rollback runs once, in reverse order | T11: injected create failure at S2b → `UNWIND=COMPLETE`, both created policies removed, only pre-existing objects left |
| 3 | registry path dropped twice (lost `aiopslab`); pod check read `spec.image[0]` | `split_registry_ref` keeps host/path apart; gate compares **`status.containerStatuses[].imageID` of every Ready pod** | T06 (`path=aiopslab/otus-diplom-portal`), T05 (pod running another imageID → GATE=CLOSED), T17 |
| 4 | postcheck only printed missing netpol; `api_probe` never affected rc; no authorized/DNS/DB/migrator check | every criterion is hard; authorized 200 through the real publication path (creds via stdin, never in argv); DB proof from `pg_stat_activity` client_addr; migrator Job **and** ledger; DNS shape assertion | T13–T18; `42-live-postcheck-baseline.txt` |

## Live inventory refresh (read-only, verbatim files)

| file | content |
|---|---|
| 01-cluster-versions.txt | kubectl v1.36.2, nodes node-01/02/03 = 172.30.140.101-103 |
| 02-ns-portal-objects.txt | ns portal objects (deploy 1/1, svc, job, no netpol/hpa) |
| 03-deploy-portal.yaml | live Deployment: `docker.io/local/...:r1`, `imagePullPolicy: Never`, `nodeSelector kubernetes.io/hostname=node-01` |
| 04-pods-imageid.txt | pod `imageID=docker.io/library/import-2026-12-02@sha256:114e0e70…` — differs from the claimed manifest digest `sha256:7294914…`; this is why the gate now reads imageID, not spec.image |
| 05-svc-endpoints.txt | Service 10.111.251.179:80 → endpoint 10.244.190.41:8080 |
| 06-netpol-hpa-pdb.txt | netpol **0**, HPA **0 cluster-wide**, PDB = operator-managed `portal-db` (min 1, allowed 1) and `portal-db-primary` (min 1, allowed 0) |
| 06b-pdb-uid.txt | PDB uids `8b9a3b19…` / `30c03b11…` (must never be touched) |
| 07-cnpg-status.txt, 07b-cnpg-detail.txt | `portal-db` 3/3, primary portal-db-2, 2 × `streaming` (10.244.184.22, 10.244.254.108) |
| 08-pg-activity.txt | portal pod 10.244.190.41 holds 2 idle backends |
| 09-migrator.txt, 09b-migration-ledger.txt | Job Complete 1/1, log `migration version 1 applied (checksum 53e37c762d9e)`, ledger `1 | 53e37c762d9e…fbe7 | 4c09d6b4a85e…7acf` |
| 10-external-publication.txt | https://chaos.jms-learnops.ru → 401, LE cert CN=chaos.jms-learnops.ru valid to 2027-03-01 |
| 44-registry-and-release-state.txt | `_catalog=["aiopslab/fulcio"]`, portal path 404, PR #342 open |
| 45-pod-imageid-prestate.txt | pre-release runtime image identity |

## Package v2 (ops/p8c)

`release-precondition.sh` (gate) · `switch-image.sh` (new: pins the digest, drops
`Never`/`nodeSelector`, recreates the pod by uid, verifies `imageID`, `--revert`)
· `dep01-apply.sh` (S1→S2a→S2b→S3 [+tunnel addendum] → S3b migrator probe → SCL →
recreate; one EXIT-trap unwind) · `dep01-rollback.sh` (uid precondition, reverse order,
`--dry-run` sends nothing) · `postcheck.sh` (11 hard criteria) ·
`migrator-probe.yaml` (S3b, so the migrator policy is actually exercised) ·
`tests/run-tests.sh` + `tests/mock-lib.sh` (23 checks).

## Live verification (read-only)

* gate on the real state → `40-live-gate.txt`: `GATE=CLOSED`, rc 1.
* `dep01-apply.sh --dry-run --keep-tunnel --migrator-probe --scl` → `41-live-dep01-dryrun.txt`:
  all 9 objects **accepted by the API server** (`--dry-run=server`), `DRYRUN_RC=0`,
  netpol/HPA/PDB unchanged before and after, journal 0 lines.
* `postcheck.sh` on the pre-release state → `42-live-postcheck-baseline.txt`: PASS on
  probes, closed API, DNS shape, live DB backend, migrator ledger, CNPG 3/3, operator
  PDBs, "nothing outside ns portal"; FAIL exactly on the release-dependent criteria
  (digest-pinned image, imageID, five policies, HPA, PDB) and on authorized-200, which
  is fail-closed because the `portal-operator` credential is owner-held and was not
  provided. No credential is stored in the repo or the evidence.
* `43-live-uid-precondition-proof.txt`: DELETE of `services/portal` with a foreign uid →
  `Error from server (Conflict) … the UID in the precondition … does not match`, object
  and uid unchanged afterwards. This is the exact call `dep01-rollback.sh` makes.

## Tests (offline, no cluster)

`46-offline-harness.txt` — `PASS=23 FAIL=0`, `RESULT=ALL_PASS`, run both on the Edge and
on node-01. `47-syntax-and-lint.txt` — `bash -n` rc 0, `shellcheck -S warning` rc 0,
every manifest parses and is namespaced to `portal`.

## За владельца (decisions taken here)

1. **Tunnel addendum stays opt-in but is mandatory in the documented live command.**
   `p8c-portal-flows` admits ingress only from the Envoy dataplane 5-label identity, and
   Gateway `portal-gateway` does not exist in the cluster; without the addendum the
   public UI dies while `/readyz` stays green. I keep the temporary nginx/ssh path alive
   during the rollout (two /32, TCP 8080 only) instead of accepting a silent partial
   outage.
2. **A migrator probe (S3b) was added to the package.** The migrator policy would
   otherwise never be exercised (the original Job completed before any policy existed).
   The probe is idempotent (ledger checksum compare), completes, then is removed by uid.
3. **`postcheck.sh` fails when credentials are absent** instead of treating the
   authorized-200 criterion as optional.
4. **The rebuild of #343's own review record was done in the same branch**, per the
   architect's instruction "исправить в этой же ветке, без новой цепочки" — no new review
   chain was opened; PR #343 was updated instead.
5. **No workaround was invented for the gate.** OWNER_GATE/registry publication remains
   the architect/owner part; the engineer path is ready and stops at the gate by design.

## Not done (and why)

Deployment switch, DEP-01 S1–S3, SCL HPA/PDB, recreate test — all blocked by the gate
above. They are implemented, dry-run-validated against the live API server and covered by
negative tests; they require only the verified digest to be published.

## Open item that is genuinely owner-level

`portal-registry-pull` Secret does not exist in ns `portal` (secret list: barman-s3-ca,
barman-s3-credentials, db-app, db-ca, db-replication, db-server, ui-auth). If the Forgejo
registry requires a pull credential, the owner supplies it; `switch-image.sh
--pull-secret portal-registry-pull` verifies its existence and fails closed
(`pull-secret-missing`) rather than creating one.
