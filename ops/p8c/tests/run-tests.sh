#!/usr/bin/env bash
# run-tests.sh — offline regression harness for the #341 DEP-01/SCL package.
#
# Runs the REAL scripts with only the transport mocked (tests/mock-lib.sh via
# P8C_TEST_LIB), so the journal, the EXIT-trap unwind, the ordering and the rc
# logic are exercised, not re-implemented. No cluster, no registry, no network.
#
# Negative cases explicitly required by the #341 review:
#   T07 object replaced under our feet (uid mismatch) -> rollback must not delete it
#   T09 rollback --dry-run                              -> must send no DELETE
#   T11 create error after default-deny                 -> full unwind, deny removed
#   T14 missing policy                                  -> postcheck rc=1
#   T15 unauthorized publication probe                  -> postcheck rc=1
#   T16 API answers 200 without credentials             -> postcheck rc=1
#   T05 pod runs an image other than the lock            -> GATE=CLOSED
#   T24/T25 path@digest on a FOREIGN registry host       -> GATE=CLOSED
#   T28 registry token must not appear in curl argv      -> stdin only
#   T29 stale journal from an earlier run                -> untouched on gate refusal
#   T30 second Ready pod on another image                -> GATE=CLOSED
#   T32/T33 LIVE policy differs from Git / unreadable    -> postcheck rc=1
#   T34/T35 our PDB in a foreign ns / LIST refused       -> postcheck rc=1
#   T36 journal unwritable after create                  -> object removed by uid
#
# usage: run-tests.sh [-v]
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
P8C="$(cd "$HERE/.." && pwd)"
ROOT="$(cd "$P8C/../.." && pwd)"
VERBOSE=0
[ "${1:-}" = "-v" ] && VERBOSE=1

PASS=0; FAIL=0; FAILED_NAMES=()
DIGEST="sha256:1111111111111111111111111111111111111111111111111111111111111111"
REF="git.aiopslab.online/aiopslab/otus-diplom-portal"

fresh_mock() {
  MOCK_DIR=$(mktemp -d)
  : >"$MOCK_DIR/objects.tsv"; : >"$MOCK_DIR/calls.log"
  # objects that exist BEFORE the run: CNPG operator PDBs (must never be touched)
  printf 'pdb\tportal-db\topdb-1\npdb\tportal-db-primary\topdb-2\npod\tportal-abc123\tpod-1\n' >"$MOCK_DIR/objects.tsv"
  export MOCK_DIR P8C_TEST_LIB="$HERE/mock-lib.sh"
  export STATE_DIR="$MOCK_DIR/state" JOURNAL="$MOCK_DIR/state/journal.tsv"
  # manifests stay the real ones; only the lock files move into the fixture tree
  export POLICY_FILE="$ROOT/portal/manifests/networkpolicy.yaml"
  export TUNNEL_POLICY_FILE="$ROOT/portal/manifests/networkpolicy-tunnel-ingress.yaml"
  export HPA_FILE="$ROOT/portal/manifests/hpa.yaml" PDB_FILE="$ROOT/portal/manifests/pdb.yaml"
  export MIGRATOR_JOB_FILE="$P8C/migrator-probe.yaml"
  export MOCK_DEP_IMAGE="$REF@$DIGEST" MOCK_POD_IMAGEID="$REF@$DIGEST" MOCK_PULL_POLICY=IfNotPresent
  export MOCK_NODESELECTOR="" MOCK_MGMT_RC=0 MOCK_API_CODE=401 MOCK_PUB_AUTH=200 MOCK_PUB_ANON=401
  export MOCK_CNPG_RC=0 MOCK_CNPG_READY=3 MOCK_CNPG_STREAM=2 MOCK_JOB_SUCCEEDED=1
  export MOCK_REGISTRY=ok REPO_ROOT="$ROOT"
  export MOCK_DB_ROWS="10.244.190.41|idle|2026-12-02T00:10:00Z"
  export PORTAL_BASIC_USER=testuser PORTAL_BASIC_PASS=testpass
  export MOCK_FAIL_CREATE=""; unset MOCK_NETPOL_ALL MOCK_HPA_ALL
}

