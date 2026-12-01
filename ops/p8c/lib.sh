#!/usr/bin/env bash
# Shared helpers for the P8C DEP-01 / SCL execution package (#341).
#
# Every cluster / registry interaction goes through the functions below, so that
# ops/p8c/tests/run-tests.sh can replace them with mocks (P8C_TEST_LIB) and drive
# the real control flow — journal, EXIT-trap unwind, rc logic — offline.
#
# Read-only helpers live here; mutations live in dep01-apply.sh / dep01-rollback.sh.
#
# env: KUBECONFIG (default /etc/kubernetes/admin.conf), NS, KUBECTL_BIN,
#      FORGEJO_TOKEN, FORGEJO_REGISTRY_HOST, STATE_DIR, JOURNAL, P8C_TEST_LIB
set -uo pipefail

: "${KUBECONFIG:=/etc/kubernetes/admin.conf}"
export KUBECONFIG
KUBECTL_BIN="${KUBECTL_BIN:-kubectl}"
NS="${NS:-portal}"
REPO_ROOT="${REPO_ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
MANIFEST_DIR="${MANIFEST_DIR:-$REPO_ROOT/portal/manifests}"
STATE_DIR="${STATE_DIR:-/var/tmp/p8c-dep01-state}"
JOURNAL="${JOURNAL:-$STATE_DIR/journal.tsv}"
POLICY_FILE="${POLICY_FILE:-$MANIFEST_DIR/networkpolicy.yaml}"
TUNNEL_POLICY_FILE="${TUNNEL_POLICY_FILE:-$MANIFEST_DIR/networkpolicy-tunnel-ingress.yaml}"
HPA_FILE="${HPA_FILE:-$MANIFEST_DIR/hpa.yaml}"
PDB_FILE="${PDB_FILE:-$MANIFEST_DIR/pdb.yaml}"
MIGRATOR_JOB_FILE="${MIGRATOR_JOB_FILE:-$REPO_ROOT/ops/p8c/migrator-probe.yaml}"
REG_HOST="${FORGEJO_REGISTRY_HOST:-git.aiopslab.online}"

die()  { echo "FAIL: $*" >&2; exit 1; }
note() { echo "-- $*"; }

# ─────────────────────────── cluster access layer ───────────────────────────
k()          { "${KUBECTL_BIN}" --request-timeout=25s "$@"; }
k_exists()   { k -n "$NS" get "$1" "$2" >/dev/null 2>&1; }
k_uid()      { k -n "$NS" get "$1" "$2" -o jsonpath='{.metadata.uid}' 2>/dev/null; }
k_field()    { k -n "$NS" get "$1" "$2" -o jsonpath="$3" 2>/dev/null; }
# uid is taken from the CREATE RESPONSE of the same request that created the
# object — a second GET would race with a replace and journal a foreign uid.
k_create()   { k create -f - -o jsonpath='{.metadata.uid}'; }

# api_path <kind> <name> — server path used for the raw, preconditioned DELETE.
api_path() {
  local kind="$1" name="$2" group res
  case "$kind" in
    networkpolicy|networkpolicies)         group="apis/networking.k8s.io/v1"; res="networkpolicies" ;;
    poddisruptionbudget|poddisruptionbudgets|pdb) group="apis/policy/v1";     res="poddisruptionbudgets" ;;
    horizontalpodautoscaler|horizontalpodautoscalers|hpa) group="apis/autoscaling/v2"; res="horizontalpodautoscalers" ;;
    job|jobs)                              group="apis/batch/v1";              res="jobs" ;;
    deployment|deployments)                group="apis/apps/v1";               res="deployments" ;;
    pod|pods)                              group="api/v1";                    res="pods" ;;
    service|services|svc)                  group="api/v1";                    res="services" ;;
    configmap|configmaps|cm)               group="api/v1";                    res="configmaps" ;;
    *) echo "unsupported kind: $kind" >&2; return 1 ;;
  esac
  printf '/%s/namespaces/%s/%s/%s' "$group" "$NS" "$res" "$name"
}

# k_delete_uid <kind> <name> <uid>
# Deletes ONLY the exact object instance recorded in the journal: the uid is sent
# as DeleteOptions.preconditions.uid, so the check and the delete are ONE atomic
# API call. A replaced object (different uid) can never be deleted by this path.
# rc: 0 deleted · 3 skipped (already gone / uid mismatch) · 1 error
k_delete_uid() {
  local kind="$1" name="$2" uid="$3" path body out rc
  [ -n "${uid:-}" ] || { echo "SKIP(no-uid) $kind/$name"; return 3; }
  path=$(api_path "$kind" "$name") || return 1
  body=$(printf '{"apiVersion":"v1","kind":"DeleteOptions","propagationPolicy":"Background","preconditions":{"uid":"%s"}}' "$uid")
  out=$(printf '%s' "$body" | k delete --raw "$path" -f - 2>&1); rc=$?
  [ "$rc" = 0 ] && return 0
  case "$out" in
    *Conflict*|*NotFound*|*not\ found*)
      echo "SKIP(uid-mismatch-or-gone) $kind/$name uid=$uid"; return 3 ;;
    *) echo "ERROR $kind/$name: $out"; return 1 ;;
  esac
}

