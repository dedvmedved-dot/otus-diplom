#!/usr/bin/env bash
# release-precondition.sh — the gate #341 puts in front of EVERY cluster change:
# "no change until the registry digest/lock is confirmed".
#
# Fail-closed (GATE=CLOSED, exit 1) unless all of the following agree, each
# verified against a real source (git tree, Forgejo registry bytes, live cluster):
#   1. portal/versions.lock: image.registry + image.digest (a real sha256, not
#      NOT_VERIFIED)
#   2. images.lock: an entry for the SAME image reference with verified: true and
#      the same digest
#   3. Forgejo registry: manifest for <ref>@<digest> exists and its bytes hash to
#      that digest (the owner path segment is preserved, host must match)
#   4. cluster: the Deployment references <ref>@<digest> AND every Ready portal
#      pod's status.containerStatuses[].imageID carries that same ref@digest
#      (spec.image alone proves nothing — the pod may run another image).
#      --allow-unswitched downgrades only step 4 (pre-switch re-check).
# Read-only: HTTP GET + kubectl get. No mutation.
#
# usage: release-precondition.sh [--allow-unswitched]
set -uo pipefail
: "${KUBECONFIG:=/etc/kubernetes/admin.conf}"; export KUBECONFIG
KUBECTL_BIN="${KUBECTL_BIN:-kubectl}"
NS="${NS:-portal}"
REPO_ROOT="${REPO_ROOT:-$(cd "$(dirname "$0")/../.." && pwd)}"
REG_HOST="${FORGEJO_REGISTRY_HOST:-git.aiopslab.online}"
ALLOW_UNSWITCHED=0
[ "${1:-}" = "--allow-unswitched" ] && ALLOW_UNSWITCHED=1
[ "$#" -gt 1 ] && { echo "unknown arguments: $*" >&2; exit 1; }

# Use the shared helpers (single source of truth for ref parsing / registry /
# imageID checks); the gate itself never applies anything.
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

fail() { echo "GATE=CLOSED reason=$*" >&2; exit 1; }
ok()   { echo "  ok: $*"; }

cd "$REPO_ROOT" || fail "repo-root-unreadable"

# ── 1. portal/versions.lock ────────────────────────────────────────────────
VERS="$REPO_ROOT/portal/versions.lock"
[ -f "$VERS" ] || fail "portal/versions.lock-missing"
lock_ref=$(awk '/^image:/{f=1} f&&/^  registry:/{gsub(/[" ]/,"",$2); print $2; exit}' "$VERS")
lock_digest=$(awk '/^image:/{f=1} f&&/^  digest:/{sub(/#.*/,""); gsub(/[" ]/,"",$2); print $2; exit}' "$VERS")
echo "versions.lock: registry=${lock_ref:-<none>} digest=${lock_digest:-<none>}"
[ -n "${lock_ref:-}" ]    || fail "versions.lock-image.registry-missing"
[ -n "${lock_digest:-}" ] || fail "versions.lock-image.digest-missing"
[ "$lock_digest" != "NOT_VERIFIED" ] || fail "versions.lock-image.digest=NOT_VERIFIED (release not consumed)"
case "$lock_digest" in sha256:*) : ;; *) fail "versions.lock-image.digest-not-a-sha256" ;; esac
ok "versions.lock carries a real digest pin"