# gate fixture: a throwaway repo tree whose lock files can be manipulated
gate_fixture() { # <dir> <ref> <digest> <verified> <lock-risk>
  local d="$1" ref="$2" dig="$3" ver="$4"
  mkdir -p "$d/portal"
  cat >"$d/portal/versions.lock" <<EOF
verification_status: NOT_VERIFIED
image:
  registry: "$ref"
  digest: "$dig"
  base: "scratch"
EOF
  cat >"$d/images.lock" <<EOF
images:
  - component: portal
    image: $ref
    digest: "$dig"
    source_registry: git.aiopslab.online
    internal_registry: git.aiopslab.online
    verified: $ver
EOF
  echo "$d"
}

# gate_open_env — REPO_ROOT for a verified lock pair (what postcheck/apply expect)
gate_open_env() { export REPO_ROOT; REPO_ROOT=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true); }

# run a script, capture combined output + rc into OUT / RC
run() { OUT=$("$@" 2>&1); RC=$?; [ "$VERBOSE" = 1 ] && printf '%s\n' "$OUT" | sed 's/^/    | /'; return 0; }

check() { # check <name> <condition-description> <0/1 ok>
  local name="$1" desc="$2" ok="$3"
  if [ "$ok" = 0 ]; then PASS=$((PASS + 1)); printf 'PASS  %-6s %s\n' "$name" "$desc"
  else FAIL=$((FAIL + 1)); FAILED_NAMES+=("$name $desc"); printf 'FAIL  %-6s %s\n' "$name" "$desc"; fi
}
has() { printf '%s' "$OUT" | grep -qF -- "$1"; }

# ─────────────────────────────── gate ──────────────────────────────────────
t01_gate_closed_repo_state() {
  fresh_mock
  run bash "$P8C/release-precondition.sh"
  local ok=1
  [ "$RC" = 1 ] && has 'GATE=CLOSED' && has 'NOT_VERIFIED' && ok=0
  check T01 "gate closed on the real main locks (digest NOT_VERIFIED)" $ok
}

t02_gate_open() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  REPO_ROOT="$d" run bash "$P8C/release-precondition.sh"
  local ok=1
  [ "$RC" = 0 ] && has 'GATE=OPEN' && ok=0
  check T02 "gate opens only when lock+images.lock+registry+pod agree" $ok
}

t03_gate_registry_404() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  MOCK_REGISTRY=404 REPO_ROOT="$d" run bash "$P8C/release-precondition.sh"
  local ok=1; [ "$RC" = 1 ] && has 'registry-manifest-not-found' && ok=0
  check T03 "gate closed when the registry has no such manifest (404)" $ok
}

t04_gate_registry_bytes() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  MOCK_REGISTRY=mismatch REPO_ROOT="$d" run bash "$P8C/release-precondition.sh"
  local ok=1; [ "$RC" = 1 ] && has 'registry-manifest-not-verified' && ok=0
  check T04 "gate closed when manifest bytes do not hash to the locked digest" $ok
}

t05_gate_wrong_pod_image() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  MOCK_POD_IMAGEID="docker.io/library/import@sha256:114e0e70" REPO_ROOT="$d" run bash "$P8C/release-precondition.sh"
  local ok=1; [ "$RC" = 1 ] && has 'ready-pod-runs-other-image' && ok=0
  check T05 "gate closed when a Ready pod runs a different imageID than spec.image" $ok
}

t06_gate_ref_path() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  REPO_ROOT="$d" run bash "$P8C/release-precondition.sh"
  local ok=1
  has 'path=aiopslab/otus-diplom-portal' && ! has 'path=otus-diplom-portal ' && ok=0
  check T06 "registry path keeps the owner segment (aiopslab/...) — no double strip" $ok
}

t24_gate_foreign_registry_host_pod() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  # same owner/path/digest, DIFFERENT registry host: the old substring check
  # (`*aiopslab/otus-diplom-portal@sha256:*`) would have opened the gate.
  MOCK_POD_IMAGEID="evil.example/aiopslab/otus-diplom-portal@$DIGEST" REPO_ROOT="$d" \
    run bash "$P8C/release-precondition.sh"
  local ok=1; [ "$RC" = 1 ] && has 'ready-pod-runs-other-image' && ok=0
  check T24 "gate closed when a pod imageID matches path@digest on ANOTHER registry host" $ok
}