# ──────────────────────────────── journal ───────────────────────────────────
# journal row: label <TAB> kind <TAB> name <TAB> uid <TAB> ts — creation order.
journal_init() { mkdir -p "$STATE_DIR" || die "cannot create $STATE_DIR"; [ -f "$JOURNAL" ] || : >"$JOURNAL"; }
journal_add()  { printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >>"$JOURNAL"; }
journal_rows() { [ -s "$JOURNAL" ] && awk -F'\t' 'NF>=4' "$JOURNAL" | wc -l || echo 0; }
journal_last_ts() { [ -s "$JOURNAL" ] && awk -F'\t' -v l="$1" '$1==l{ts=$5} END{if(ts!="")print ts}' "$JOURNAL" || true; }
journal_drop() { # journal_drop <label> <kind> <name> — forget an object removed on purpose
  [ -s "$JOURNAL" ] || return 0
  awk -F'\t' -v OFS='\t' -v l="$1" -v k="$2" -v n="$3" \
    '!($1==l && $2==k && $3==n)' "$JOURNAL" >"$JOURNAL.new" && mv "$JOURNAL.new" "$JOURNAL"
}

# ──────────────────────────── manifest parsing ──────────────────────────────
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

# dns_egress_assert <file> <doc-name> — structural assertion that the policy
# selects kube-dns and opens BOTH UDP and TCP 53 (the only DNS shape that works
# with the Go resolver under default-deny).
dns_egress_assert() {
  local file="$1" name="$2" doc udp tcp
  doc=$(extract_doc "$file" networkpolicy "$name")
  [ -n "$doc" ] || { echo "dns_assert: policy $name missing"; return 1; }
  udp=$(printf '%s\n' "$doc" | grep -c 'protocol: UDP' || true)
  tcp=$(printf '%s\n' "$doc" | grep -c 'protocol: TCP' || true)
  printf '%s\n' "$doc" | grep -q 'k8s-app: kube-dns' || { echo "dns_assert: no kube-dns selector"; return 1; }
  printf '%s\n' "$doc" | grep -q 'port: 53'          || { echo "dns_assert: no port 53"; return 1; }
  [ "$udp" -ge 1 ] && [ "$tcp" -ge 1 ] || { echo "dns_assert: 53 not open on both UDP and TCP"; return 1; }
  echo "dns_assert: $name selects kube-dns:53 UDP+TCP"
}

# ─────────────────────────────── probes ─────────────────────────────────────
# mgmt_probe — /startupz /readyz /livez on 8081 through a port-forward (creates
# no cluster object). rc 1 unless all three are 200.
mgmt_probe() {
  local label="${1:-portal}" port=$((18100 + RANDOM % 200)) pid up=0 rc=0 code
  k -n "$NS" port-forward deploy/portal "$port":8081 >/dev/null 2>&1 & pid=$!
  for _ in $(seq 1 40); do
    curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port/livez" && { up=1; break; }
    sleep 0.5
  done
  if [ "$up" = 1 ]; then
    for p in startupz readyz livez; do
      code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "http://127.0.0.1:$port/$p")
      echo "$label mgmt /$p=$code"
      [ "$code" = 200 ] || rc=1
    done
  else
    echo "$label mgmt port-forward=FAILED"; rc=1
  fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
  return $rc
}

# api_code <port-forward target> <path> [cred] — HTTP code, no credential in argv
# (curl reads the "-u" pair from a config file on stdin).
api_code() {
  local target="$1" path="$2" cred="${3:-}" port=$((18300 + RANDOM % 200)) pid up=0 code
  k -n "$NS" port-forward "$target" "$port":80 >/dev/null 2>&1 & pid=$!
  for _ in $(seq 1 40); do
    curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port/" && { up=1; break; }
    sleep 0.5
  done
  if [ "$up" = 1 ]; then
    if [ -n "$cred" ]; then
      code=$(printf 'user = "%s"\n' "$cred" | curl -s -o /dev/null -w '%{http_code}' --max-time 10 -K - "http://127.0.0.1:$port$path")
    else
      code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$port$path")
    fi
  else
    code="port-forward-failed"
  fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
  echo "$code"
}

# api_unauth_is_closed — through the Service (ClusterIP), an unauthenticated API
# call must not be served: 401 (or 403). rc 1 otherwise.
api_unauth_is_closed() {
  local code; code=$(api_code svc/portal /api/v1/health)
  echo "api unauth /api/v1/health=$code"
  [ "$code" = 401 ] || [ "$code" = 403 ]
}