# ── 2. images.lock ─────────────────────────────────────────────────────────
IL="$REPO_ROOT/images.lock"
[ -f "$IL" ] || fail "images.lock-missing"
entry=$(awk -v want="$lock_ref" '
  function flush(){ if(cur==want && (d!="" || v!="")){ print d "|" v; done=1 } d=""; v="" }
  /^[[:space:]]*-[[:space:]]*component:/ { flush(); if(done) exit; cur=""; next }
  /^[[:space:]]*image:[[:space:]]*/    { t=$0; sub(/^[[:space:]]*image:[[:space:]]*/,"",t); gsub(/[" ]/,"",t); cur=t; next }
  /^[[:space:]]*digest:[[:space:]]*/   { t=$0; sub(/#.*/,"",t); sub(/^[[:space:]]*digest:[[:space:]]*/,"",t); gsub(/[" ]/,"",t); d=t; next }
  /^[[:space:]]*verified:[[:space:]]*/ { t=$0; sub(/^[[:space:]]*verified:[[:space:]]*/,"",t); gsub(/[" ]/,"",t); v=t; next }
  END { if(!done) flush() }' "$IL" | head -1)
lock_il_digest="${entry%%|*}"; lock_il_verified="${entry##*|}"
echo "images.lock: digest=${lock_il_digest:-<none>} verified=${lock_il_verified:-<none>}"
[ -n "${lock_il_digest:-}" ] || fail "images.lock-no-entry-for-${lock_ref}"
[ "$lock_il_digest" = "$lock_digest" ] || fail "images.lock-digest-mismatch (lock=$lock_digest images.lock=$lock_il_digest)"
[ "${lock_il_verified:-}" = "true" ] || fail "images.lock-verified!=true"
ok "images.lock entry matches and is verified:true"

# ── 3. registry manifest bytes ─────────────────────────────────────────────
registry_manifest_probe "$lock_ref" "$lock_digest"
case $? in
  0) ok "registry serves the locked digest and the bytes hash to it" ;;
  2) fail "registry-manifest-not-found (${lock_ref}@${lock_digest} on ${REG_HOST})" ;;
  *) fail "registry-manifest-not-verified (${lock_ref}@${lock_digest})" ;;
esac
split_registry_ref "$lock_ref"
# EXACT expected reference (host + path + digest) — compared by equality below,
# never by substring: `*/aiopslab/otus-diplom-portal@sha256:…` used to match an
# image pulled from any other registry host (#340 review).
expected_ref=$(full_image_ref_from_lock "$lock_ref" "$lock_digest")
echo "expected: ${expected_ref}"

# ── 4. cluster reference ───────────────────────────────────────────────────
dep_image=$(k_field deploy portal '{.spec.template.spec.containers[?(@.name=="portal")].image}')
echo "cluster: deployment-image=${dep_image:-<none>}"
if [ "$ALLOW_UNSWITCHED" = 1 ]; then
  ok "cluster reference not required (--allow-unswitched; pre-switch check only)"
else
  image_ref_eq "${dep_image:-}" "$expected_ref" \
    || fail "deployment-not-on-locked-digest (${dep_image:-<none>} != ${expected_ref})"
  pods_ok=0; pods_bad=0; ready_seen=0
  pods_raw=$(ready_pod_imageids) || fail "cannot enumerate pods by the deployment selector"
  while IFS=$'\t' read -r pod ready cstats; do
    [ -n "${pod:-}" ] || continue
    [ "${ready:-}" = "True" ] || continue
    ready_seen=$((ready_seen + 1))
    # only the portal container counts; the migrator sidecar (if any) is not the release artifact
    iid=$(printf '%s' "$cstats" | tr ' ' '\n' | awk -F= '$1=="portal"{sub(/^portal=/,""); print}' | tail -1)
    echo "cluster: ready-pod $pod imageID=${iid:-<none>}"
    if image_ref_eq "${iid:-}" "$expected_ref"; then pods_ok=$((pods_ok + 1)); else pods_bad=$((pods_bad + 1)); fi
  done <<<"$pods_raw"
  [ "$ready_seen" -ge 1 ] || fail "no-ready-portal-pod (cannot verify imageID)"
  [ "$pods_bad" = 0 ] || fail "ready-pod-runs-other-image (ok=$pods_ok bad=$pods_bad; expected ${expected_ref})"
  ok "deployment and all $pods_ok ready pod(s) reference the locked digest"
fi

echo "GATE=OPEN ref=${lock_ref} digest=${lock_digest}"
exit 0
