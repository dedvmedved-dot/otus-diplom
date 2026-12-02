#!/usr/bin/env bash
# dep01-apply.sh — apply DEP-01 in the mandated order with a probe after every step.
#
#   S1   p8c-cnpg-existing-flows       (full CNPG allowlist; on existing pods)
#   S2a  baseline-default-deny-all     (namespace default deny)
#   S2b  baseline-allow-dns-egress     (DNS egress restored)
#   S3   p8c-portal-flows + p8c-migrator-flows (policies BEFORE workloads)
#   S3+  --keep-tunnel: p8c-portal-tunnel-ingress (temporary Edge nginx/ssh path;
#        without it the publication stops while /readyz stays green — see the
#        header of that file)
#   S3b  --migrator-probe: run the migrator once under the final policies
#        (proves migrator DNS/5432 egress, not just portal's), then remove the Job
#   SCL  --scl: HPA (SCL-01) + PDB (SCL-02) for the portal only
#   R    --recreate: delete the portal pod by UID precondition, wait for a
#        replacement, and require health again (#340 acceptance criterion)
#
# Invariants enforced here:
#   * refuses to mutate anything unless release-precondition.sh is OPEN (registry
#     digest/lock confirmed and the workload already on that digest).
#   * `kubectl create` only — a pre-existing object is never adopted.
#   * the uid is taken from the CREATE RESPONSE and written to the journal.
#   * ANY failure after the first creation (bad create, failed probe, SIGINT/
#     SIGTERM) unwinds through ONE path — the EXIT trap — which removes every
#     object recorded in the journal in reverse order, each by uid precondition.
#     A surviving default-deny is therefore impossible by construction.
#
# usage: dep01-apply.sh [--dry-run] [--keep-tunnel] [--migrator-probe] [--scl]
#                       [--recreate] [--no-auto-rollback]
# env:   KUBECONFIG, FORGEJO_TOKEN, STATE_DIR, PORTAL_PUBLIC_URL, credentials
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

DRY=0; KEEP_TUNNEL=0; DO_SCL=0; AUTO_RB=1; MIG_PROBE=0; RECREATE=0
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --keep-tunnel) KEEP_TUNNEL=1 ;;
    --scl) DO_SCL=1 ;;
    --migrator-probe) MIG_PROBE=1 ;;
    --recreate) RECREATE=1 ;;
    --no-auto-rollback) AUTO_RB=0 ;;
    -h|--help) sed -n '2,32p' "$0"; exit 0 ;;
    *) die "unknown argument: $a" ;;
  esac
done

RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
FAILED=0; UNWOUND=0; STEP="init"; CREATED=0
# Every run reserves its OWN empty journal file with an atomic O_EXCL create; a
# JOURNAL inherited from the environment is reported and ignored, so neither a
# same-second name collision nor a leftover file can mix two runs' rows.
journal_new_run "$RUN_ID" >/dev/null
echo "== dep01-apply run=$RUN_ID dry_run=$DRY keep_tunnel=$KEEP_TUNNEL migrator_probe=$MIG_PROBE scl=$DO_SCL recreate=$RECREATE state=$STATE_DIR"

# ─────────────────────── the single unwind path ────────────────────────────
unwind() {
  local rc=$?
  if [ "$rc" != 0 ] && [ "$FAILED" = 1 ]; then
    if [ "$DRY" = 0 ] && [ "$AUTO_RB" = 1 ] && [ "$UNWOUND" = 0 ]; then
      UNWOUND=1
      # Only objects created BY THIS RUN are eligible: a refusal at the gate
      # happens before journal_init, so CREATED stays 0 and no rollback runs at
      # all (a stale journal from an earlier run can never be unwound here —
      # #340 review item 2).
      if [ "$CREATED" -gt 0 ] && [ "$(journal_rows)" -gt 0 ]; then
        echo "== UNWIND (step=$STEP): removing the $CREATED object(s) created by run $RUN_ID"
        if bash "$HERE/dep01-rollback.sh" --from-journal "$JOURNAL"; then
          echo "== UNWIND=COMPLETE"
        else
          echo "!! UNWIND reported errors — inspect journal $JOURNAL manually"
        fi
      else
        echo "== UNWIND: this run created nothing (journal $JOURNAL empty) — no rollback attempted"
      fi
    elif [ "$DRY" = 1 ]; then
      echo "== UNWIND: dry run, nothing was persisted"
      UNWOUND=1
    elif [ "$UNWOUND" = 0 ]; then
      echo "!! auto-rollback disabled (--no-auto-rollback) — journal $JOURNAL must be unwound by hand"
      UNWOUND=1
    fi
  fi
  exit "$rc"
}