t25_gate_foreign_registry_host_deploy() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  export MOCK_DEP_IMAGE="evil.example/aiopslab/otus-diplom-portal@$DIGEST" \
         MOCK_POD_IMAGEID="evil.example/aiopslab/otus-diplom-portal@$DIGEST"
  REPO_ROOT="$d" run bash "$P8C/release-precondition.sh"
  local ok=1; [ "$RC" = 1 ] && has 'deployment-not-on-locked-digest' && ok=0
  check T25 "gate closed when the Deployment image carries a foreign registry host" $ok
}

t26_image_ref_canon() {
  OUT=$(bash -c "set -uo pipefail; P8C_TEST_LIB=''; . '$P8C/lib.sh'
p=0; f=0
chk(){ if image_ref_eq \"\$1\" \"\$2\"; then p=\$((p+1)); else f=\$((f+1)); echo \"NOT-EQUAL: \$1 vs \$2\"; fi; }
chk 'docker.io/library/postgres@sha256:aa' 'postgres@sha256:aa'
chk 'index.docker.io/library/postgres@sha256:aa' 'docker.io/postgres@sha256:aa'
chk 'local/otus-diplom-portal@sha256:aa' 'docker.io/local/otus-diplom-portal@sha256:aa'
chk '$REF@$DIGEST' '$REF@$DIGEST'
if image_ref_eq 'evil.example/aiopslab/otus-diplom-portal@$DIGEST' '$REF@$DIGEST'; then
  echo 'FALSE-POSITIVE: foreign host matched'; f=\$((f+1))
else p=\$((p+1)); fi
if image_ref_eq 'evil.example/$REF@$DIGEST' '$REF@$DIGEST'; then
  echo 'FALSE-POSITIVE: host-prefix matched'; f=\$((f+1))
else p=\$((p+1)); fi
echo \"EQ=PASS=\$p FAIL=\$f\"" 2>&1); RC=$?
  local ok=1; [ "$RC" = 0 ] && has 'EQ=PASS=6 FAIL=0' && ok=0
  check T26 "exact-ref comparison: runtime prefixes normalised, foreign host rejected" $ok
}

# ───────────────────────────── rollback ────────────────────────────────────
t07_rollback_uid_mismatch() {
  fresh_mock
  # live object was deleted and re-created: its uid no longer matches the journal
  printf 'networkpolicy\tp8c-cnpg-existing-flows\tuid-new-replaced\n' >>"$MOCK_DIR/objects.tsv"
  mkdir -p "$STATE_DIR"
  printf 'S1\tnetworkpolicy\tp8c-cnpg-existing-flows\tuid-old-stale\t2026-12-02T00:00:00Z\n' >"$JOURNAL"
  run bash "$P8C/dep01-rollback.sh" --no-probe
  local ok=1
  [ "$RC" = 0 ] && has 'SKIP(uid-mismatch)' && ! has 'DELETED' \
    && ! grep -q 'delete_uid' "$MOCK_DIR/calls.log" \
    && grep -q 'p8c-cnpg-existing-flows' "$MOCK_DIR/objects.tsv" && ok=0
  check T07 "object replaced after the journal entry is left in place (no DELETE sent)" $ok
}

t08_rollback_order() {
  fresh_mock
  mkdir -p "$STATE_DIR"
  printf 'S1\tnetworkpolicy\ta\tuid-a-1\t2026-12-02T00:00:00Z\nS2a\tnetworkpolicy\tb\tuid-b-1\t2026-12-02T00:00:01Z\nS3\tnetworkpolicy\tc\tuid-c-1\t2026-12-02T00:00:02Z\n' >"$JOURNAL"
  printf 'networkpolicy\ta\tuid-a-1\nnetworkpolicy\tb\tuid-b-1\nnetworkpolicy\tc\tuid-c-1\n' >"$MOCK_DIR/objects.tsv"
  run bash "$P8C/dep01-rollback.sh" --no-probe
  local order ok=1
  order=$(grep '^delete_uid' "$MOCK_DIR/calls.log" | awk '{print $2}' | tr '\n' ',')
  [ "$order" = "networkpolicy/c,networkpolicy/b,networkpolicy/a," ] && ok=0
  check T08 "rollback deletes in reverse creation order (S3 -> S2b -> S2a -> S1)" $ok
}

t09_rollback_dry_run_no_delete() {
  fresh_mock
  mkdir -p "$STATE_DIR"
  printf 'S2a\tnetworkpolicy\tbaseline-default-deny-all\tuid-x-1\t2026-12-02T00:00:00Z\n' >"$JOURNAL"
  printf 'networkpolicy\tbaseline-default-deny-all\tuid-x-1\n' >"$MOCK_DIR/objects.tsv"
  run bash "$P8C/dep01-rollback.sh" --dry-run --no-probe
  local ok=1
  [ "$RC" = 0 ] && has 'PLAN' && ! grep -q 'delete_uid' "$MOCK_DIR/calls.log" \
    && grep -q 'baseline-default-deny-all' "$MOCK_DIR/objects.tsv" && ok=0
  check T09 "rollback --dry-run sends no DELETE and changes nothing" $ok
}

# ─────────────────────────────── apply ─────────────────────────────────────
t10_apply_refuses_when_gate_closed() {
  fresh_mock; : >"$MOCK_DIR/objects.tsv"
  run bash "$P8C/dep01-apply.sh" --keep-tunnel
  local ok=1
  [ "$RC" = 1 ] && has 'GATE=CLOSED' && [ ! -s "$MOCK_DIR/objects.tsv" ] && ok=0
  check T10 "apply mutates nothing while the registry digest/lock is unconfirmed" $ok
}

t11_apply_unwind_on_create_error() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  export MOCK_FAIL_CREATE="networkpolicy/baseline-allow-dns-egress" REPO_ROOT="$d"
  run bash "$P8C/dep01-apply.sh" --keep-tunnel
  local remaining ok=1
  remaining=$(wc -l <"$MOCK_DIR/objects.tsv")
  [ "$RC" = 1 ] && has 'UNWIND=COMPLETE' && [ "$remaining" = 3 ] \
    && ! grep -q 'networkpolicy' "$MOCK_DIR/objects.tsv" \
    && has 'FAIL[S2b]' && ok=0
  check T11 "create error after default-deny unwinds every created object (deny removed)" $ok
}

