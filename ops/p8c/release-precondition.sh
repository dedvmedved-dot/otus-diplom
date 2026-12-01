#!/usr/bin/env bash
# release-precondition.sh — the gate #341 puts in front of EVERY cluster change:
# "no change until the registry digest/lock is confirmed".
#
# Fail-closed: exits non-zero unless all of the following agree, verified against
# real sources (git tree, Forgejo registry manifest bytes, live cluster objects):
#   1. portal/versions.lock: image.registry, image.digest (not NOT_VERIFIED)
#   2. images.lock: an entry for the same image path with verified: true and the
#      same digest
#   3. Forgejo registry: the manifest for registry@digest exists and its bytes hash
#      to that digest (Docker-Content-Digest / computed sha256 of the body)
#   4. cluster: the running Portal pod's image reference carries the same digest
#      (unless --allow-unswitched is given, used only for a pre-switch re-check)
# Read-only: HTTP GETs + kubectl get. No mutation.
#
# usage: release-precondition.sh [--allow-unswitched]
# env:   KUBECONFIG (default /etc/kubernetes/admin.conf)
#        FORGEJO_TOKEN (registry/API credential; never printed)
#        FORGEJO_REGISTRY_HOST (default git.aiopslab.online)
set -uo pipefail
: "${KUBECONFIG:=/etc/kubernetes/admin.conf}"; export KUBECONFIG
K=(kubectl --request-timeout=25s)
NS="${NS:-portal}"
REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
REG_HOST="${FORGEJO_REGISTRY_HOST:-git.aiopslab.online}"
ALLOW_UNSWITCHED=0
[ "${1:-}" = "--allow-unswitched" ] && ALLOW_UNSWITCHED=1

fail() { echo "GATE=CLOSED reason=$*" >&2; exit 1; }
ok()   { echo "  ok: $*"; }

cd "$REPO_ROOT" || fail "repo-root-unreadable"

# ---------- 1. portal/versions.lock ----------
VERS="$REPO_ROOT/portal/versions.lock"
[ -f "$VERS" ] || fail "portal/versions.lock-missing"
lock_registry=$(awk '/^image:/{f=1} f&&/^  registry:/{gsub(/[" ]/,"",$2); print $2; exit}' "$VERS")
lock_digest=$(awk   '/^image:/{f=1} f&&/^  digest:/{sub(/#.*/,""); gsub(/[" ]/,"",$2); print $2; exit}' "$VERS")
echo "versions.lock: registry=${lock_registry:-<none>} digest=${lock_digest:-<none>}"
[ -n "${lock_registry:-}" ] || fail "versions.lock-image.registry-missing"
[ -n "${lock_digest:-}" ]   || fail "versions.lock-image.digest-missing"
[ "$lock_digest" != "NOT_VERIFIED" ] || fail "versions.lock-image.digest=NOT_VERIFIED (release not consumed)"
case "$lock_digest" in sha256:*) : ;; *) fail "versions.lock-image.digest-not-a-sha256" ;; esac
ok "versions.lock carries a real digest pin"

# ---------- 2. images.lock ----------
IL="$REPO_ROOT/images.lock"
[ -f "$IL" ] || fail "images.lock-missing"
entry=$(awk -v want="$lock_registry" '
  /^[-[:space:]]*image:/ { gsub(/[" ]/,"",$2); cur=$2; next }
  cur==want {
    if ($1 ~ /^digest:/)      { sub(/#.*/,""); d=$2; gsub(/[" ]/,"",d) }
    if ($1 ~ /^verified:/)    { v=$2; gsub(/[" ]/,"",v) }
    if ($1 ~ /^source_registry:/ || $0 ~ /^[^[:space:]-]/) { if (d!=""||v!="") {print d"|"v; exit} }
  }
  END { if (d!=""||v!="") print d"|"v }' "$IL" | head -1)
lock_il_digest="${entry%%|*}"; lock_il_verified="${entry##*|}"
echo "images.lock: digest=${lock_il_digest:-<none>} verified=${lock_il_verified:-<none>}"
[ "${lock_il_digest:-}" = "$lock_digest" ] || fail "images.lock-digest-mismatch (lock=${lock_digest} images.lock=${lock_il_digest:-<none>})"
[ "${lock_il_verified:-}" = "true" ] || fail "images.lock-verified!=true"
ok "images.lock entry matches and is verified:true"

# ---------- 3. registry manifest bytes ----------
: "${FORGEJO_TOKEN:?FORGEJO_TOKEN required for the registry manifest check}"
path="${lock_registry#*/}"; path="${path#*/}"          # strip <host>/<owner>
url="https://${REG_HOST}/v2/${path}/manifests/${lock_digest}"
hdr=$(mktemp); body=$(mktemp)
code=$(curl -sS -o "$body" -D "$hdr" -w '%{http_code}' --max-time 30 \
        -u "oauth2:${FORGEJO_TOKEN}" \
        -H 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
        "$url")
[ "$code" = "200" ] || { rm -f "$hdr" "$body"; fail "registry-manifest-http-${code} (${REG_HOST}/${path})"; }
computed="sha256:$(sha256sum "$body" | awk '{print $1}')"
reported=$(awk 'BEGIN{IGNORECASE=1} /^docker-content-digest:/{gsub(/\r/,""); print $2}' "$hdr" | tail -1)
rm -f "$hdr" "$body"
echo "registry: computed=$computed reported=${reported:-<none>}"
[ "$computed" = "$lock_digest" ] || fail "registry-manifest-bytes-do-not-hash-to-locked-digest (computed=${computed})"
[ -z "${reported:-}" ] || [ "$reported" = "$lock_digest" ] || fail "registry-Docker-Content-Digest-mismatch (${reported})"
ok "registry serves the locked digest and the bytes hash to it"

# ---------- 4. cluster reference ----------
ref=$("${K[@]}" -n "$NS" get deploy portal -o jsonpath='{.spec.template.spec.containers[?(@.name=="portal")].image}' 2>/dev/null)
podref=$("${K[@]}" -n "$NS" get pods -l app.kubernetes.io/name=pak-portal -o jsonpath='{.items[0].spec.containers[?(@.name=="portal")].image}' 2>/dev/null)
echo "cluster: deployment-image=${ref:-<none>} pod-image=${podref:-<none>}"
if [ "$ALLOW_UNSWITCHED" = "1" ]; then
  ok "cluster reference not required (--allow-unswitched)"
else
  case "${ref:-}" in *"@$lock_digest"*) : ;; *) fail "deployment-not-on-locked-digest (${ref:-<none>})" ;; esac
  case "${podref:-}" in *"@$lock_digest"*) : ;; *) fail "running-pod-not-on-locked-digest (${podref:-<none>})" ;; esac
  ok "deployment and running pod reference the locked digest"
fi

echo "GATE=OPEN registry=${lock_registry} digest=${lock_digest}"