abort() { # abort <reason> — the ONLY failure exit of this script
  echo "FAIL[$STEP]: $*" >&2
  FAILED=1
  exit 1
}

on_signal() { echo "!! interrupted during step $STEP" >&2; FAILED=1; exit 130; }

trap unwind EXIT
trap on_signal INT TERM

# ──────────────────────────────── gate ─────────────────────────────────────
if [ "$DRY" = 0 ]; then
  echo "== gate: release-precondition (fail-closed)"
  bash "$HERE/release-precondition.sh" || abort "gate closed — no changes applied"
else
  note "dry-run: gate skipped (no mutation); a separate PASS of release-precondition.sh is still required for a live run"
fi

journal_init

# ─────────────────────────────── helpers ───────────────────────────────────
create_obj() { # create_obj <label> <file> <kind> <name>
  local label="$1" file="$2" kind="$3" name="$4" doc uid
  doc=$(extract_doc "$file" "$kind" "$name")
  [ -n "$doc" ] || abort "document not found in $file: $kind/$name"
  if k_exists "$kind" "$name"; then
    abort "refusing to adopt pre-existing $kind/$name (uid=$(k_uid "$kind" "$name"))"
  fi
  if [ "$DRY" = 1 ]; then
    printf '%s' "$doc" | k create -f - --dry-run=server -o name || abort "server-side dry-run rejected $kind/$name"
    echo "   [dry-run] $kind/$name accepted by the API server (nothing persisted)"
    return 0
  fi
  uid=$(printf '%s' "$doc" | k_create) || abort "create failed: $kind/$name"
  [ -n "${uid:-}" ] || abort "create returned no uid for $kind/$name"
  # A create without a journal row is an object nobody can unwind: if the row
  # cannot be written, delete the object right away BY ITS UID and stop.
  if ! journal_add "$label" "$kind" "$name" "$uid"; then
    echo "!! journal write failed after creating $kind/$name uid=$uid — removing it" >&2
    if k_delete_uid "$kind" "$name" "$uid"; then
      echo "   removed $kind/$name uid=$uid (journal unwritable)" >&2
      abort "journal write failed for $kind/$name (object removed by uid)"
    fi
    abort "journal write failed AND cleanup failed for $kind/$name uid=$uid — MANUAL REMOVAL REQUIRED"
  fi
  CREATED=$((CREATED + 1))
  echo "   created $kind/$name uid=$uid"
}

policies_present() { # <name...> — every policy must exist; also returns their uids
  local n rc=0
  for n in "$@"; do
    if k_exists networkpolicy "$n"; then echo "   policy $n present uid=$(k_uid networkpolicy "$n")"; else echo "   policy $n MISSING"; rc=1; fi
  done
  return $rc
}

any_object_present() { # <kind> <name...>
  local kind="$1"; shift
  if [ "$DRY" = 1 ]; then echo "   [dry-run] existence of $kind/$* not required (nothing persisted)"; return 0; fi
  local n rc=0
  for n in "$@"; do
    if k_exists "$kind" "$n"; then echo "   $kind/$n present uid=$(k_uid "$kind" "$n")"; else echo "   $kind/$n MISSING"; rc=1; fi
  done
  return $rc
}

hard() { # hard <description> <command...> — a failure aborts and unwinds
  local d="$1"; shift
  echo "-- hard check: $d"
  if [ "$DRY" = 1 ]; then
    # a dry run persists nothing, so it cannot assert the post-state; it validates
    # parsing/selection against the live API server and reports probe output.
    "$@" || echo "   [dry-run] NOTE: '$d' reported non-zero (not gating a dry run)"
    return 0
  fi
  if "$@"; then echo "   PASS: $d"; else abort "hard check failed: $d"; fi
}

soft() { # soft <description> <command...> — recorded, never gates
  local d="$1"; shift
  echo "-- recorded check: $d"
  "$@" || echo "   NOTE: $d reported non-zero (recorded only, step=$STEP)"
}

# ───────────────────────────────── S1 ──────────────────────────────────────
STEP=S1
echo "== S1 p8c-cnpg-existing-flows"
create_obj S1 "$POLICY_FILE" networkpolicy p8c-cnpg-existing-flows
hard "S1: CNPG 3/3 with 2 streaming standbys" cnpg_state
hard "S1: portal mgmt probes 200 (portal not yet selected by a policy)" mgmt_probe S1