t12_apply_happy_path() {
  fresh_mock; gate_open_env
  run bash "$P8C/dep01-apply.sh" --keep-tunnel --migrator-probe --scl --recreate
  local ok=1
  [ "$RC" = 0 ] && has 'DONE run=' \
    && grep -q 'p8c-portal-tunnel-ingress' "$MOCK_DIR/objects.tsv" \
    && grep -q 'hpa.*portal' "$MOCK_DIR/objects.tsv" \
    && grep -q 'pdb.*portal' "$MOCK_DIR/objects.tsv" \
    && ! grep -q 'portal-migrate-probe' "$MOCK_DIR/objects.tsv" && ok=0
  check T12 "full gated run applies S1..S3+addendum+SCL and removes the migrator probe" $ok
}

# ────────────────────────────── postcheck ──────────────────────────────────
seed_healthy() {
  printf 'pdb\tportal-db\topdb-1\npdb\tportal-db-primary\topdb-2\npod\tportal-abc123\tpod-1\n' >"$MOCK_DIR/objects.tsv"
  printf 'networkpolicy\tp8c-cnpg-existing-flows\tu1\nnetworkpolicy\tbaseline-default-deny-all\tu2\nnetworkpolicy\tbaseline-allow-dns-egress\tu3\nnetworkpolicy\tp8c-portal-flows\tu4\nnetworkpolicy\tp8c-migrator-flows\tu5\nhpa\tportal\tu6\npdb\tportal\tu7\npdb\tportal-db\tu8\npdb\tportal-db-primary\tu9\n' >>"$MOCK_DIR/objects.tsv"
  export MOCK_JOB_SUCCEEDED=1
}

t13_postcheck_pass() {
  fresh_mock; gate_open_env; seed_healthy
  run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 0 ] && has 'POSTCHECK=PASS' && ok=0
  check T13 "postcheck PASS when every criterion holds" $ok
}

