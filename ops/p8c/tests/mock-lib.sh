#!/usr/bin/env bash
# mock-lib.sh — offline stand-in for every cluster/registry touchpoint of the
# #341 package. Sourced by lib.sh when P8C_TEST_LIB is set, so the tested code
# path (journal, EXIT-trap unwind, rc logic, argument handling) is the REAL one;
# only the transport is replaced.
#
# State files under $MOCK_DIR:
#   objects.tsv   kind <TAB> name <TAB> uid      (the fake live cluster)
#   calls.log     every mutating call, one per line  (used to prove "no DELETE sent")
# Behaviour knobs (env):
#   MOCK_FAIL_CREATE   "kind/name" — that create fails, nothing is persisted
#   MOCK_REGISTRY      ok | 404 | mismatch
#   MOCK_DEP_IMAGE     `.spec…image` of deploy/portal
#   MOCK_PULL_POLICY   imagePullPolicy
#   MOCK_NODESELECTOR  nodeSelector ("" = none)
#   MOCK_POD_IMAGEID   imageID reported for the ready portal pod
#   MOCK_POD_IMAGEID2  imageID of a SECOND ready pod ("" = single pod)
#   MOCK_SELECTOR      Deployment selector returned by deploy_selector
#   MOCK_SELECTOR_FAIL 1 = deploy_selector fails (unreadable)
#   MOCK_NETPOL_READ_FAIL 1 = reading a live NetworkPolicy fails
#   MOCK_NETPOL_YAML_<NAME>  live YAML for that policy (default: valid UDP+TCP)
#   MOCK_PDB_ALL / MOCK_HPA_ALL / MOCK_LIST_FAIL  cluster-wide LIST results
#   MOCK_JOURNAL_UNWRITABLE 1 = journal_add fails (append to /dev/full)
#   MOCK_MGMT_RC       0/1 for mgmt_probe
#   MOCK_API_CODE      code for the unauthenticated Service probe
#   MOCK_PUB_AUTH      code for the authorized publication probe
#   MOCK_PUB_ANON      code for the anonymous publication probe
#   MOCK_CNPG_RC       0/1 for cnpg_state
#   MOCK_DB_ROWS       pg_stat_activity rows ("addr state ts" per line)
#   MOCK_LEDGER        "version|checksum|revision"
#   MOCK_JOB_SUCCEEDED succeeded count of portal-migrate-0001
set -uo pipefail

mock_log() { printf '%s\n' "$*" >>"$MOCK_DIR/calls.log"; }
mock_objects() { [ -f "$MOCK_DIR/objects.tsv" ] || : >"$MOCK_DIR/objects.tsv"; }

# ── transport ──────────────────────────────────────────────────────────────
k() {
  mock_log "k $*"
  local kind name
  # `create … --dry-run=server -o name` (dry-run path of create_obj)
  if [ "${1:-}" = "create" ]; then
    name=$(awk '/^[[:space:]]*name:[[:space:]]*/{sub(/^[[:space:]]*name:[[:space:]]*/,""); print; exit}')
    echo "networkpolicy/${name:-mock}"; return 0
  fi
  case "$*" in
    *"get netpol -A"*"no-headers"*)
      if [ "${MOCK_LIST_FAIL:-}" = 1 ]; then echo "Error from server (Forbidden): networkpolicies is forbidden"; return 1; fi
      echo "${MOCK_NETPOL_ALL:-}" ;;
    *"get pdb -A"*"no-headers"*)
      if [ "${MOCK_LIST_FAIL:-}" = 1 ]; then echo "Error from server (Forbidden): poddisruptionbudgets is forbidden"; return 1; fi
      echo "${MOCK_PDB_ALL:-}" ;;
    *"get hpa -A"*"no-headers"*)
      if [ "${MOCK_LIST_FAIL:-}" = 1 ]; then echo "Error from server (Forbidden): horizontalpodautoscalers is forbidden"; return 1; fi
      echo "${MOCK_HPA_ALL:-}" ;;
    *"get pods -l "*"status.phase"*) echo "${MOCK_RUNNING_POD:-portal-abc123}" ;;
    *"get pods -l "*"podIP"*) echo "${MOCK_POD_IPS:-10.244.190.41}" ;;
    *"get pods -l "*"containerStatuses"*)
      printf '%s\t%s\tportal=%s \n' "${MOCK_POD_NAME:-portal-abc123}" "${MOCK_POD_READY:-True}" "${MOCK_POD_IMAGEID:-}"
      [ -n "${MOCK_POD_IMAGEID2:-}" ] && printf 'portal-def456\tTrue\tportal=%s \n' "$MOCK_POD_IMAGEID2"
      return 0 ;;
    *"get networkpolicy "*"-o yaml"*)
      local all="$*" pname
      pname="${all#*get networkpolicy }"; pname="${pname%% *}"
      if [ "${MOCK_NETPOL_READ_FAIL:-}" = 1 ]; then echo "Error from server (Forbidden): networkpolicies \"$pname\" is forbidden"; return 1; fi
      mock_netpol_yaml "$pname" ;;
    *"get job portal-migrate-0001"*) echo "${MOCK_JOB_SUCCEEDED:-1}" ;;
    *"logs"*)                       echo "${MOCK_JOB_LOG:-2026/12/01 00:00:00 migration version 1 applied (checksum 53e37c762d9e)}" ;;
    *"wait --for"*|*"rollout status"*) return 0 ;;
    *"get pdb -o wide"*)            echo "${MOCK_PDB_WIDE:-}" ;;
    *"get deploy,rs,pod"*)          echo "" ;;
    *)                              return 0 ;;
  esac
}

