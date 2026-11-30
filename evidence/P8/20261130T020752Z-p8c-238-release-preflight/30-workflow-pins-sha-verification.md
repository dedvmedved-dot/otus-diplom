# 30 — workflow/policy pin verification + corrected candidate (P8C #238)

Role: engineer (hermes-5.187.1.37-engineer). UTC 2026-11-30. Working branch
`engineer/238-release-preflight-pins`, based on the accepted candidate source
`18d15a28ee3d9102e3611a6b540953059d2363d5` (from #234/#236). Read-only except the
workflow re-pin. NO dispatch, NO sign, NO push, NO apply, NO lock→VERIFIED.

## 1. Full commit/blob SHA — main vs candidate (recorded separately)

| Quantity | main | candidate |
|---|---|---|
| HEAD commit | `03a2af14027019803374bc4ed885af0fac8f29ee` | `18d15a28ee3d9102e3611a6b540953059d2363d5` |
| workflow blob `.forgejo/workflows/p8c-portal-forgejo-release.yml` | `1805c93d3515c9262c45b99302fa1ef20581daaa` | `3eb5af50b77583375c892afa70dced94a5b06ca6` |
| tools tree (PINNED_TOOLS_SHA) | `32a38ea1223ab8b0e10913a3c32c95d62c2661c6` | `32a38ea1223ab8b0e10913a3c32c95d62c2661c6` |
| source tree sha256 (ls-tree names) | `e273368f…` (4c09d6b4) | `a77b600b…` (18d15a28) |

Commands used (repo root):

    git rev-parse origin/main            # 03a2af14027019803374bc4ed885af0fac8f29ee
    git rev-parse 18d15a28               # 18d15a28ee3d9102e3611a6b540953059d2363d5
    git ls-tree origin/main .forgejo/workflows/p8c-portal-forgejo-release.yml
    git ls-tree 18d15a28   .forgejo/workflows/p8c-portal-forgejo-release.yml
    python3 -c "import hashlib,subprocess; t=subprocess.run(['git','ls-tree','-r','--name-only','<ref>'],capture_output=True,text=True,check=True).stdout.splitlines(); print(hashlib.sha256(('\n'.join(sorted(t))+'\n').encode()).hexdigest())"

## 2. Pin consistency vs template + lock files

Lock files: `portal/tools/pins.lock.json`, `portal/versions.lock`.
Template: `portal/tools/p8c-portal-forgejo-release.yml.template` (in the tools tree
`32a38ea`, the Forgejo variant with `<FORGEJO_*_SHA>` placeholders).

| Pin | lock files say | main workflow (BEFORE) | candidate (BEFORE) | verdict |
|---|---|---|---|---|
| checkout action | `11bd71901bbe5b1630ceea73d27597364c9af683` (v4.2.2) | `11d5960a…` STALE | `11d5960a…` STALE | ✗ re-pinned |
| source SHA | candidate `18d15a28…` (accepted #234) | `4c09d6b4…` (#231) | `4c09d6b4…` (#231) | ✗ re-pinned |
| source tree sha256 | recompute for 18d15a28 → `a77b600b…` | `e273368f…` (4c09d6b4) | `e273368f…` (4c09d6b4) | ✗ re-pinned |
| tools SHA | `32a38ea…` (tools tree) | `32a38ea…` | `32a38ea…` | ✓ unchanged |
| GO | 1.27.4 / `7226736c…` | 1.27.3 / `65efbc80…` | 1.27.4 / `7226736c…` | ✓ (candidate already bumped) |
| buildkit/rootlesskit/syft/trivy/cosign | v0.34.0 / v2.3.1 / v1.55.0 / v0.76.0 / v3.1.3 | same | same | ✓ |
| postgres test image | `postgres:17.10-bookworm@sha256:9b18b783…` | same | same | ✓ |
| upload-artifact action | `65462800…` | `65462800…` | `65462800…` | ✓ |
| independent policy pin | `POLICY_WORKFLOW_SHA` repo secret (out-of-band) | referenced via `secrets.*` | referenced via `secrets.*` | ✓ (see §3) |

### Re-pin performed (the "corrected candidate workflow")

In `.forgejo/workflows/p8c-portal-forgejo-release.yml`:

1. checkout action SHA: `11d5960a326750d5838078e36cf38b85af677262`
   → `11bd71901bbe5b1630ceea73d27597364c9af683` (6 occurrences; matches
   pins.lock.json + versions.lock `actions.checkout`).
2. `PINNED_SOURCE_SHA`: `4c09d6b4a85e2d021516244988f48b92eade7acf`
   → `18d15a28ee3d9102e3611a6b540953059d2363d5` (the accepted candidate SOURCE,
   NOT the report SHA).
3. `PINNED_SOURCE_TREE_SHA256`: `e273368f01ef242d1fe267647d0c8c1c18f84cfc52e99f9d3974a51bccc13e01`
   → `a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18`
   (recomputed with the exact `verify_source_tree_complete` method over the
   18d15a28 tree).

Identity (OIDC_ISSUER / WORKFLOW_IDENTITY) NOT changed; CT NOT disabled; test key
#221 NOT used. New workflow blob SHA = `ff788fe16f596a510920f4b49bb3407eed11236d`.

## 3. Independent policy pin — referenced, not embedded

`POLICY_WORKFLOW_SHA` is the out-of-band repo secret (independent of OWNER_GATE).
The workflow references it as `${{ secrets.POLICY_WORKFLOW_SHA }}` and passes it
as `--pinned-workflow` (preflight) and `--workflow-sha` (verify/apply). It is
NEVER embedded as an env literal. The offline verifier asserts both facts (§4).

## 4. Offline verification — agreed set passes, substitution rejected

Scripts (this evidence dir):

- `verify_workflow_pins_offline.py` — asserts every pin of the agreed set.
- `verify_workflow_pins_negative.py` — mutates ONE pin at a time and requires
  rejection (9 substitution cases).

Actual result:

    $ python3 evidence/P8/20261130T020752Z-p8c-238-release-preflight/verify_workflow_pins_offline.py
    WORKFLOW PINS: CONSISTENT (agreed set)        # exit 0

    $ python3 evidence/P8/20261130T020752Z-p8c-238-release-preflight/verify_workflow_pins_negative.py
    baseline: CONSISTENT (0 failures)
    rejected (as required): checkout action SHA -> wrong commit
    rejected (as required): source SHA -> report SHA (forbidden)
    rejected (as required): source SHA -> old #231 source
    rejected (as required): source tree sha256 -> wrong
    rejected (as required): tools SHA -> wrong
    rejected (as required): GO_VERSION -> 1.27.3 (revert)
    rejected (as required): GO_SHA256 -> old 65efbc80
    rejected (as required): cosign -> v3.1.2
    rejected (as required): postgres digest -> wrong
    RESULT: all 9 substitutions rejected; baseline clean -> PASS   # exit 0

This proves: the corrected candidate's pin set is internally consistent AND any
single-pin substitution (checkout/source/tools/tree/go/cosign/postgres, including
substituting the report SHA for the source) is rejected offline.
