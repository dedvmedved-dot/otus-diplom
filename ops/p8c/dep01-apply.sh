#!/usr/bin/env bash
# dep01-apply.sh — apply DEP-01 in the mandated order with a probe after every step.
#
#   S1  p8c-cnpg-existing-flows      (full CNPG allowlist; on existing pods)
#   S2a baseline-default-deny-all    (namespace default deny)
#   S2b baseline-allow-dns-egress    (DNS egress restored)
#   S3  p8c-portal-flows + p8c-migrator-flows (policies BEFORE workloads)
#   --keep-tunnel  additionally p8c-portal-tunnel-ingress (temporary publication path;
#                  see the header of that file — without it the nginx/ssh publication
#                  of the portal stops working even though the pod stays healthy)
#   --scl          afterwards SCL-01 HPA + SCL-02 PDB (portal only; CNPG PDBs untouched)
#
# Rules enforced by this script:
#   * refuses to run unless ops/p8c/release-precondition.sh passes (registry digest/lock
#     confirmed + deployment already on that digest). --dry-run skips that gate because
#     it performs no mutation; it validates parsing/selection through kubectl --dry-run=server.
#   * never adopts a pre-existing object: `kubectl create` only, and an object that already
#     exists aborts the run before any further step.
#   * records every created object's UID in $STATE_DIR/journal.tsv.
#   * on any hard probe failure: automatic uid-preconditioned rollback of the objects created
#     in this run (reverse order), then exit 1.
#
# usage: dep01-apply.sh [--dry-run] [--keep-tunnel] [--scl] [--no-auto-rollback]
# env:   KUBECONFIG, FORGEJO_TOKEN, STATE_DIR
# run from the repository root (or set POLICY_FILE/TUNNEL_POLICY_FILE absolute).
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib.sh"

DRY=0; KEEP_TUNNEL=0; DO_SCL=0; AUTO_RB=1
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --keep-tunnel) KEEP_TUNNEL=1 ;;
    --scl) DO_SCL=1 ;;
    --no-auto-rollback) AUTO_RB=0 ;;
    -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
    *) die "unknown argument: $a" ;;
  esac
done

RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)"
echo "== dep01-apply run=$RUN_ID dry_run=$DRY keep_tunnel=$KEEP_TUNNEL scl=$DO_SCL state=$STATE_DIR"

# ---------- gate ----------
if [ "$DRY" = 0 ]; then
  echo "== gate: release-precondition (fail-closed)"
  bash "$HERE/release-precondition.sh" || die "gate closed — no changes applied"
else
  note "dry-run: gate skipped (no mutation); expected separate PASS of release-precondition.sh"
fi

journal_init

create_obj() { # create_obj <label> <file> <kind> <name>
  local label="$1" file="$2" kind="$3" name="$4" doc uid
  doc=$(extract_doc "$file" "$kind" "$name")
  [ -n "$doc" ] || die "document not found in $file: $kind/$name"
  if exists "$kind" "$name"; then
    die "refusing to adopt pre-existing $kind/$name (uid=$(uid_of "$kind" "$name")) — step $label aborted"
  fi
  if [ "$DRY" = 1 ]; then
    printf '%s' "$doc" | "${K[@]}" create -f - --dry-run=server -o name || die "server-side dry-run rejected $kind/$name"
    echo "   [dry-run] $kind/$name validated by the API server (nothing persisted)"
    return 0
  fi
  printf '%s' "$doc" | "${K[@]}" create -f - >/dev/null || die "create failed: $kind/$name (step $label)"
  uid=$(uid_of "$kind" "$name")
  [ -n "$uid" ] || die "cannot read uid of created $kind/$name"
  journal_add "$label" "$kind" "$name" "$uid"
  echo "   created $kind/$name uid=$uid"
}

policies_present() { # hard structural check: every name must exist with a uid
  local n rc=0
  for n in "$@"; do
    if exists networkpolicy "$n"; then echo "   policy $n present uid=$(uid_of networkpolicy "$n")"; else echo "   policy $n MISSING"; rc=1; fi
  done
  return $rc
}

