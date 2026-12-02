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
# JOURNAL is per-run (see journal_new_run) — a shared file would let an unwind
# delete objects created by an EARLIER run (#340 review, item 2). An explicit
# JOURNAL in the environment always wins (tests and manual rollbacks).
JOURNAL="${JOURNAL:-}"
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
# EVERY run reserves a NEW, empty journal (journal-<run-id>.tsv) with an atomic
# O_EXCL create, so two runs can never share a file — not even when they start in
# the same second, and not when a file with that name is already on disk (an
# earlier run's rows would otherwise be unwound by this run's EXIT trap).
# A JOURNAL value inherited from the environment is NOT used for a new run: it
# is reported and ignored, so a stale path can never resurrect old rows.
journal_new_run() { # journal_new_run <run-id> — prints the reserved path
  local base="$1" cand i=0
  [ -n "${base:-}" ] || die "journal_new_run needs a run id"
  # In `$(journal_new_run ...)` the export below would be lost and the caller
  # would keep writing to the OLD journal — the isolation would silently vanish.
  [ "${BASH_SUBSHELL:-0}" = 0 ] || die "journal_new_run must not be called in a subshell (its JOURNAL export would be lost)"
  mkdir -p "$STATE_DIR" || die "cannot create $STATE_DIR"
  if [ -n "${JOURNAL:-}" ]; then
    echo "note: ignoring inherited JOURNAL=$JOURNAL — this run reserves its own file" >&2
  fi
  while [ "$i" -lt 100 ]; do
    if [ "$i" = 0 ]; then cand="$STATE_DIR/journal-$base.tsv"
    else                  cand="$STATE_DIR/journal-$base-$i.tsv"; fi
    # O_EXCL: the create FAILS if the file exists — no append, no reuse.
    if ( set -o noclobber; : >"$cand" ) 2>/dev/null; then
      JOURNAL="$cand"; export JOURNAL
      printf '%s' "$JOURNAL"; return 0
    fi
    i=$((i + 1))
  done
  die "cannot reserve a fresh journal in $STATE_DIR for run $base (100 names exist)"
}
journal_init() {
  [ -n "${JOURNAL:-}" ] || die "journal path is not set (call journal_new_run first)"
  [ -f "$JOURNAL" ]     || die "journal $JOURNAL was not reserved"
  # A non-empty file here would mean another run's rows are in play: refuse.
  [ ! -s "$JOURNAL" ]   || die "journal $JOURNAL is not empty — refusing to reuse another run's records"
  : >>"$JOURNAL" || die "cannot write journal $JOURNAL"
}
# journal_add returns non-zero if the row could not be written: the caller must
# then remove the just-created object BY UID, otherwise a live object would stay
# in the cluster with no journal entry (impossible to unwind later).
journal_add() {
  printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >>"$JOURNAL" || return 1
  return 0
}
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

