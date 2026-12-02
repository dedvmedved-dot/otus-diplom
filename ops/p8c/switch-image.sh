#!/usr/bin/env bash
# switch-image.sh — move the live Portal Deployment from the local import to the
# verified registry digest, then prove recreate + health (#340 step 3, #341).
#
# Ordering (each step fail-closed):
#   1. release-precondition.sh --allow-unswitched — the lock, images.lock and the
#      registry BYTES must already agree; only the "deployment is on it" check is
#      waived, because that is exactly what this script performs.
#   2. the pre-state is saved verbatim to $STATE_DIR/pre-switch-deploy.json, so
#      --revert can restore it without guessing.
#   3. patch: image -> <ref>@<digest> (by container name), imagePullPolicy ->
#      IfNotPresent, nodeSelector removed, imagePullSecrets set when asked.
#   4. rollout status, then the pod is deleted BY UID PRECONDITION and the
#      replacement must come up; its status.containerStatuses[].imageID is then
#      compared with the locked digest — spec.image alone is not evidence.
#   5. health: mgmt probes 200, Service API closed without credentials,
#      authorized 200 through the publication path (credentials from env).
#
# Pull credentials are NOT in this repository. If the registry needs a pull secret,
# pass --pull-secret <name>; the script verifies the Secret exists and fails with
# reason=pull-secret-missing instead of inventing one.
#
# usage: switch-image.sh [--pull-secret <name>] [--no-recreate] [--revert]
#        [--revert] restores the saved pre-state and waits for the rollout.
# env:   KUBECONFIG, FORGEJO_TOKEN, PORTAL_PUBLIC_URL, PORTAL_BASIC_USER/PASS
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

PULL_SECRET=""; RECREATE=1; REVERT=0
while [ $# -gt 0 ]; do
  case "$1" in
    --pull-secret) PULL_SECRET="${2:?}"; shift 2 ;;
    --no-recreate) RECREATE=0; shift ;;
    --revert) REVERT=1; shift ;;
    -h|--help) sed -n '2,28p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

PRE="$STATE_DIR/pre-switch-deploy.json"
mkdir -p "$STATE_DIR" || die "cannot create $STATE_DIR"

if [ "$REVERT" = 1 ]; then
  [ -f "$PRE" ] || die "no pre-state at $PRE — nothing to revert to"
  echo "== revert: restoring the pre-switch Deployment from $PRE"
  k -n "$NS" replace -f "$PRE" || die "replace failed"
  k -n "$NS" rollout status deploy/portal --timeout=180s || die "rollout did not complete"
  mgmt_probe revert || die "portal probes failed after revert"
  echo "== REVERT=COMPLETE"
  exit 0
fi

echo "== switch-image: gate (registry bytes verified, switch not yet done)"
bash "$HERE/release-precondition.sh" --allow-unswitched || die "gate closed — Deployment untouched"

lock_ref=$(awk '/^image:/{f=1} f&&/^  registry:/{gsub(/[" ]/,"",$2); print $2; exit}' "$REPO_ROOT/portal/versions.lock")
lock_digest=$(awk '/^image:/{f=1} f&&/^  digest:/{sub(/#.*/,""); gsub(/[" ]/,"",$2); print $2; exit}' "$REPO_ROOT/portal/versions.lock")
# full reference INCLUDING the registry host — the Deployment and the pod imageID
# are compared to exactly this string (no substring match, #340 review).
target=$(full_image_ref_from_lock "$lock_ref" "$lock_digest")
echo "== target image: ${target}"

if [ -n "$PULL_SECRET" ] && ! k -n "$NS" get secret "$PULL_SECRET" >/dev/null 2>&1; then
  die "pull-secret-missing: Secret/$PULL_SECRET does not exist in ns $NS (owner-supplied credential; not created here)"
fi

cur=$(k_field deploy portal '{.spec.template.spec.containers[?(@.name=="portal")].image}')
echo "   current image: ${cur:-<none>}"

# pre-state (only the first time; a retry keeps the ORIGINAL pre-state)
if [ ! -f "$PRE" ]; then
  k -n "$NS" get deploy portal -o json >"$PRE" || die "cannot save pre-state"
  echo "   pre-state saved: $PRE"
else
  echo "   pre-state already saved (kept): $PRE"
fi

echo "== patch"
k -n "$NS" set image "deploy/portal" "portal=${target}" || die "set image failed"
patch_json='[{"name":"portal","imagePullPolicy":"IfNotPresent"}]'
if [ -n "$PULL_SECRET" ]; then
  k -n "$NS" patch deploy portal --type=strategic \
    -p "{\"spec\":{\"template\":{\"spec\":{\"containers\":${patch_json},\"nodeSelector\":null,\"imagePullSecrets\":[{\"name\":\"${PULL_SECRET}\"}]}}}}" \
    || die "patch failed"
else
  k -n "$NS" patch deploy portal --type=strategic \
    -p "{\"spec\":{\"template\":{\"spec\":{\"containers\":${patch_json},\"nodeSelector\":null}}}}" \
    || die "patch failed"
fi

echo "== rollout"
k -n "$NS" rollout status deploy/portal --timeout=300s || die "rollout did not complete"
k -n "$NS" get pods -l app.kubernetes.io/name=pak-portal -o wide | sed 's/^/   /'

if [ "$RECREATE" = 1 ]; then
  echo "== recreate: delete the pod by uid precondition, require a healthy replacement"
  # An unreadable/empty selector is refused here, before the pod query — the old
  # inline `-l "$(deploy_selector)"` swallowed the failure (#341 review 3).
  sel=$(deploy_selector) || die "cannot read the Deployment selector — no pod is touched"
  [ -n "${sel:-}" ] || die "the Deployment selector is empty — no pod is touched"
  pod=$(k -n "$NS" get pods -l "$sel" \
        -o jsonpath='{.items[?(@.status.phase=="Running")].metadata.name}') \
        || die "cannot list pods by selector '$sel' — no pod is touched"
  pod=$(printf '%s\n' "$pod" | awk '{print $1}')
  [ -n "${pod:-}" ] || die "no running portal pod for selector '$sel'"
  pod_uid=$(k_uid pod "$pod")
  k_delete_uid pod "$pod" "$pod_uid" || die "pod delete by uid precondition failed"
  k -n "$NS" rollout status deploy/portal --timeout=300s || die "replacement pod did not become ready"
fi

echo "== evidence: imageID of every ready pod"
bad=0
pods_raw=$(ready_pod_imageids) || die "cannot enumerate pods by the deployment selector"
while IFS=$'\t' read -r p ready cstats; do
  [ "${ready:-}" = True ] || continue
  iid=$(printf '%s' "$cstats" | tr ' ' '\n' | awk -F= '$1=="portal"{sub(/^portal=/,""); print}' | tail -1)
  echo "   $p imageID=${iid:-<none>}"
  if image_ref_eq "${iid:-}" "$target"; then :; else bad=$((bad + 1)); fi
done <<<"$pods_raw"
[ "$bad" = 0 ] || die "ready pod(s) run an imageID different from ${target}"

echo "== health"
mgmt_probe switch || die "mgmt probes failed"
api_unauth_is_closed || die "unauthenticated API is not closed"
pub_authorized_ok || die "authorized 200 through the publication path failed"
echo "== SWITCH=COMPLETE image=${target}"
echo "== revert: bash $HERE/switch-image.sh --revert"
exit 0