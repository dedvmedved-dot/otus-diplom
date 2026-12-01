#!/usr/bin/env bash
# Shared helpers for the P8C DEP-01 / SCL execution package (#341).
# Run on a host that has kubectl + cluster access (node-01 in pak-portal).
#   export KUBECONFIG=/etc/kubernetes/admin.conf
# Read-only helpers here; mutations live in dep01-apply.sh / dep01-rollback.sh.
set -uo pipefail

: "${KUBECONFIG:=/etc/kubernetes/admin.conf}"
export KUBECONFIG
K=(kubectl --request-timeout=25s)
NS="${NS:-portal}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MANIFEST_DIR="${MANIFEST_DIR:-$REPO_ROOT/portal/manifests}"
STATE_DIR="${STATE_DIR:-/var/tmp/p8c-dep01-state}"
JOURNAL="$STATE_DIR/journal.tsv"          # uid journal: label<TAB>kind<TAB>name<TAB>uid<TAB>ts
POLICY_FILE="${POLICY_FILE:-$MANIFEST_DIR/networkpolicy.yaml}"
TUNNEL_POLICY_FILE="${TUNNEL_POLICY_FILE:-$MANIFEST_DIR/networkpolicy-tunnel-ingress.yaml}"

die()  { echo "FAIL: $*" >&2; exit 1; }
note() { echo "-- $*"; }

journal_init() { mkdir -p "$STATE_DIR" || die "cannot create $STATE_DIR"; [ -f "$JOURNAL" ] || : >"$JOURNAL"; }
journal_add()  { printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >>"$JOURNAL"; }

uid_of()   { "${K[@]}" -n "$NS" get "$1" "$2" -o jsonpath='{.metadata.uid}' 2>/dev/null; }
exists()   { "${K[@]}" -n "$NS" get "$1" "$2" >/dev/null 2>&1; }

# extract_doc <file> <kind> <name> — print exactly one YAML document out of a
# multi-document file (name match is line-exact, so p8c-portal-flows never
# matches p8c-portal-dataplane-flows).
extract_doc() {
  local file="$1" kind="$2" want="$3"
  awk -v kind="$kind" -v want="$want" '
    function flush() { if (doc != "" && iskind && found) printf "%s", doc; doc=""; iskind=0; found=0 }
    /^---[[:space:]]*$/ { flush(); next }
    { doc = doc $0 "\n"
      if ($0 ~ /^kind:[[:space:]]*/) {
        k = $0; sub(/^kind:[[:space:]]*/, "", k); sub(/[[:space:]]+$/, "", k)
        if (tolower(k) == tolower(kind)) iskind = 1
      }
      if ($0 ~ /^[[:space:]]*name:[[:space:]]*/) {
        n = $0; sub(/^[[:space:]]*name:[[:space:]]*/, "", n); sub(/[[:space:]]+$/, "", n)
        if (n == want) found = 1
      } }
    END { flush() }' "$file"
}

# cnpg_state — one line summary + non-zero exit when the cluster is not 3/3 healthy
# with two streaming standbys. Read-only (SELECT on pg_stat_replication).
cnpg_state() {
  local inst ready primary stream rc=0
  inst=$("${K[@]}" -n "$NS" get cluster portal-db -o jsonpath='{.status.instances}' 2>/dev/null)
  ready=$("${K[@]}" -n "$NS" get cluster portal-db -o jsonpath='{.status.readyInstances}' 2>/dev/null)
  primary=$("${K[@]}" -n "$NS" get cluster portal-db -o jsonpath='{.status.currentPrimary}' 2>/dev/null)
  echo "cnpg instances=${inst:-?} readyInstances=${ready:-?} primary=${primary:-?}"
  [ "${ready:-0}" = "3" ] || { echo "cnpg: readyInstances != 3"; rc=1; }
  [ -n "${primary:-}" ] || { echo "cnpg: no currentPrimary"; rc=1; }
  if [ -n "${primary:-}" ]; then
    stream=$("${K[@]}" -n "$NS" exec "$primary" -c postgres -- \
      psql -U postgres -d portal -Atc "select count(*) from pg_stat_replication where state='streaming'" 2>/dev/null | tr -d '[:space:]')
    echo "cnpg streamingStandbys=${stream:-?}"
    [ "${stream:-0}" = "2" ] || { echo "cnpg: streaming standbys != 2"; rc=1; }
  fi
  return $rc
}

# portal_probe <label> — mgmt probes through a port-forward (no cluster object created).
# Prints probe codes; non-zero exit if any of /startupz /readyz /livez is not 200.
portal_probe() {
  local label="${1:-portal}" port=$((18100 + RANDOM % 200)) pid up=0 rc=0 code
  "${K[@]}" -n "$NS" port-forward deploy/portal "$port":8081 >/dev/null 2>&1 & pid=$!
  for _ in $(seq 1 40); do
    if curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port/livez"; then up=1; break; fi
    sleep 0.5
  done
  if [ "$up" = 1 ]; then
    for p in startupz readyz livez; do
      code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "http://127.0.0.1:$port/$p")
      echo "$label mgmt /$p=$code"
      [ "$code" = "200" ] || rc=1
    done
  else
    echo "$label mgmt port-forward=FAILED"
    rc=1
  fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
  return $rc
}

# api_probe — Portal API through the Service (80 -> 8080). 401 is the expected
# answer without operator credentials (Basic Auth); 200 only with credentials.
api_probe() {
  local port=$((18300 + RANDOM % 200)) pid up=0
  "${K[@]}" -n "$NS" port-forward svc/portal "$port":80 >/dev/null 2>&1 & pid=$!
  for _ in $(seq 1 40); do
    if curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port/"; then up=1; break; fi
    sleep 0.5
  done
  if [ "$up" = 1 ]; then
    echo "api /api/v1/health=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "http://127.0.0.1:$port/api/v1/health")"
  else
    echo "api port-forward=FAILED"
  fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
}