# dns_shape_assert <text> <label> — STRUCTURAL assertion on the given text that a
# single egress rule selects kube-dns and opens port 53 BOTH UDP and TCP (the only
# shape that works with the Go resolver under default-deny).
# The previous version grepped `k8s-app: kube-dns`, `port: 53` and counted
# `protocol:` lines anywhere in the document: a policy with 5353/UDP + 5353/TCP,
# or one rule with the peer and another with the ports, passed (#340 review 3).
# This parser walks spec.egress, splits it into rules, binds each rule's peer
# (to:/from: labels) to that rule's own ports list, and compares port numbers
# exactly (53, not a substring of 5353). Anything it cannot parse fails closed.
dns_shape_assert() {
  local doc="$1" name="$2" out rc
  [ -n "$doc" ] || { echo "dns_assert: $name missing (empty document)"; return 1; }
  out=$(printf '%s\n' "$doc" | awk '
function indent(s,   m) { m = match(s, /^[ \t]*/); return m ? RLENGTH : 0 }
function trim(s) { sub(/^[ \t]+/, "", s); sub(/[ \t]+$/, "", s); return s }
function unquote(s,   q) { q = sprintf("%c", 39); gsub(q, "", s); gsub("\"", "", s); gsub(/[ \t]/, "", s); return s }
function hit(proto) {
  if (proto == "" || proto == "TCP") r_tcp = 1
  else if (proto == "UDP") r_udp = 1
}
function flush_port() {
  if (!p_active) return
  if (p_port ~ /^[0-9]+$/) {
    if (p_end ~ /^[0-9]+$/) { if (53 >= p_port + 0 && 53 <= p_end + 0) hit(p_proto) }
    else if (p_port + 0 == 53) hit(p_proto)
  }
  p_active = 0; p_port = ""; p_proto = ""; p_end = ""
}
function port_line(t,   v) {
  if (t ~ /^port:/)     { v = t; sub(/^port:[ \t]*/, "", v);     p_port = unquote(v) + 0; return 1 }
  if (t ~ /^endPort:/)  { v = t; sub(/^endPort:[ \t]*/, "", v);  p_end  = unquote(v) + 0; return 1 }
  if (t ~ /^protocol:/) { v = t; sub(/^protocol:[ \t]*/, "", v); p_proto = toupper(unquote(v)); return 1 }
  return 0
}
function flush_rule() {
  flush_port()
  if (inrule && r_dns) {
    dns_rule = 1
    if (r_udp && r_tcp) ok = 1
    else if (r_udp || r_tcp) one_proto = 1
  }
  inrule = 0; r_dns = 0; r_udp = 0; r_tcp = 0
  sect = ""; sect_ind = -1; entry_ind = -1
}
function walk(   i, t, ti, v, tail, ei, e_in) {
  ei = 0
  for (i = 1; i <= NR; i++) {
    t = trim(line[i])
    if (t ~ /^egress:/) { ei = i; e_in = indent(line[i]); break }
  }
  if (!ei) { print "has no egress section"; return 1 }
  tail = trim(line[ei]); sub(/^egress:/, "", tail); gsub(/[ \t]/, "", tail)
  if (tail == "[]") { print "has an empty egress list"; return 1 }
  for (i = ei + 1; i <= NR; i++) {
    t = trim(line[i]); ti = indent(line[i])
    if (t == "" || t ~ /^#/) continue
    if (ti <= e_in && t !~ /^-/) break
    if (t ~ /^-/) {
      v = t; sub(/^-[ \t]*/, "", v)
      if (item_ind < 0) item_ind = ti
      if (ti == item_ind) {
        flush_rule(); inrule = 1; rule_ind = ti
        if (v ~ /^to:/)    { sect = "to";    sect_ind = ti }
        if (v ~ /^from:/)  { sect = "from";  sect_ind = ti }
        if (v ~ /^ports:/) { sect = "ports"; sect_ind = ti; p_active = 1; port_line(v) }
        continue
      }
      if (sect != "" && ti >= sect_ind && (entry_ind < 0 || ti == entry_ind)) {
        entry_ind = ti
        if (sect == "ports") { flush_port(); p_active = 1; port_line(v) }
        continue
      }
      continue
    }
    if (!inrule) continue
    if (ti == rule_ind + 2) {
      flush_port(); sect = ""; sect_ind = -1; entry_ind = -1
      if (t ~ /^ports:/) { sect = "ports"; sect_ind = ti }
      if (t ~ /^to:/)    { sect = "to";    sect_ind = ti }
      if (t ~ /^from:/)  { sect = "from";  sect_ind = ti }
      continue
    }
    if (sect == "to" || sect == "from") {
      if (t ~ /^k8s-app:/) { v = t; sub(/^k8s-app:[ \t]*/, "", v); if (unquote(v) == "kube-dns") r_dns = 1 }
      continue
    }
    if (sect == "ports" && p_active) { port_line(t); continue }
  }
  flush_rule()
  if (ok) return 0
  if (one_proto) { print "opens 53 without both UDP and TCP"; return 1 }
  if (!dns_rule) { print "has no kube-dns egress peer"; return 1 }
  print "does not allow kube-dns port 53 UDP+TCP inside one egress rule"; return 1
}
BEGIN { inrule = 0; ok = 0; dns_rule = 0; one_proto = 0; sect = ""; sect_ind = -1; item_ind = -1; rule_ind = -1; entry_ind = -1; p_active = 0; p_port = ""; p_proto = ""; p_end = "" }
{ line[NR] = $0 }
END { exit walk() }'); rc=$?
  if [ "$rc" = 0 ]; then echo "dns_assert: $name selects kube-dns:53 UDP+TCP"; return 0; fi
  echo "dns_assert: $name ${out:-structural check failed}"
  return 1
}

# dns_egress_assert <file> <doc-name> — the same assertion against the manifest in
# Git. Used by the apply step to validate what it is about to create; postcheck
# uses dns_live_assert instead, because a correct file proves nothing about the
# object actually in the cluster (#340 review item 4).
dns_egress_assert() {
  local file="$1" name="$2" doc
  doc=$(extract_doc "$file" networkpolicy "$name")
  dns_shape_assert "$doc" "$name"
}

# netpol_yaml <name> — the LIVE object as YAML (read error is a hard failure).
netpol_yaml() { k -n "$NS" get networkpolicy "$1" -o yaml; }

# dns_live_assert <name> — assert the DNS shape of the LIVE policy, not the file.
# rc=1 when the object cannot be read or does not have the required shape.
dns_live_assert() {
  local name="$1" doc rc
  doc=$(netpol_yaml "$name" 2>&1); rc=$?
  if [ "$rc" != 0 ]; then echo "dns_live_assert: cannot read live policy $name (rc=$rc): $doc"; return 1; fi
  case "$doc" in *'Error from server'*|*'NotFound'*) echo "dns_live_assert: live policy $name unreadable: $doc"; return 1 ;; esac
  dns_shape_assert "$doc" "live/$name"
}

# deploy_selector — the Deployment's own label selector as "k=v,k2=v2".
# rc=1 when the Deployment cannot be read or carries no matchLabels: an empty
# selector would silently enumerate NOTHING (and `kubectl get pods -l ""` is not
# an error, it is a lie), so callers must fail before they touch pods.
# The previous implementation used `jsonpath={range $k,$v := ...}` — kubectl's
# jsonpath parser rejects it ("unrecognized character in action: U+002C ','"),
# so the selector was ALWAYS empty while the function still returned 0
# (#341 review 3). A Go template is used instead, and rc is propagated.
deploy_selector() {
  local out
  out=$(k -n "$NS" get deploy portal \
        -o go-template='{{range $k,$v := .spec.selector.matchLabels}}{{$k}}={{$v}},{{end}}' 2>/dev/null) || return 1
  out="${out%,}"
  case "$out" in
    ""|*" "*|*"{"*|*"}"*|*"<"*) echo "deploy_selector: unusable selector '${out}'" >&2; return 1 ;;
  esac
  printf '%s' "$out"
}