k_exists() {
  mock_objects
  awk -F'\t' -v k="$1" -v n="$2" '$1==k && $2==n{f=1} END{exit !f}' "$MOCK_DIR/objects.tsv"
}
k_uid() {
  mock_objects
  awk -F'\t' -v k="$1" -v n="$2" '$1==k && $2==n{print $3}' "$MOCK_DIR/objects.tsv" | head -1
}
k_field() {
  case "$3" in
    *imagePullPolicy*) echo "${MOCK_PULL_POLICY:-IfNotPresent}" ;;
    *nodeSelector*)    echo "${MOCK_NODESELECTOR:-}" ;;
    *containers*image*) echo "${MOCK_DEP_IMAGE:-}" ;;
    *selector.matchLabels*) echo "${MOCK_SELECTOR:-app.kubernetes.io/name=pak-portal}" ;;
    *currentPrimary*)  echo "portal-db-2" ;;
    *)                 echo "" ;;
  esac
}
k_create() {
  local doc name kind="networkpolicy" seq
  doc=$(cat)
  name=$(printf '%s\n' "$doc" | awk '/^[[:space:]]*name:[[:space:]]*/{sub(/^[[:space:]]*name:[[:space:]]*/,""); print; exit}')
  printf '%s\n' "$doc" | grep -qi '^kind: job' && kind="job"
  printf '%s\n' "$doc" | grep -qi '^kind: horizontalpodautoscaler' && kind="hpa"
  printf '%s\n' "$doc" | grep -qi '^kind: poddisruptionbudget' && kind="pdb"
  mock_objects
  mock_log "create $kind/$name"
  if [ "${MOCK_FAIL_CREATE:-}" = "$kind/$name" ]; then
    echo "Error from server: create failed (injected) for $kind/$name" >&2
    return 1
  fi
  seq=$(wc -l <"$MOCK_DIR/objects.tsv")
  printf '%s\t%s\tuid-%s-%s\n' "$kind" "$name" "$name" "$seq" >>"$MOCK_DIR/objects.tsv"
  printf 'uid-%s-%s' "$name" "$seq"
}

# Deployment selector, as the real deploy_selector would return it.
deploy_selector() {
  [ "${MOCK_SELECTOR_FAIL:-}" = 1 ] && return 1
  echo "${MOCK_SELECTOR:-app.kubernetes.io/name=pak-portal}"
}

# Live NetworkPolicy document; per-name override MOCK_NETPOL_YAML_<UPPER_NAME>.
mock_netpol_yaml() {
  local name="$1" var
  var="MOCK_NETPOL_YAML_$(printf '%s' "$name" | tr 'a-z-' 'A-Z_')"
  if [ -n "${!var:-}" ]; then printf '%s\n' "${!var}"; return 0; fi
  cat <<'YAML'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
spec:
  egress:
  - to:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: kube-system
      podSelector:
        matchLabels:
          k8s-app: kube-dns
    ports:
    - port: 53
      protocol: UDP
    - port: 53
      protocol: TCP
YAML
}