t14_postcheck_missing_policy() {
  fresh_mock; gate_open_env; seed_healthy
  grep -v 'p8c-portal-flows' "$MOCK_DIR/objects.tsv" >"$MOCK_DIR/o" && mv "$MOCK_DIR/o" "$MOCK_DIR/objects.tsv"
  run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'POSTCHECK=FAIL' && has 'FAIL  all five DEP-01 policies present' && ok=0
  check T14 "a missing DEP-01 policy makes postcheck fail (rc=1), not a printed note" $ok
}

t15_postcheck_unauthorized_publication() {
  fresh_mock; gate_open_env; seed_healthy
  MOCK_PUB_AUTH=401 run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'FAIL  authorized 200 through the publication path' && ok=0
  check T15 "publication answering 401 fails the authorized-200 criterion" $ok
}

t16_postcheck_open_api() {
  fresh_mock; gate_open_env; seed_healthy
  MOCK_API_CODE=200 run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'FAIL  unauthenticated API through the Service is refused' && ok=0
  check T16 "API answering 200 without credentials fails the closed-API criterion" $ok
}

t17_postcheck_wrong_imageid() {
  fresh_mock; gate_open_env; seed_healthy
  MOCK_POD_IMAGEID="docker.io/library/import@sha256:114e0e70" run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'FAIL  ready pod imageID matches' && ok=0
  check T17 "postcheck fails when the ready pod imageID is not the locked digest" $ok
}

t18_postcheck_no_credentials() {
  fresh_mock; gate_open_env; seed_healthy
  unset PORTAL_BASIC_USER PORTAL_BASIC_PASS PORTAL_BASIC_AUTH_FILE
  run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'NO CREDENTIALS' && ok=0
  check T18 "absent publication credentials fail closed instead of waiving the criterion" $ok
}

t19_dns_assert_negative() {
  local f; f=$(mktemp)
  cat >"$f" <<'EOF'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: p8c-portal-flows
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
EOF
  OUT=$(bash -c "set -uo pipefail; P8C_TEST_LIB=''; . '$P8C/lib.sh'; dns_egress_assert '$f' p8c-portal-flows" 2>&1); RC=$?
  local ok=1; [ "$RC" = 1 ] && has 'both UDP and TCP' && ok=0
  check T19 "DNS assertion rejects a policy that opens only UDP/53" $ok
}

# ─────────────────── review items 1/2/3/4 (#340, 2nd pass) ────────────────
t28_registry_token_not_in_argv() {
  fresh_mock; local d stub; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  stub=$(mktemp -d)
  cat >"$stub/curl" <<'CURL'
#!/usr/bin/env bash
printf '%s\n' "$@" >"$MOCK_DIR/curl-argv.txt"
cat >"$MOCK_DIR/curl-stdin.txt"
printf '000'   # non-200 -> the gate stops at the registry step, which is all we need
CURL
  chmod +x "$stub/curl"
  # the REAL registry probe (the mock transport replaces it inside the gate, so
  # the credential path is exercised directly), with a FAKE token only
  export MOCK_DIR
  OUT=$(PATH="$stub:$PATH" FORGEJO_TOKEN="fake-token-not-a-real-credential" bash -c \
        "set -uo pipefail; P8C_TEST_LIB=''; . '$P8C/lib.sh'; registry_manifest_probe '$REF' '$DIGEST'; echo probe_rc=\$?" 2>&1); RC=$?
  local ok=1
  [ "$RC" = 0 ] && has 'probe_rc=1' \
    && ! grep -q 'fake-token-not-a-real-credential' "$MOCK_DIR/curl-argv.txt" \
    && grep -q 'fake-token-not-a-real-credential' "$MOCK_DIR/curl-stdin.txt" \
    && grep -q 'user = "oauth2' "$MOCK_DIR/curl-stdin.txt" && ok=0
  check T28 "registry credential goes through curl stdin, never argv (-u/-H removed)" $ok
}

