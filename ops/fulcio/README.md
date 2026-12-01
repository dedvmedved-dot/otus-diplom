# Fulcio rollback — fail-safe procedure (task #307)

`rollback.sh` is the corrected rollback procedure for the Fulcio Deployment in
`pak-portal` (`ns/sigstore`, `deployment/fulcio`). It is repository-only
material: it has never been executed against the cluster, and it changes no
cluster state by itself.

## Why a new file instead of fixing the old one

`evidence/P8/20261201T0300Z-304-fulcio-image-mutation/rollback.sh` is
historical evidence of order #304 and is left byte-identical (the suite in
`tests/fulcio/test_rollback_safe.py` asserts this against `git`). It had two
defects, both reported in #306/#307:

| # | Defect | Consequence |
|---|--------|-------------|
| D1 | `delete secret fulcio-registry-pull` ran unconditionally, after the wait | Secret removed even when the restore failed or the rollout never completed — pods of the new image can no longer pull |
| D2 | last statement was `echo`; `RS=$?` was captured but never used as the exit status | script always exited `0`; `apply ... \|\| echo` also swallowed apply errors |

## What the corrected procedure guarantees

1. **Secret is removed only after a verified success.** Verification compares
   the read-back Deployment against the saved pre-mutation manifest on three
   axes: container image (exact string **and** digest), canonical pod-template
   sha256, and `imagePullSecrets`.
2. **Ownership is checked before anything runs.** If the pre-mutation
   `imagePullSecrets` already reference the Secret, the procedure refuses
   (code 17): that Secret was not created by order #304 and removing it would
   break pulls.
3. **Every failure keeps the Secret and exits non-zero** — restore error,
   `rollout status` error, unreadable/unparsable state, image mismatch,
   template mismatch, `imagePullSecrets` drift, budget exceeded.
4. **One wait budget, hard-capped below 2 minutes.** Default `--budget 90`,
   accepted range `1..119`; `120` is rejected before any `kubectl` call. Each
   `kubectl` call is charged against the same deadline and executed under a
   real `timeout` (SIGTERM, then SIGKILL 2 s later — a 137 is reported as
   budget exhaustion, not as a generic kubectl error), so the procedure cannot
   hang past its budget; exceeding it prints
   `RESULT=FAIL code=12 reason=budget-exceeded`.
5. **No return code is masked.** Every `kubectl` rc is captured explicitly
   (`kubectl … ; rc=$?`, no `|| echo`), logged with the phase label, and the
   script's exit status *is* the outcome. `RESULT=FAIL code=N reason=<slug>
   secret=<state>` is the machine-readable last line on every failure;
   `RESULT=PASS code=0 …` on success.

## Usage

Derive the three expectations from the saved pre-mutation manifest (the same
canonicalization is used on both sides, so no hand-computed hashes):

```bash
python3 ops/fulcio/fulcio_rollback_state.py expected \
  --manifest evidence/P8/20261201T0300Z-304-fulcio-image-mutation/fulcio-deploy-pre.yaml
```

Run the rollback (operator host with `KUBECONFIG` already exported; order #304
used `KUBECONFIG=/etc/kubernetes/admin.conf`, this script does not override it):

```bash
KUBECONFIG=/etc/kubernetes/admin.conf ops/fulcio/rollback.sh \
  --pre-manifest /root/299-mut/fulcio-deploy-pre.yaml \
  --budget 90
```

Explicit expectations are also accepted, which is what the offline suite does:

```bash
ops/fulcio/rollback.sh \
  --kubectl ./stub-kubectl \
  --expected-image 'ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6…809f' \
  --expected-template-sha256 11b9…41d9 \
  --budget 30
```

`--keep-secret` skips step 4 on success (useful when the Secret must stay for
subsequent pulls); the deployment state is still verified.

## Exit codes

| Code | Meaning | Secret |
|------|---------|--------|
| 0 | restored + verified | absent (or kept with `--keep-secret`) |
| 10 | restore failed (`rollout undo` and pre-manifest apply both failed) | kept |
| 11 | rollout did not complete (`rollout status` rc≠0) | kept |
| 12 | wait budget exceeded (< 120 s hard cap) | kept |
| 13 | image string/digest differs from pre-state | kept |
| 14 | pod template differs from pre-state | kept |
| 15 | state unreadable/unparsable (outcome unknown) | kept |
| 16 | `imagePullSecrets` differ from pre-state | kept |
| 17 | usage/precondition error (no `kubectl` call made; includes a pre-state that already references the Secret) | kept |
| 20 | restored + verified, Secret deletion failed | may remain |

## Offline verification

```bash
python3 tests/fulcio/test_rollback_safe.py -v
```

The suite drives `rollback.sh` with a stub `kubectl` (no cluster, no
mutations): success, every error code above, budget exhaustion, ordering
(delete strictly after verification), `--timeout` slicing, and the guarantee
that the #304 evidence file is untouched.

## Known limitations

- The canonicalization treats `null` and a missing key as equivalent, and
  ignores server-side churn outside `spec.template` (revision annotations are
  not compared). Anything inside `spec.template` is compared exactly.
- `rollout undo` with no previous revision falls back to `apply -f
  <pre-manifest>`; a saved manifest that contains `metadata.uid`/
  `resourceVersion` can be rejected by the API server, in which case the
  procedure fails closed (code 10) and keeps the Secret.
- The procedure does not touch certificates, CT, `trust-anchors`, Portal or CA
  material; it is limited to the Deployment and the pull Secret of order #304.