# Journal write seam: MOCK_JOURNAL_UNWRITABLE=1 makes the append fail, which is
# what a full disk / read-only state dir looks like to dep01-apply.sh.
journal_add() {
  if [ "${MOCK_JOURNAL_UNWRITABLE:-}" = 1 ]; then return 1; fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >>"$JOURNAL"
}

k_delete_uid() {
  local kind="$1" name="$2" uid="$3" cur
  mock_objects
  mock_log "delete_uid $kind/$name uid=$uid"
  cur=$(k_uid "$kind" "$name")
  if [ -z "${cur:-}" ]; then echo "SKIP(uid-mismatch-or-gone) $kind/$name uid=$uid"; return 3; fi
  if [ "${cur}" != "${uid}" ]; then echo "SKIP(uid-mismatch-or-gone) $kind/$name uid=$uid"; return 3; fi
  awk -F'\t' -v k="$kind" -v n="$name" '!($1==k && $2==n)' "$MOCK_DIR/objects.tsv" >"$MOCK_DIR/objects.new"
  mv "$MOCK_DIR/objects.new" "$MOCK_DIR/objects.tsv"
  return 0
}

registry_manifest_probe() {
  split_registry_ref "$1"
  export REG_MANIFEST_COMPUTED="$2"
  echo "registry: path=${REG_REF_PATH} digest=$2 mock=${MOCK_REGISTRY:-ok}"
  case "${MOCK_REGISTRY:-ok}" in
    ok)       return 0 ;;
    404)      return 2 ;;
    mismatch) return 1 ;;
  esac
}

# ── probes ────────────────────────────────────────────────────────────────
mgmt_probe() { echo "${1:-portal} mgmt /startupz=200 /readyz=200 /livez=200 (mock)"; return "${MOCK_MGMT_RC:-0}"; }
api_unauth_is_closed() { echo "api unauth /api/v1/health=${MOCK_API_CODE:-401}"; [ "${MOCK_API_CODE:-401}" = 401 ] || [ "${MOCK_API_CODE:-401}" = 403 ]; }
pub_authorized_ok() {    # keeps the REAL credential gate: absent creds fail closed
  local cred
  if ! cred=$(portal_credentials) || [ -z "$cred" ]; then
    echo "publication: NO CREDENTIALS (PORTAL_BASIC_USER/PORTAL_BASIC_PASS or PORTAL_BASIC_AUTH_FILE) — criterion cannot be evaluated"
    return 1
  fi
  echo "publication authorized GET (mock)=${MOCK_PUB_AUTH:-200}"
  [ "${MOCK_PUB_AUTH:-200}" = 200 ]
}
pub_anon_is_closed()   { echo "publication anonymous GET (mock)=${MOCK_PUB_ANON:-401}"; [ "${MOCK_PUB_ANON:-401}" = 401 ] || [ "${MOCK_PUB_ANON:-401}" = 403 ]; }

# ── db / cnpg ─────────────────────────────────────────────────────────────
cnpg_state() {
  echo "cnpg instances=3 readyInstances=${MOCK_CNPG_READY:-3} primary=portal-db-2"
  echo "cnpg streamingStandbys=${MOCK_CNPG_STREAM:-2}"
  return "${MOCK_CNPG_RC:-0}"
}
psql_primary() {
  case "$1" in
    *schema_migrations*) echo "${MOCK_LEDGER:-1|53e37c762d9efd4f8985ad848d33a6a3604c4554e65accb39429d14d62dfdbe7|4c09d6b4a85e2d021516244988f48b92eade7acf}" ;;
    *pg_stat_activity*)  echo "${MOCK_DB_ROWS:-10.244.190.41|idle|2026-12-01T23:59:00Z}" ;;
    *pg_stat_replication*) echo "${MOCK_CNPG_STREAM:-2}" ;;
  esac
}
# ready_pod_imageids is NOT mocked: the real function runs against the mocked
# `kubectl get pods -l <deployment selector>`, so the selector plumbing and the
# multi-pod loop are covered by the tests (#340 review item 3).