# pub_authorized_ok — the acceptance criterion that cannot be faked by pod-local
# probes: HTTP 200 on /api/v1/health through the REAL publication path (Edge
# nginx -> ssh tunnel -> ClusterIP), WITH credentials.
# Endpoint: PORTAL_PUBLIC_URL (default https://chaos.jms-learnops.ru)
# Credentials (never printed, never written to evidence):
#   PORTAL_BASIC_USER + PORTAL_BASIC_PASS, or PORTAL_BASIC_AUTH_FILE ("user:pass").
# Absent credentials => fail-closed (the criterion cannot be waived silently).
portal_credentials() {
  if [ -n "${PORTAL_BASIC_AUTH_FILE:-}" ] && [ -r "${PORTAL_BASIC_AUTH_FILE}" ]; then
    head -1 "${PORTAL_BASIC_AUTH_FILE}"
  elif [ -n "${PORTAL_BASIC_USER:-}" ] && [ -n "${PORTAL_BASIC_PASS:-}" ]; then
    printf '%s:%s' "$PORTAL_BASIC_USER" "$PORTAL_BASIC_PASS"
  else
    return 1
  fi
}
pub_authorized_ok() {
  local url="${PORTAL_PUBLIC_URL:-https://chaos.jms-learnops.ru}" cred code
  if ! cred=$(portal_credentials); then
    echo "publication: NO CREDENTIALS (PORTAL_BASIC_USER/PORTAL_BASIC_PASS or PORTAL_BASIC_AUTH_FILE) — criterion cannot be evaluated"; return 1
  fi
  code=$(printf 'user = "%s"\n' "$cred" | curl -s -o /dev/null -w '%{http_code}' --max-time 20 -K - "$url/api/v1/health")
  echo "publication authorized GET $url/api/v1/health=$code"
  [ "$code" = 200 ]
}
pub_anon_is_closed() {
  local url="${PORTAL_PUBLIC_URL:-https://chaos.jms-learnops.ru}" code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$url/api/v1/health")
  echo "publication anonymous GET $url/api/v1/health=$code"
  [ "$code" = 401 ] || [ "$code" = 403 ]
}

# ────────────────────────────── DB / CNPG ───────────────────────────────────
cnpg_primary() { k_field cluster portal-db '{.status.currentPrimary}'; }
psql_primary() { local p; p=$(cnpg_primary); [ -n "$p" ] || return 1; k -n "$NS" exec "$p" -c postgres -- psql -U postgres -d portal -Atc "$1" 2>/dev/null; }

# cnpg_state — 3/3 healthy with two streaming standbys (read-only SQL).
cnpg_state() {
  local inst ready primary stream rc=0
  inst=$(k_field cluster portal-db '{.status.instances}')
  ready=$(k_field cluster portal-db '{.status.readyInstances}')
  primary=$(cnpg_primary)
  echo "cnpg instances=${inst:-?} readyInstances=${ready:-?} primary=${primary:-?}"
  [ "${ready:-0}" = 3 ] || { echo "cnpg: readyInstances != 3"; rc=1; }
  [ -n "${primary:-}" ] || { echo "cnpg: no currentPrimary"; rc=1; }
  if [ -n "${primary:-}" ]; then
    stream=$(psql_primary "select count(*) from pg_stat_replication where state='streaming'" | tr -d '[:space:]')
    echo "cnpg streamingStandbys=${stream:-?}"
    [ "${stream:-0}" = 2 ] || { echo "cnpg: streaming standbys != 2"; rc=1; }
  fi
  return $rc
}

# db_connection_proof <since-rfc3339|""> — server-side proof that the portal pod
# really reached PostgreSQL over the network: a live backend whose client_addr is
# one of the portal pod IPs. With <since>, the newest backend_start must be later
# than <since> (i.e. a NEW connection was established under the final policies —
# which also proves DNS, because the app dials by service name).
db_connection_proof() {
  local since="${1:-}" ips ip rows n=0 rc=1 newest=""
  ips=$(k -n "$NS" get pods -l app.kubernetes.io/name=pak-portal -o jsonpath='{range .items[*]}{.status.podIP}{" "}{end}' 2>/dev/null)
  [ -n "${ips:-}" ] || { echo "db_proof: no portal pod IPs"; return 1; }
  rows=$(psql_primary "select client_addr, state, to_char(backend_start,'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') from pg_stat_activity where datname=current_database() and client_addr is not null")
  echo "db_proof: portal pod IPs=$ips"
  while IFS='|' read -r addr state started; do
    [ -n "${addr:-}" ] || continue
    for ip in $ips; do
      [ "$addr" = "$ip" ] || continue
      n=$((n + 1))
      printf 'db_proof: backend client=%s state=%s backend_start=%s\n' "$addr" "$state" "$started"
      if [ -n "$since" ] && [[ "$started" > "$since" ]]; then newest="$started"; fi
    done
  done <<<"$rows"
  echo "db_proof: portal backends=$n${since:+ newest=$newest since=$since}"
  [ "$n" -ge 1 ] || { echo "db_proof: no backend from a portal pod (portal->5432 not proven)"; return 1; }
  if [ -n "$since" ]; then
    [ -n "$newest" ] || { echo "db_proof: no connection established after $since"; return 1; }
  fi
  return 0
}