# foreign_objects — names of THIS package's objects that exist outside ns $NS.
# A cluster-wide LIST that fails is a FAILURE (it used to be read as "no rows",
# and PDB was not checked at all) — #340 review item 4.
# rc: 0 none found · 1 found some, or a LIST could not be performed
foreign_objects() {
  local kind out rc names n rows cnt=0
  for kind in netpol pdb hpa; do
    case "$kind" in
      netpol) names="p8c-cnpg-existing-flows baseline-default-deny-all baseline-allow-dns-egress p8c-portal-flows p8c-migrator-flows p8c-portal-tunnel-ingress" ;;
      pdb|hpa) names="portal" ;;
    esac
    out=$(k get "$kind" -A --no-headers 2>&1); rc=$?
    if [ "$rc" != 0 ]; then
      echo "foreign: cannot LIST $kind cluster-wide (rc=$rc): $out"; return 1
    fi
    case "$out" in *'Error from server'*|*'Forbidden'*) echo "foreign: LIST $kind refused: $out"; return 1 ;; esac
    [ -n "${out:-}" ] || continue
    for n in $names; do
      rows=$(printf '%s\n' "$out" | awk -v n="$n" -v ns="$NS" '$2==n && $1!=ns' | grep -c . || true)
      [ "${rows:-0}" = 0 ] && continue
      printf '%s\n' "$out" | awk -v n="$n" -v ns="$NS" '$2==n && $1!=ns{print "   foreign " $1 "/" $2 " (" "'"$kind"'" ")"}'
      cnt=$((cnt + rows))
    done
  done
  [ "$cnt" = 0 ] || { echo "foreign_objects=$cnt"; return 1; }
  echo "foreign_objects=0"
  return 0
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