t29_stale_journal_untouched_on_gate_refusal() {
  fresh_mock
  # a journal left behind by an EARLIER run, whose object is still in the cluster
  mkdir -p "$STATE_DIR"
  printf 'S3\tnetworkpolicy\tp8c-portal-flows\tuid-prev-run\t2026-12-01T20:00:00Z\n' >"$JOURNAL"
  printf 'networkpolicy\tp8c-portal-flows\tuid-prev-run\n' >>"$MOCK_DIR/objects.tsv"
  run bash "$P8C/dep01-apply.sh" --keep-tunnel --scl
  local ok=1
  [ "$RC" = 1 ] && has 'GATE=CLOSED' \
    && ! grep -q 'delete_uid' "$MOCK_DIR/calls.log" \
    && grep -q 'uid-prev-run' "$MOCK_DIR/objects.tsv" \
    && has 'created nothing' && ok=0
  check T29 "gate refusal never unwinds objects from an earlier run's journal" $ok
}

t30_second_ready_pod_wrong_image() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  MOCK_POD_IMAGEID2="docker.io/library/import@sha256:deadbeef" REPO_ROOT="$d" \
    run bash "$P8C/release-precondition.sh"
  local ok=1; [ "$RC" = 1 ] && has 'bad=1' && ok=0
  check T30 "gate checks EVERY Ready pod, not just the first" $ok
}

t31_selector_from_deployment_is_used() {
  fresh_mock; local d; d=$(gate_fixture "$(mktemp -d)" "$REF" "$DIGEST" true)
  local sel="app.kubernetes.io/name=pak-portal,release=r1"
  MOCK_SELECTOR="$sel" REPO_ROOT="$d" run bash "$P8C/release-precondition.sh"
  local ok=1
  [ "$RC" = 0 ] && has 'GATE=OPEN' && grep -q -- "get pods -l $sel" "$MOCK_DIR/calls.log" && ok=0
  check T31 "the pod query uses the Deployment's own selector (not a hardcoded label)" $ok
}

t32_postcheck_uses_live_policy_not_git() {
  fresh_mock; gate_open_env; seed_healthy
  # Git manifest for p8c-portal-flows is correct; the LIVE object opens only UDP.
  export MOCK_NETPOL_YAML_P8C_PORTAL_FLOWS='apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: p8c-portal-flows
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
      protocol: UDP'
  run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'dns_assert: live/p8c-portal-flows opens 53 without both UDP and TCP' && ok=0
  check T32 "postcheck judges the LIVE policy, not the (correct) file in Git" $ok
}

t33_postcheck_live_read_error_is_fail() {
  fresh_mock; gate_open_env; seed_healthy
  MOCK_NETPOL_READ_FAIL=1 run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'cannot read live policy' && ok=0
  check T33 "an unreadable live policy is a FAIL, not a silent skip" $ok
}

t34_foreign_pdb_detected() {
  fresh_mock; gate_open_env; seed_healthy
  MOCK_PDB_ALL=$'otherns   portal   1   N/A   1   1d' run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'foreign_objects=1' && ok=0
  check T34 "our PDB living in a foreign namespace is reported (PDB was not checked before)" $ok
}

t35_foreign_list_refused_is_fail() {
  fresh_mock; gate_open_env; seed_healthy
  MOCK_LIST_FAIL=1 run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'cannot LIST netpol cluster-wide' && ok=0
  check T35 "a refused cluster-wide LIST fails the no-foreign-object criterion" $ok
}

t36_journal_write_failure_removes_created_object() {
  fresh_mock; gate_open_env; : >"$MOCK_DIR/calls.log"
  : >"$MOCK_DIR/objects.tsv"   # nothing pre-exists: the first create must be unwound
  MOCK_JOURNAL_UNWRITABLE=1 run bash "$P8C/dep01-apply.sh" --keep-tunnel
  local ok=1
  [ "$RC" = 1 ] && has 'journal write failed after creating' \
    && grep -q 'create networkpolicy/p8c-cnpg-existing-flows' "$MOCK_DIR/calls.log" \
    && grep -q 'delete_uid networkpolicy/p8c-cnpg-existing-flows' "$MOCK_DIR/calls.log" \
    && ! grep -q 'networkpolicy' "$MOCK_DIR/objects.tsv" && ok=0
  check T36 "journal write failure after create removes the object by uid and stops" $ok
}

# ──────────────────────────── image switch ─────────────────────────────────
t22_switch_refuses_when_gate_closed() {
  fresh_mock
  run bash "$P8C/switch-image.sh"
  local ok=1
  [ "$RC" = 1 ] && has 'GATE=CLOSED' && ! grep -qE 'set image|patch' "$MOCK_DIR/calls.log" && ok=0
  check T22 "switch-image refuses (and patches nothing) while the release is unverified" $ok
}

