# P8C DEP-01 package — review pass 3 live evidence (#341 / part of #340)

Date: 2026-12-02T00:31–00:33Z
Host: node-01 (172.30.140.101), `KUBECONFIG=/etc/kubernetes/admin.conf`, cluster v1.36.2
Branch: `engineer/341-dep01-inventory-prep`
Code under test: the working tree after the fixes for the 3rd architectural review
(https://git.aiopslab.online/aiopslab/otus-diplom/pulls/343#issuecomment-17842),
on top of commit `3b7dcb3` (evidence of the b30ed7d re-check).

`EXECUTION=HELD_BY_GATE` is unchanged: the release gate is still CLOSED, so nothing
was applied. Mutations in the cluster during this pass: **0** (proved by `63`).

## What the review asked for and what was done

| review item (comment 17842) | change | proof |
|---|---|---|
| 1. journal: id to the second, inherited `JOURNAL` wins, append allows old rows | `journal_new_run` reserves a NEW file with an atomic O_EXCL create (`set -o noclobber`), retries `-1…-99` on collision, **ignores an inherited `JOURNAL`** (and says so), refuses to run in a subshell (the export would be lost); `journal_init` refuses a non-empty file; `RUN_ID` now carries `-<pid>` | `65` (one journal, `rows=0`), T37/T38 |
| 2. `deploy_selector` used `jsonpath={range $k,$v := …}` (kubectl rejects it) and both recreate branches used the result unchecked | Go template `{{range $k,$v := .spec.selector.matchLabels}}…`, rc propagated, empty/garbage rejected; `dep01-apply.sh` and `switch-image.sh` read → check rc → check non-empty → only then query pods; `postcheck.sh` has its own hard verdict for the selector | `65` (`deploy_selector_rc=0 selector=app.kubernetes.io/name=pak-portal`), `64` (`PASS Deployment selector read from the live Deployment`), T39/T42/T43 |
| 3. DNS grep did not bind peer, port and protocol (5353/UDP+5353/TCP passed) | `dns_shape_assert` parses `spec.egress` structurally: rules are split, each rule's `to:`/`from:` peer is bound to THAT rule's `ports:`, port numbers compared exactly (53 ≠ 5353), unparseable ⇒ fail | `65` (`file_assert_rc=0` on the real manifest; `live_assert_rc=1` NotFound — the policy is not applied yet), T40/T41/T19 |
| re-run server-side dry-run with a unique journal, before/after snapshots and SHA | `00-runner.sh` does exactly this | `60`–`63` |

## Live results

* `61`: `dep01-apply.sh --dry-run --keep-tunnel --migrator-probe --scl` → **rc=0**;
  all 9 objects accepted by the API server with `--dry-run=server`
  (6 NetworkPolicy, Job, HPA, PDB); the journal of this run is
  `journal-20261202T003155Z-2000290.tsv` with **0 rows** (nothing persisted);
  the migrator Job name carries the same unique run id.
  `authorized 200 through the publication path` reports `NO CREDENTIALS`
  (owner-held basic auth is not present on this host) — a dry run records it and
  does not gate on it.
* `60`/`62`/`63`: snapshots before and after the dry run are byte-identical —
  same objects, same uids, same `resourceVersion`s, same `generation`; netpol=0,
  hpa=0, pdb=2 (both operator-owned). `diff_rc=0`.
* `64`: read-only postcheck baseline. PASS: selector read, mgmt 200/200/200,
  closed anonymous API, live PostgreSQL backend from the portal pod, migrator Job +
  ledger `version=1`, CNPG 3/3 + both operator PDBs, no object outside `portal`.
  FAIL only on release-dependent criteria (image still `docker.io/local/...:r1`
  with `Never` + `nodeSelector=node-01`, pod `imageID` not the locked digest,
  five policies absent, HPA/PDB absent, authorized 200 not evaluable without the
  owner's credentials).
* `66`: the gate, re-measured: `origin/main:portal/versions.lock` →
  `registry: ghcr.io/dedvmedved-dot/...`, `digest: NOT_VERIFIED`; `images.lock`
  has no portal entry (working tree identical to `origin/main`); registry
  `/v2/_catalog` → `["aiopslab/fulcio"]`; `aiopslab/otus-diplom-portal/tags/list`
  → 404, control `aiopslab/fulcio` → 200 (the credential and the probe work);
  release PR #342 still unmerged.

## Boundaries

No `switch-image.sh`, no `dep01-apply.sh` without `--dry-run`, no `--recreate`, no
rollback against live objects. CNPG Cluster, Velero, LINSTOR/DRBD, S3 and foreign
namespaces were not touched. No credential is present in any file here: the
registry token was passed to curl through stdin (`-K -`) and never printed.