hard() { # hard <description> <command...> — failure triggers rollback path
  local d="$1"; shift
  echo "-- hard check: $d"
  if "$@"; then echo "   PASS: $d"; else
    echo "   FAIL: $d"
    if [ "$DRY" = 0 ] && [ "$AUTO_RB" = 1 ]; then
      echo "== automatic rollback (uid-preconditioned, reverse order)"
      bash "$HERE/dep01-rollback.sh" --from-journal "$JOURNAL" || echo "!! rollback reported errors — inspect journal $JOURNAL"
    fi
    exit 1
  fi
}

# structural_ok <kind> <name...> — object existence; in --dry-run nothing is
# persisted, so the check is reported and skipped (the server-side dry-run above
# already proved the API accepts the object).
structural_ok() {
  local kind="$1"; shift
  if [ "$DRY" = 1 ]; then
    echo "   [dry-run] existence check skipped for $kind/$* (nothing persisted)"; return 0
  fi
  if [ "$kind" = "one" ]; then           # structural_ok one <kind> <name>
    local k="$1" n="$2"
    if exists "$k" "$n"; then echo "   $k/$n present uid=$(uid_of "$k" "$n")"; return 0; fi
    echo "   $k/$n MISSING"; return 1
  fi
  policies_present "$@"
}

# ---------- S1 ----------
echo "== S1 p8c-cnpg-existing-flows"
create_obj S1 "$POLICY_FILE" networkpolicy p8c-cnpg-existing-flows
hard "S1: CNPG 3/3 with 2 streaming standbys" cnpg_state
hard "S1: portal mgmt probes still 200 (portal not yet selected by a policy)" portal_probe S1

# ---------- S2a ----------
echo "== S2a baseline-default-deny-all (expected transient degradation until S3)"
create_obj S2a "$POLICY_FILE" networkpolicy baseline-default-deny-all
hard "S2a: default-deny object present" structural_ok networkpolicy baseline-default-deny-all
note "S2a probe (recorded, not a gate): portal readiness is expected to drop until S3"
portal_probe S2a || true

# ---------- S2b ----------
echo "== S2b baseline-allow-dns-egress"
create_obj S2b "$POLICY_FILE" networkpolicy baseline-allow-dns-egress
hard "S2b: default-deny + allow-dns both present" structural_ok networkpolicy baseline-default-deny-all baseline-allow-dns-egress
portal_probe S2b || true

# ---------- S3 ----------
echo "== S3 p8c-portal-flows + p8c-migrator-flows"
create_obj S3 "$POLICY_FILE" networkpolicy p8c-portal-flows
create_obj S3 "$POLICY_FILE" networkpolicy p8c-migrator-flows
if [ "$KEEP_TUNNEL" = 1 ]; then
  echo "== S3 addendum p8c-portal-tunnel-ingress (temporary publication path)"
  create_obj S3-addendum "$TUNNEL_POLICY_FILE" networkpolicy p8c-portal-tunnel-ingress
else
  note "WARNING: nginx/ssh publication (chaos.jms-learnops.ru) stays CLOSED under S3 —"
  note "         the Gateway portal-gateway does not exist. Re-run with --keep-tunnel to keep it."
fi
hard "S3: policies present" structural_ok networkpolicy baseline-default-deny-all baseline-allow-dns-egress p8c-portal-flows p8c-migrator-flows
hard "S3: CNPG still 3/3 streaming" cnpg_state
hard "S3: portal /startupz /readyz /livez = 200 (DNS 53 + DB 5432 egress proven by /readyz)" portal_probe S3
api_probe

# ---------- SCL ----------
if [ "$DO_SCL" = 1 ]; then
  echo "== SCL-01 HPA + SCL-02 PDB (portal only)"
  create_obj SCL-01 "$MANIFEST_DIR/hpa.yaml" horizontalpodautoscaler portal
  create_obj SCL-02 "$MANIFEST_DIR/pdb.yaml" poddisruptionbudget portal
  hard "SCL: HPA portal present"   structural_ok one  hpa portal
  hard "SCL: PDB portal present"   structural_ok one  pdb portal
  note "CNPG operator PDBs (portal-db, portal-db-primary) are NOT touched by this package."
else
  note "SCL-01/02 not applied (add --scl to include HPA/PDB in the same gated run)"
fi

echo "== DONE run=$RUN_ID journal=$JOURNAL"
[ "$DRY" = 0 ] && echo "== rollback command: bash $HERE/dep01-rollback.sh --from-journal $JOURNAL"
exit 0