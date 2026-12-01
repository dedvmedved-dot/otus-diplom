#!/bin/bash
# P8C #320 — pinned repository facts (read-only git). No network writes.
set -u
R=/root/otus-diplom
cd "$R" || exit 1
echo "# P8C #320 — pinned repository facts"
echo "# repo: $FORGEJO_HOST/$FORGEJO_REPO   utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo
echo "## Reference commits"
for spec in "main:origin/main" "order-319:e13c3f0ccc1548ef29a8d5bad8f3e6a4533867c3" "pr308-head:0fd09a2c54cbf83f75dcf12dc950c98fa1e39ca3" "main-base-308:03a2af14027019803374bc4ed885af0fac8f29ee" "pr232-head:286381058803c4a64a935ab90bb027682089b702" "pr243-head:45fbe2f3e155e1d46c29656396d2714bb7709a7b" "pr249-head:d846a1f311762f908e5faf66c52b139ecc45a204" "pr255-head:55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b" "values-baseline-commit:2dcc9dd"; do
  label=${spec%%:*}; rev=${spec#*:}
  printf '%-22s %s  %s\n' "$label" "$(git rev-parse "$rev" 2>/dev/null || echo MISSING)" "$(git log -1 --format='%ci %s' "$rev" 2>/dev/null | cut -c1-80)"
done
echo
echo "## Portal MVP image digest (expectation source)"
echo "-- file: evidence/P8/20261129T235745Z-task-p8c-r1-portal-mvp/15-image-digests.json @ pr232-head"
git show 286381058803c4a64a935ab90bb027682089b702:evidence/P8/20261129T235745Z-task-p8c-r1-portal-mvp/15-image-digests.json 2>/dev/null | head -30
echo "-- blob sha1: $(git rev-parse 2863810588:evidence/P8/20261129T235745Z-task-p8c-r1-portal-mvp/15-image-digests.json 2>/dev/null)"
echo "-- result.md digest line:"
git show 2863810588:evidence/P8/20261129T235745Z-task-p8c-r1-portal-mvp/result.md 2>/dev/null | grep -E 'OCI manifest digest|binary sha256|source_sha'
echo
echo "## Portal manifests placeholders (pr232-head)"
git show 2863810588:portal/versions.lock 2>/dev/null | grep -E '^image:|  digest:|  registry:'
git show 2863810588:portal/manifests/deployment.yaml 2>/dev/null | grep -nE 'image:'
echo
echo "## OIDC identity/issuer: active tree (main) vs accepted contract (pr243-head)"
echo "-- main .forgejo/workflows/p8c-portal-forgejo-release.yml:"
git show origin/main:.forgejo/workflows/p8c-portal-forgejo-release.yml | grep -E 'OIDC_ISSUER:|WORKFLOW_IDENTITY:|OIDC_AUDIENCE:|PINNED_SOURCE_SHA:|PINNED_TOOLS_SHA:'
echo "-- pr243-head (accepted #242/#245 contract):"
git show 45fbe2f3e155e1d46c29656396d2714bb7709a7b:.forgejo/workflows/p8c-portal-forgejo-release.yml | grep -E 'OIDC_ISSUER:|WORKFLOW_IDENTITY:|OIDC_AUDIENCE:|PINNED_SOURCE_SHA:|PINNED_TOOLS_SHA:'
echo
echo "## forgejo-subject provider: build provenance chain"
echo "-- patch blob sha256 (build recipe demands 5d9a5cc4...):"
git show 55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b:portal/tools/forgejo-subject-fulcio/forgejo-subject-fulcio.patch | sha256sum
echo "-- Containerfile provenance lines:"
git show 55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b:portal/tools/forgejo-subject-fulcio/Containerfile | grep -E 'staged-diff sha256|Build context MUST be|e742ea2c'
echo
echo "## Approved sigstore spec files (baseline for the prepared diff)"
for f in manifests/sigstore/values.yaml manifests/sigstore/fulcio-config.yaml manifests/sigstore/trusted-root.json.example manifests/sigstore/signing-config.json.example manifests/sigstore/https/profile.py; do
  printf '%-48s blob=%s  lines=%s\n' "$f" "$(git rev-parse origin/architect/225-final-review:$f 2>/dev/null)" "$(git show origin/architect/225-final-review:$f 2>/dev/null | wc -l)"
done
echo
echo "## Does main carry any sigstore manifest or CT setting?"
git ls-tree -r --name-only origin/main | grep -cE '^manifests/sigstore/' | sed 's/^/files under manifests\/sigstore on main: /'
git grep -c -iE 'ct-log-url|ctlog' origin/main -- . 2>/dev/null | head -5 || echo "no ctlog/ct-log-url mentions on main"
echo
echo "## #271 (embedded SCT, offline-only) evidence reference"
git log --all --oneline --grep='270-embedded\|264-sct' | head -5
git show b029c35e8e:evidence/P8/20261130T144219Z-p8c-264-sct-signature-verify/result.md 2>/dev/null | head -5