t23_switch_applies_pinned_digest() {
  fresh_mock; gate_open_env
  run bash "$P8C/switch-image.sh" --pull-secret portal-registry-pull
  local ok=1
  [ "$RC" = 0 ] && has 'SWITCH=COMPLETE' \
    && grep -q 'set image' "$MOCK_DIR/calls.log" && grep -q 'patch' "$MOCK_DIR/calls.log" \
    && grep -q 'delete_uid pod/portal-abc123' "$MOCK_DIR/calls.log" && ok=0
  check T23 "switch pins the locked digest, drops the node pin and recreates the pod" $ok
}

t27_postcheck_foreign_registry_host() {
  fresh_mock; gate_open_env; seed_healthy
  MOCK_POD_IMAGEID="evil.example/aiopslab/otus-diplom-portal@$DIGEST" run bash "$P8C/postcheck.sh"
  local ok=1; [ "$RC" = 1 ] && has 'FAIL  ready pod imageID matches' && ok=0
  check T27 "postcheck fails when the pod's host differs from the locked registry" $ok
}

# ─────────────────────────── required files ────────────────────────────────
t20_manifests_parse() {
  OUT=$(python3 - "$P8C" <<'PY' 2>&1
import sys, yaml, glob
p8c = sys.argv[1]
files = [p8c + "/migrator-probe.yaml", p8c + "/../../portal/manifests/hpa.yaml",
         p8c + "/../../portal/manifests/pdb.yaml", p8c + "/../../portal/manifests/networkpolicy-tunnel-ingress.yaml"]
for f in files:
    docs = [d for d in yaml.safe_load_all(open(f)) if d]
    assert docs, f
    for d in docs:
        assert d["metadata"]["namespace"] == "portal", (f, d["metadata"].get("namespace"))
print("ok", len(files))
PY
); RC=$?
  local ok=1; [ "$RC" = 0 ] && has 'ok 4' && ok=0
  check T20 "manifests parse and every object is namespaced to portal" $ok
}

t21_migrator_reachable_field() {
  OUT=$(sed -n 's/^  name: __JOB_NAME__/name: repl/p' "$P8C/migrator-probe.yaml" | head -2); RC=0
  local ok=1
  grep -q '__IMAGE__' "$P8C/migrator-probe.yaml" && grep -q '__JOB_NAME__' "$P8C/migrator-probe.yaml" && ok=0
  check T21 "migrator probe keeps image/job placeholders the apply step substitutes" $ok
}

echo "== offline harness: real scripts, mocked transport"
t01_gate_closed_repo_state; t02_gate_open; t03_gate_registry_404; t04_gate_registry_bytes
t05_gate_wrong_pod_image; t06_gate_ref_path
t24_gate_foreign_registry_host_pod; t25_gate_foreign_registry_host_deploy; t26_image_ref_canon
t07_rollback_uid_mismatch; t08_rollback_order; t09_rollback_dry_run_no_delete
t10_apply_refuses_when_gate_closed; t11_apply_unwind_on_create_error; t12_apply_happy_path
t13_postcheck_pass; t14_postcheck_missing_policy; t15_postcheck_unauthorized_publication
t16_postcheck_open_api; t17_postcheck_wrong_imageid; t18_postcheck_no_credentials
t19_dns_assert_negative; t20_manifests_parse; t21_migrator_reachable_field
t22_switch_refuses_when_gate_closed; t23_switch_applies_pinned_digest
t27_postcheck_foreign_registry_host
t28_registry_token_not_in_argv; t29_stale_journal_untouched_on_gate_refusal
t30_second_ready_pod_wrong_image; t31_selector_from_deployment_is_used
t32_postcheck_uses_live_policy_not_git; t33_postcheck_live_read_error_is_fail
t34_foreign_pdb_detected; t35_foreign_list_refused_is_fail
t36_journal_write_failure_removes_created_object

echo
echo "== summary PASS=$PASS FAIL=$FAIL"
if [ "$FAIL" != 0 ]; then
  printf '   failed: %s\n' "${FAILED_NAMES[@]}"
  exit 1
fi
echo "== RESULT=ALL_PASS"
exit 0