# migrator_ledger — the schema ledger as written by the migrator (read-only).
migrator_ledger() { psql_primary 'select version, checksum, source_revision from portal.schema_migrations order by version desc limit 1'; }

# ───────────────────────────── registry ─────────────────────────────────────
# split_registry_ref <ref> — sets REG_REF_HOST / REG_REF_PATH. A reference may be
# "host/owner/name" or "owner/name"; the owner segment is never dropped (#341
# review finding 3: the old code stripped it twice and queried the wrong path).
split_registry_ref() {
  local ref="$1" first
  first="${ref%%/*}"
  if [ "$first" = "$ref" ]; then REG_REF_HOST=""; REG_REF_PATH="$ref"; return 0; fi
  case "$first" in
    *.*|*:*|localhost) REG_REF_HOST="$first"; REG_REF_PATH="${ref#*/}" ;;
    *)                 REG_REF_HOST="";      REG_REF_PATH="$ref" ;;
  esac
}

# registry_manifest_probe <ref> <digest> — GET the manifest and verify that the
# served bytes hash to <digest> (and that Docker-Content-Digest agrees).
# rc: 0 verified · 2 not found · 1 other/mismatch. Sets REG_MANIFEST_COMPUTED.
registry_manifest_probe() {
  local ref="$1" digest="$2" hdr body code computed reported
  : "${FORGEJO_TOKEN:?FORGEJO_TOKEN required for the registry manifest check}"
  split_registry_ref "$ref"
  if [ -n "$REG_REF_HOST" ] && [ "$REG_REF_HOST" != "$REG_HOST" ]; then
    echo "registry: host mismatch ref=$REG_REF_HOST expected=$REG_HOST"; return 1
  fi
  hdr=$(mktemp); body=$(mktemp)
  code=$(curl -sS -o "$body" -D "$hdr" -w '%{http_code}' --max-time 30 \
          -u "oauth2:${FORGEJO_TOKEN}" \
          -H 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
          "https://${REG_HOST}/v2/${REG_REF_PATH}/manifests/${digest}")
  if [ "$code" != 200 ]; then
    rm -f "$hdr" "$body"; echo "registry: ${REG_HOST}/v2/${REG_REF_PATH} digest=${digest} http=${code}"
    [ "$code" = 404 ] && return 2
    return 1
  fi
  computed="sha256:$(sha256sum "$body" | awk '{print $1}')"
  reported=$(awk 'BEGIN{IGNORECASE=1} /^docker-content-digest:/{gsub(/\r/,""); print $2}' "$hdr" | tail -1)
  rm -f "$hdr" "$body"
  export REG_MANIFEST_COMPUTED="$computed"
  echo "registry: path=${REG_REF_PATH} computed=${computed} reported=${reported:-<none>}"
  [ "$computed" = "$digest" ] || { echo "registry: bytes do not hash to the locked digest"; return 1; }
  [ -z "${reported:-}" ] || [ "$reported" = "$digest" ] || { echo "registry: Docker-Content-Digest mismatch"; return 1; }
  return 0
}

# ready_pod_imageids — "pod<TAB>imageID" for every Ready pod of the Deployment
# selector, taken from status.containerStatuses (what is actually running), not
# from spec.image (#341 review finding 3).
ready_pod_imageids() {
  local sel
  sel=$(k_field deploy portal '{.spec.selector.matchLabels}' | tr -d '\n')
  [ -n "${sel:-}" ] || { echo "imageid: cannot read deployment selector"; return 1; }
  k -n "$NS" get pods -l "app.kubernetes.io/name=pak-portal" -o \
    jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.status.conditions[?(@.type=="Ready")].status}{"\t"}{range .status.containerStatuses[*]}{.name}{"="}{.imageID}{" "}{end}{"\n"}{end}'
}

# ───────────────────────────── test seam ────────────────────────────────────
# Offline harness hook: sourcing this file last lets tests override every
# k_*/registry/probe function above without touching the production code path.
if [ -n "${P8C_TEST_LIB:-}" ]; then
  # shellcheck source=/dev/null
  . "$P8C_TEST_LIB"
fi