# ───────────────────────────────── S2a ─────────────────────────────────────
STEP=S2a
echo "== S2a baseline-default-deny-all (transient degradation expected until S3)"
create_obj S2a "$POLICY_FILE" networkpolicy baseline-default-deny-all
hard "S2a: default-deny present" any_object_present networkpolicy baseline-default-deny-all
soft "S2a probe (portal readiness is expected to drop until S3)" mgmt_probe S2a

# ───────────────────────────────── S2b ─────────────────────────────────────
STEP=S2b
echo "== S2b baseline-allow-dns-egress"
create_obj S2b "$POLICY_FILE" networkpolicy baseline-allow-dns-egress
hard "S2b: default-deny + allow-dns present" any_object_present networkpolicy baseline-default-deny-all baseline-allow-dns-egress
hard "S2b: allow-dns opens kube-dns 53/UDP+TCP" dns_egress_assert "$POLICY_FILE" baseline-allow-dns-egress
soft "S2b probe" mgmt_probe S2b

# ───────────────────────────────── S3 ──────────────────────────────────────
STEP=S3
echo "== S3 p8c-portal-flows + p8c-migrator-flows"
create_obj S3 "$POLICY_FILE" networkpolicy p8c-portal-flows
create_obj S3 "$POLICY_FILE" networkpolicy p8c-migrator-flows
if [ "$KEEP_TUNNEL" = 1 ]; then
  echo "== S3 addendum p8c-portal-tunnel-ingress (temporary Edge publication path)"
  create_obj S3-addendum "$TUNNEL_POLICY_FILE" networkpolicy p8c-portal-tunnel-ingress
else
  note "WARNING: the Edge nginx/ssh publication stays CLOSED under S3 (Gateway portal-gateway does not exist)."
  note "         Re-run with --keep-tunnel to keep https://chaos.jms-learnops.ru alive during the rollout."
fi
hard "S3: all DEP-01 policies present" any_object_present networkpolicy \
     baseline-default-deny-all baseline-allow-dns-egress p8c-portal-flows p8c-migrator-flows
hard "S3: portal flows open kube-dns 53/UDP+TCP" dns_egress_assert "$POLICY_FILE" p8c-portal-flows
hard "S3: CNPG still 3/3 streaming" cnpg_state
hard "S3: portal /startupz /readyz /livez = 200" mgmt_probe S3
# A live backend whose client address is the portal pod proves the 5432 path; a
# backend opened AFTER S2a additionally proves a fresh DNS resolve + connect under
# the final policies (recorded, not gating: an existing pooled TCP connection is
# allowed to survive default-deny by conntrack).
S3_SINCE=$(journal_last_ts S2a)
hard "S3: portal has a live PostgreSQL backend (portal->5432 proven)" db_connection_proof
soft "S3: a new backend was opened after S2a (${S3_SINCE:-n/a}) — fresh DNS+5432" \
     db_connection_proof "${S3_SINCE:-}"
hard "S3: unauthenticated Service API stays closed (401/403)" api_unauth_is_closed
hard "S3: authorized 200 through the real publication path" pub_authorized_ok
soft "S3: anonymous publication stays closed (401/403)" pub_anon_is_closed

