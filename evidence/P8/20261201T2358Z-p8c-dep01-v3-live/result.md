# P8C cluster part of #340 — DEP-01 / SCL package v3 + fresh live inventory (issue #341)

Captured: 2026-12-01T23:57Z – 2026-12-02T00:05Z (UTC), host node-01 (`172.30.140.101`),
namespace `portal`, context `kubernetes-admin@pak-portal`.
Branch: `engineer/341-dep01-inventory-prep` (PR #343).
Everything in this directory was produced by read-only commands (`get`, `logs`,
`curl`, `--dry-run=server`) — **0 mutating calls against the cluster in this run**.

## 1. Gate: still CLOSED, and it is not my part to open it

```
$ bash ops/p8c/release-precondition.sh
versions.lock: registry=ghcr.io/dedvmedved-dot/otus-diplom-portal digest=NOT_VERIFIED
GATE=CLOSED reason=versions.lock-image.digest=NOT_VERIFIED (release not consumed)
rc=1
```

Facts behind it (`30-release-state.txt`, `12-registry.txt`):

| fact | value | source |
|---|---|---|
| `main` head | `4a4336a3f34bdce963eeb03593aaae3151df54ac` (unchanged) | `git ls-remote` |
| `portal/versions.lock:image` | `ghcr.io/dedvmedved-dot/otus-diplom-portal`, `digest: NOT_VERIFIED` | this tree |
| `images.lock` | no `otus-diplom-portal` entry | this tree |
| Forgejo registry `/v2/_catalog` | `{"repositories":["aiopslab/fulcio"]}` | authenticated GET |
| `/v2/aiopslab/otus-diplom-portal/tags/list` | HTTP 404 `NAME_UNKNOWN` | authenticated GET |
| PR #342 (release bump) | open, `merged=false`, mergeable, approvals: 0 (`REQUEST_REVIEW` only) | Forgejo API |
| PR #343 (this package) | open, head before this pass `d82e26e`, `REQUEST_CHANGES` ×2 | Forgejo API |

Therefore step 3/4/5 of #340 (switch image → DEP-01 → SCL) **cannot** run: there is
no verified registry digest to switch to, and no OWNER_GATE/run to produce one.
The release and the owner gate are the architect's/owner's part by the #341 split;
I did not simulate either.

## 2. Live inventory (read-only, verbatim dumps 01–13)

| object | state |
|---|---|
| cluster | v1.36.2, node-01/02/03 = 172.30.140.101–103, containerd 2.3.3, all Ready (`01-node.txt`) |
| Deployment `portal` | 1/1, `docker.io/local/otus-diplom-portal:r1`, `imagePullPolicy=Never`, `nodeSelector=node-01` (`03-deploy.yaml`) |
| actual running imageID | `docker.io/library/import-2026-12-02@sha256:114e0e7057e04e1edc7b8e6172647ab8ad417af2707ad436c4d661cb3c945147` — **not** the claimed manifest digest `sha256:7294914…` (`04-pods-imageid.txt`) |
| Service/endpoints | `portal` 10.111.251.179:80 → 10.244.190.41:8080 (`05-svc-endpoints.txt`) |
| mgmt probes | `/startupz|/readyz|/livez` = 200/200/200, `/healthz` = 404 (by contract), Service API without creds = 401 (`10-probes.txt`) |
| NetworkPolicy in `portal` | **0**; cluster-wide only the foreign `sigstore/sigstore-https-ingress` (`06-netpol-hpa-pdb.txt`) |
| HPA | **0 in the whole cluster** (same file) |
| PDB | only operator ones: `portal-db` (min 1, allowed 1, uid `8b9a3b19…`), `portal-db-primary` (min 1, allowed 0, uid `30c03b11…`) |
| CNPG `portal-db` | 3/3 ready, primary `portal-db-2`, 2 `streaming`, PG 17.10 (`07-cnpg.txt`, `08-db-activity.txt`) |
| migrator | Job `portal-migrate-0001` Complete, log `migration version 1 applied (checksum 53e37c762d9e)`, ledger `1 | 53e37c76…fbe7 | 4c09d6b4…7acf` (`09-migrator.txt`) |
| publication | anonymous `https://chaos.jms-learnops.ru/api/v1/health` = 401, LE cert valid to 2027-03-01 (`11-publication.txt`) |

## 3. Second architectural review (REQUEST_CHANGES on `d82e26e`) — all four items fixed in this branch

| # | finding | fix | proof |
|---|---|---|---|
| 1 | registry token passed as `curl -u` in argv | `registry_manifest_probe` uses `curl -K -` (config from stdin) | T28; `git diff` of `lib.sh` |
| 2 | shared journal → an unwind could delete a previous run's objects; journal-write error after `create` ignored | per-run journal `journal-<RUN_ID>.tsv`; gate refusal precedes `journal_init` and `CREATED=0` ⇒ rollback never attempted; failed `journal_add` deletes the object by uid and aborts | T29, T36 |
| 3 | `path@digest` substring ignored registry/boundaries; selector read but not used | `image_ref_eq` — exact comparison of the full reference (host+path+digest, only runtime prefixes canonicalised) in gate/postcheck/switch; pod query uses `spec.selector.matchLabels`; all Ready pods iterated | T24, T25, T26, T30, T31, `13-exact-ref-live-check.txt` |
| 4 | DNS asserted from the Git file; PDB not checked; refused cluster-wide LIST read as empty | `dns_live_assert` on the LIVE object (read error = FAIL); `foreign_objects` covers netpol+hpa+pdb and fails on a refused LIST | T32, T33, T34, T35, live `22-live-postcheck-baseline.txt` |

Offline harness after the fixes: **PASS=36 FAIL=0** (`24-offline-harness.txt`),
`bash -n` + `shellcheck -S warning` clean (`25-lint.txt`).

Ad-hoc verification (no canonical suite exists in this repository):
`26-adhoc-verification.txt` — 24 structural/behavioural checks (`PASS=24 FAIL=0`),
including the live read-only gate. Its first pass **caught a regression I had just
introduced**: the new `live-inventory.sh` passed the Forgejo token via `curl -u`
(i.e. the very defect of review item 1). Fixed to the stdin config form
(`curl -K -`) before the commit; V03 now passes.

## 4. Live verification on the real API server (no mutation)

1. `release-precondition.sh` → `GATE=CLOSED`, rc 1 (`20-live-gate.txt`).
2. `dep01-apply.sh --dry-run --keep-tunnel --migrator-probe --scl` → all 9 objects
   accepted by the API server (`--dry-run=server`), `DRYRUN_RC=0`, journal 0 rows,
   netpol/HPA/PDB and the Deployment identical before and after
   (`21-live-dep01-dryrun.txt`, `20b-live-prestate.txt`, `21b-live-poststate.txt`).
3. `postcheck.sh` on the current state → `POSTCHECK=FAIL` **only** on the
   release-dependent criteria: digest/imageID, five policies, LIVE DNS read (objects
   absent), HPA, PDB, authorized 200 (no `portal-operator` credentials in my hands —
   fail-closed, not a pass). Everything independent of the release passes:
   probes, closed API, portal→DB backend, migrator ledger, CNPG, operator PDBs,
   `foreign_objects=0` (`22-live-postcheck-baseline.txt`).
4. UID precondition on the live API: `DELETE /api/v1/namespaces/portal/services/portal`
   with a foreign uid → `409 Conflict … the UID in the precondition does not match`,
   service and endpoints unchanged (`23-live-uid-precondition-proof.txt`).
5. Exact-reference check on live bytes + the synthetic foreign-host counterexample
   the old substring check accepted (`13-exact-ref-live-check.txt`).

## 5. What is still open (and whose it is)

| item | owner |
|---|---|
| merge PR #342 into protected `main` | owner (`gitaiopslab` is the only merge-allowlisted user; engineer gets 405) |
| workflow dispatch with OWNER_GATE (`run_id`/`run_attempt`/`GITHUB_WORKFLOW_SHA`) → image in registry with verified digest | owner + architect |
| after that: `release-precondition.sh` → `switch-image.sh --pull-secret …` → `dep01-apply.sh --keep-tunnel --migrator-probe --scl --recreate` → `postcheck.sh --since …` | engineer (this package, unchanged, one command each) |
| `Secret/portal-registry-pull` in ns `portal` if the registry requires pull credentials | owner (credential; `switch-image.sh` fails closed with `pull-secret-missing` instead of inventing one) |
| `portal-operator` Basic Auth for the authorized-200 criterion | owner (credential) |

Mutating objects created or modified by this issue so far: **none**.