# image_ref_canon <ref> — canonical form used ONLY for exact comparison.
# Rewrites exactly the runtime prefixes that are provably the same image
# (kubelet/containerd reports `docker.io/library/x` for the bare name `x`, and
# `index.docker.io/` is an alias of `docker.io/`). Nothing else is stripped, so
# `evil.example/aiopslab/otus-diplom-portal@sha256:…` can never match the locked
# `git.aiopslab.online/aiopslab/otus-diplom-portal@sha256:…` (#340 review: the
# previous substring match ignored the registry host).
image_ref_canon() {
  local ref="${1:-}" first rest
  ref="${ref#http://}"; ref="${ref#https://}"
  case "$ref" in index.docker.io/*) ref="docker.io/${ref#index.docker.io/}" ;; esac
  case "$ref" in
    */*) first="${ref%%/*}"; rest="${ref#*/}" ;;
    *)   first=""; rest="" ;;
  esac
  [ -n "${first:-}" ] || { printf 'docker.io/library/%s' "$ref"; return 0; }
  case "$first" in
    docker.io)
      case "$rest" in */*) : ;; *) ref="docker.io/library/${rest}" ;; esac ;;
    *.*|*:*|localhost) : ;;
    *) ref="docker.io/${ref}" ;;   # owner/name == Docker Hub namespace
  esac
  printf '%s' "$ref"
}

# image_ref_eq <actual> <expected> — EXACT identity of the whole reference
# (registry host + path + digest) after canonicalisation. No substring match.
image_ref_eq() { [ "$(image_ref_canon "${1:-}")" = "$(image_ref_canon "${2:-}")" ]; }

# full_image_ref_from_lock <lock-ref> <digest> — the one full reference the
# cluster must run. A lock that names only owner/name gets the Forgejo registry
# host prepended, so the Deployment/imageID carry an explicit host that can be
# compared by equality.
full_image_ref_from_lock() {
  local ref="$1" dig="$2" first
  first="${ref%%/*}"
  if [ "$first" = "$ref" ]; then printf '%s/%s@%s' "$REG_HOST" "$ref" "$dig"; return 0; fi
  case "$first" in
    *.*|*:*|localhost) printf '%s@%s' "$ref" "$dig" ;;
    *)                 printf '%s/%s@%s' "$REG_HOST" "$ref" "$dig" ;;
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
  # The token NEVER appears in argv (readable via ps / /proc/<pid>/cmdline on a
  # shared host): curl reads the credential from a config file on stdin — the
  # same rule the publication probes already follow (#340 review item 1).
  # user = "oauth2:<token>" with quotes/backslashes escaped for curl's config syntax.
  tok_esc=$(printf '%s' "$FORGEJO_TOKEN" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')
  code=$(curl -sS -o "$body" -D "$hdr" -w '%{http_code}' --max-time 30 \
          -K - \
          -H 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
          "https://${REG_HOST}/v2/${REG_REF_PATH}/manifests/${digest}" \
          <<<"user = \"oauth2:${tok_esc}\"")
  unset tok_esc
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

# ready_pod_imageids — "pod<TAB>ready<TAB>name=imageID ..." for every pod of the
# Deployment's OWN selector, taken from status.containerStatuses (what is actually
# running), not from spec.image. The selector that was read used to be dropped
# from the query (a hardcoded label was sent instead), so a Deployment whose
# labels changed was checked against the wrong pods — #340 review item 3.
# rc=1 if the selector cannot be read (never "no pods, therefore fine").
ready_pod_imageids() {
  local sel rc
  sel=$(deploy_selector); rc=$?
  if [ "$rc" != 0 ] || [ -z "${sel:-}" ]; then
    echo "imageid: cannot read the Deployment selector (rc=$rc, selector='${sel:-}')"; return 1
  fi
  echo "imageid: using deployment selector '$sel'" >&2
  k -n "$NS" get pods -l "$sel" -o \
    jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.status.conditions[?(@.type=="Ready")].status}{"\t"}{range .status.containerStatuses[*]}{.name}{"="}{.imageID}{" "}{end}{"\n"}{end}'
}

# ───────────────────────────── test seam ────────────────────────────────────
# Offline harness hook: sourcing this file last lets tests override every
# k_*/registry/probe function above without touching the production code path.
if [ -n "${P8C_TEST_LIB:-}" ]; then
  # shellcheck source=/dev/null
  . "$P8C_TEST_LIB"
fi