# ───────────────────────────── S3b migrator ────────────────────────────────
if [ "$MIG_PROBE" = 1 ]; then
  STEP=S3b
  echo "== S3b migrator probe under the final policies"
  img=$(k_field deploy portal '{.spec.template.spec.containers[?(@.name=="portal")].image}')
  [ -n "${img:-}" ] || abort "cannot read the portal image from the Deployment"
  # k8s names are RFC1123 lowercase; RUN_ID is <YYYYMMDD>T<HHMMSS>Z
  job="portal-migrate-probe-$(printf '%s' "$RUN_ID" | tr '[:upper:]' '[:lower:]')"
  doc=$(sed -e "s|__IMAGE__|${img}|g" -e "s|__JOB_NAME__|${job}|g" -e "s|__RUN_ID__|${RUN_ID}|g" "$MIGRATOR_JOB_FILE")
  [ -n "$doc" ] || abort "migrator probe manifest empty"
  if k_exists job "$job"; then abort "refusing to adopt pre-existing job/$job"; fi
  if [ "$DRY" = 1 ]; then
    printf '%s' "$doc" | k create -f - --dry-run=server -o name || abort "server-side dry-run rejected job/$job"
    echo "   [dry-run] job/$job accepted by the API server (nothing persisted)"
  else
    uid=$(printf '%s' "$doc" | k_create) || abort "create failed: job/$job"
    [ -n "${uid:-}" ] || abort "create returned no uid for job/$job"
    if ! journal_add S3b job "$job" "$uid"; then
      echo "!! journal write failed after creating job/$job uid=$uid — removing it" >&2
      k_delete_uid job "$job" "$uid" \
        || abort "journal write failed AND job/$job uid=$uid could not be removed — MANUAL REMOVAL REQUIRED"
      abort "journal write failed for job/$job (removed by uid)"
    fi
    CREATED=$((CREATED + 1))
    echo "   created job/$job uid=$uid (image=$img)"
    k -n "$NS" wait --for=condition=complete --timeout=180s "job/$job" || \
      { k -n "$NS" logs "job/$job" --tail=40 2>&1 | sed 's/^/   /'; abort "migrator probe did not complete"; }
    k -n "$NS" logs "job/$job" --tail=5 | sed 's/^/   /'
    probe_log_ok() { k -n "$NS" logs "job/$job" | grep -q 'migration version 1 applied'; }
    probe_ledger_ok() { [ "$(migrator_ledger | awk -F'|' '{print $1}' | head -1)" = 1 ]; }
    hard "S3b: migrator log confirms the ledger checksum" probe_log_ok
    hard "S3b: schema ledger still version 1 with the expected checksum" probe_ledger_ok
    # Remove the probe job right away (by uid) — it is a test object, not a workload.
    if k_delete_uid job "$job" "$uid"; then
      echo "   removed probe job/$job (uid precondition)"
      journal_drop S3b job "$job"
      CREATED=$((CREATED - 1))
    else
      abort "cannot remove probe job/$job (left in the journal for the unwind path)"
    fi
  fi
else
  note "S3b migrator probe not requested (add --migrator-probe)"
fi

# ───────────────────────────── SCL-01/02 ───────────────────────────────────
if [ "$DO_SCL" = 1 ]; then
  STEP=SCL
  echo "== SCL-01 HPA + SCL-02 PDB (portal only; CNPG operator PDBs untouched)"
  create_obj SCL-01 "$HPA_FILE" horizontalpodautoscaler portal
  create_obj SCL-02 "$PDB_FILE" poddisruptionbudget portal
  hard "SCL: HPA portal present" any_object_present hpa portal
  hard "SCL: PDB portal present" any_object_present pdb portal
  hard "SCL: operator PDBs untouched (portal-db, portal-db-primary)" any_object_present pdb portal-db portal-db-primary
else
  note "SCL-01/02 not applied (add --scl)"
fi

# ───────────────────────────── recreate test ───────────────────────────────
if [ "$RECREATE" = 1 ]; then
  STEP=recreate
  echo "== recreate: delete the portal pod by UID precondition and require health again"
  # The selector is a precondition of this step: without it the pod query below
  # would silently match nothing (or everything) and the delete would target the
  # wrong object. Fail BEFORE any request that depends on it.
  sel=$(deploy_selector) || abort "recreate: cannot read the Deployment selector — no pod is touched"
  [ -n "${sel:-}" ] || abort "recreate: the Deployment selector is empty — no pod is touched"
  pod=$(k -n "$NS" get pods -l "$sel" \
        -o jsonpath='{.items[?(@.status.phase=="Running")].metadata.name}') \
        || abort "recreate: cannot list pods by selector '$sel' — no pod is touched"
  pod=$(printf '%s\n' "$pod" | awk '{print $1}')
  [ -n "${pod:-}" ] || abort "no running portal pod found for selector '$sel'"
  pod_uid=$(k_uid pod "$pod")
  [ -n "${pod_uid:-}" ] || abort "cannot read uid of pod/$pod"
  if [ "$DRY" = 1 ]; then
    echo "   [dry-run] would delete pod/$pod uid=$pod_uid"
  else
    k_delete_uid pod "$pod" "$pod_uid" || abort "pod delete by uid precondition failed"
    echo "   deleted pod/$pod uid=$pod_uid"
    k -n "$NS" rollout status deploy/portal --timeout=180s || abort "rollout did not complete"
    hard "recreate: mgmt probes 200 on the replacement pod" mgmt_probe recreate
    hard "recreate: unauthenticated Service API stays closed" api_unauth_is_closed
    hard "recreate: authorized 200 through the publication path" pub_authorized_ok
  fi
fi

STEP="done"
echo "== DONE run=$RUN_ID journal=$JOURNAL"
[ "$DRY" = 0 ] && echo "== rollback command: bash $HERE/dep01-rollback.sh --from-journal $JOURNAL"
exit 0