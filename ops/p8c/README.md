# ops/p8c — DEP-01 / SCL execution package (#341, cluster part of #340)

Everything here is **prepared, tested offline, and NOT applied**. Applying any of it
requires the gate below to be OPEN; today it is CLOSED (see "current gate state").

## Order of the live run (after the release is verified)

```bash
export KUBECONFIG=/etc/kubernetes/admin.conf
export FORGEJO_TOKEN=...            # registry read token, never echoed
export PORTAL_BASIC_USER=...        # portal-operator basic auth (owner-held)
export PORTAL_BASIC_PASS=...
# or: export PORTAL_BASIC_AUTH_FILE=/root/.portal-basic-auth  ("user:pass")

# 0. gate — prints GATE=OPEN|CLOSED and the exact reason
bash ops/p8c/release-precondition.sh

# 1. move the Deployment onto the verified digest, recreate the pod, re-probe
bash ops/p8c/switch-image.sh --pull-secret portal-registry-pull

# 2. DEP-01 S1 -> S2a -> S2b -> S3 (+tunnel addendum) -> S3b migrator -> SCL, then
#    the recreate test; every step has a probe, any failure unwinds by itself
bash ops/p8c/dep01-apply.sh --keep-tunnel --migrator-probe --scl --recreate

# 3. acceptance, read-only
bash ops/p8c/postcheck.sh --since "$(date -u -d '-30 min' +%Y-%m-%dT%H:%M:%SZ)"
```

Dry run (no mutation; validates parsing + API acceptance of every object):
`bash ops/p8c/dep01-apply.sh --dry-run --keep-tunnel --migrator-probe --scl`

Rollback of a live run (UID-preconditioned, reverse order):
`bash ops/p8c/dep01-rollback.sh --from-journal /var/tmp/p8c-dep01-state/journal.tsv`
Plan only, sends no request: add `--dry-run`.

## Current gate state (2026-12-02T00:00Z)

`GATE=CLOSED reason=versions.lock-image.digest=NOT_VERIFIED (release not consumed)`
— `portal/versions.lock` on `main` still points at `ghcr.io/...` with
`digest: NOT_VERIFIED`, `images.lock` has no portal entry, the Forgejo registry only
serves `aiopslab/fulcio`, and release PR #342 is unmerged. Nothing in this directory
may be applied before that changes.

Live evidence of exactly that (read-only, no mutation): `evidence/P8/20261201T2358Z-p8c-dep01-v3-live/`
— `20-live-gate.txt`, `21-live-dep01-dryrun.txt` (9 objects accepted by the API
server with `--dry-run=server`, journal 0 rows, pre/post state identical),
`22-live-postcheck-baseline.txt` (FAIL only on release-dependent criteria),
`23-live-uid-precondition-proof.txt` (DELETE with a foreign uid → 409, object and
uid unchanged).

## Review-pass guarantees (2nd architectural review, #340)

| review point | what the code does now | regression test |
|---|---|---|
| 1. registry token in `curl -u` argv | `registry_manifest_probe` reads the credential from stdin (`curl -K -`), so it never appears in `argv` / `ps` | T28 (stub `curl` proves argv has no token, stdin has it) |
| 2. shared journal, unwind of a previous run, ignored journal-write error | journal is per run (`journal-<RUN_ID>.tsv`); a gate refusal happens before `journal_init` and `CREATED=0`, so no rollback is even attempted; a failed `journal_add` deletes the just-created object **by uid** and aborts | T29 (stale journal + closed gate → object survives, no DELETE), T36 (unwritable journal → object removed by uid, rc=1) |
| 3. `path@digest` substring ignored the registry host / selector read but unused | `image_ref_eq` compares the FULL reference (host+path+digest) after canonicalising only the runtime prefixes (`docker.io/library/x`, `index.docker.io/`), in gate **and** postcheck **and** switch; the pod query uses the Deployment's own `spec.selector.matchLabels`; every Ready pod is checked | T24/T25 (foreign host → closed), T26 (canon unit), T30 (second Ready pod on another image), T31 (query carries the Deployment selector) |
| 4. DNS checked against the Git file, PDB skipped, refused LIST read as empty | `dns_live_assert` reads the LIVE NetworkPolicy and fails if it cannot be read; `foreign_objects` checks netpol+hpa+**pdb** and treats a refused cluster-wide LIST as a failure | T32 (live object differs from a correct file → FAIL), T33 (unreadable → FAIL), T34 (our PDB in a foreign ns), T35 (LIST refused → FAIL) |

## What each script guarantees

| script | guarantee |
|---|---|
| `release-precondition.sh` | read-only; refuses with a reason unless lock + `images.lock` + registry bytes + every Ready pod's `imageID` agree. `--allow-unswitched` waives only the last check (used by the switch itself). |
| `switch-image.sh` | saves the pre-state, pins `image@digest` by container name, drops `nodeSelector`/`Never`, optionally sets `imagePullSecrets` (verified to exist), recreates the pod by UID precondition, requires probes + authorized 200. `--revert` restores the pre-state. |
| `dep01-apply.sh` | `kubectl create` only (never adopts), uid taken from the create response, journal row per object, ONE unwind path in an `EXIT` trap for every failure after the first creation — including the create error that used to leave `default-deny` behind. |
| `dep01-rollback.sh` | deletes only objects recorded in the journal, in reverse order, each as `DeleteOptions.preconditions.uid` evaluated by the API server (a replaced object yields 409 and survives). `--dry-run` sends no request at all. |
| `postcheck.sh` | every printed criterion is hard (rc=1 on failure): digest-pinned image **and** pod `imageID`, probes, closed API, authorized 200 through the real publication path, five policies, DNS shape, a live PostgreSQL backend from the portal pod, migrator Job + ledger, CNPG 3/3 + operator PDBs, HPA/PDB, nothing outside ns `portal`. |
| `migrator-probe.yaml` | one migrator run under the final policies (S3b) — proves migrator DNS/5432, then removed by uid. Idempotent no-op by contract (ledger checksum compare). |

## Credentials policy

No credential is stored, printed or written to evidence. `FORGEJO_TOKEN` is only used
for registry GETs; the publication credentials are read from the environment (or a
file) and passed to curl through stdin (`-K -`), so they never appear in `argv`.
Absent credentials make `pub_authorized_ok` report `NO CREDENTIALS` and fail —
fail-closed, never a silent pass.

## Tests

```bash
bash ops/p8c/tests/run-tests.sh        # 36 checks, offline, no cluster
bash ops/p8c/tests/run-tests.sh -v     # with each script's full output
```

The harness mocks only the transport (`tests/mock-lib.sh` via `P8C_TEST_LIB`), so the
real journal, trap, ordering and rc logic run. Covered negatives: object replaced
under us (uid mismatch), `--dry-run` sends no DELETE, create error after `default-deny`
unwinds everything, missing policy fails postcheck, unauthorized publication fails,
API answering 200 without credentials fails, wrong pod `imageID` closes the gate,
absent credentials fail closed, switch refuses while the gate is closed, a foreign
registry host with the same `path@digest` closes the gate, the registry token never
enters `argv`, a stale journal is never unwound on gate refusal, an unwritable
journal removes the created object by uid, the LIVE policy (not the file in Git)
must open DNS 53/UDP+TCP, an unreadable live policy fails, our PDB in a foreign
namespace is reported, and a refused cluster-wide LIST fails the criterion.
