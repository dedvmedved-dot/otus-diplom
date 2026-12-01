#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Task #307 — Fulcio rollback, fail-safe variant (repository-only procedure).
#
# Supersedes, for FUTURE operations only, the historical evidence script
#   evidence/P8/20261201T0300Z-304-fulcio-image-mutation/rollback.sh
# which had two defects:
#   (D1) it deleted Secret/<secret> unconditionally, i.e. also when the
#        restore had failed or the rollout never completed, and
#   (D2) it always exited 0 (the last statement was an `echo`), so the
#        `rollout status` return code was captured but never propagated.
# That file is historical evidence and is NOT edited by this change.
#
# This procedure:
#   * removes the Secret ONLY after the restored state has been verified
#     against the saved pre-mutation manifest (image, pod template,
#     imagePullSecrets);
#   * keeps the Secret and exits non-zero on EVERY failure — restore error,
#     rollout wait error/timeout, unreadable state, digest/template mismatch;
#   * bounds the whole wait by a single budget (< 120 s hard cap) and says
#     explicitly when it is exceeded;
#   * never masks a return code: every kubectl call is charged against the one
#     deadline, each rc is captured with `|| rc=$?`-style logic, and the exit
#     status of the script IS the outcome.
#
# Exit codes (single source of truth; also printed as RESULT=... code=N)
#    0  restored + verified; Secret removed (or kept with --keep-secret)
#   10  restore failed: `rollout undo` rc!=0 and pre-manifest apply rc!=0
#   11  rollout did not complete: `rollout status` rc!=0
#   12  wait budget exceeded (< 120 s hard cap)
#   13  image does not match the pre-mutation image/digest
#   14  pod template does not match the pre-mutation template
#   15  state unreadable/unparsable -> outcome unknown, Secret kept
#   16  imagePullSecrets differ from pre-state -> Secret NOT removed
#   17  usage/precondition error (no kubectl call performed)
#   20  restored + verified, but Secret deletion failed
#
# Every non-zero exit prints `RESULT=FAIL code=<N> reason=<slug> secret=<state>`.
# No cluster is required to exercise this script: point KUBECTL/--kubectl at a
# stub (see tests/fulcio/test_rollback_safe.py).
# ---------------------------------------------------------------------------
set -u
set -o pipefail

PROG=${0##*/}
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
HELPER=${HELPER:-$SCRIPT_DIR/fulcio_rollback_state.py}

KUBECTL=${KUBECTL:-kubectl}
NS=${NS:-sigstore}
DEPLOY=${DEPLOY:-fulcio}
SECRET=${SECRET:-fulcio-registry-pull}
BUDGET=${WAIT_BUDGET_SECONDS:-90}
EXPECTED_IMAGE=${EXPECTED_IMAGE:-}
EXPECTED_TEMPLATE_SHA256=${EXPECTED_TEMPLATE_SHA256:-}
EXPECTED_PULL_SECRETS=${EXPECTED_PULL_SECRETS:-}
PRE_MANIFEST=${PRE_MANIFEST:-}
KEEP_SECRET=0
PULL_SECRETS_SET=0

HARD_CAP_SECONDS=119   # contract: total wait budget must stay below 2 minutes

usage() {
  cat <<'USAGE'
Fulcio rollback, fail-safe variant (task #307).

Usage: rollback.sh [options]

  --kubectl PATH                 kubectl binary (default: $KUBECTL or kubectl)
  --namespace NAME               namespace (default: sigstore)
  --deployment NAME              deployment (default: fulcio)
  --secret NAME                  pull Secret created by the order
                                 (default: fulcio-registry-pull)
  --budget SECONDS               single wait budget, 1..119 (default 90)
  --expected-image IMAGE         pre-mutation image incl. digest
  --expected-template-sha256 HEX  pre-mutation pod-template sha256
  --expected-pull-secrets "a b"  pre-mutation imagePullSecrets (default: none)
  --pre-manifest FILE            saved `kubectl get deployment -o yaml`;
                                 used as apply fallback and to derive the three
                                 expectations when they are not passed
  --keep-secret                  do not delete the Secret even on success
  -h, --help                     this text

Environment equivalents: KUBECTL NS DEPLOY SECRET WAIT_BUDGET_SECONDS
EXPECTED_IMAGE EXPECTED_TEMPLATE_SHA256 EXPECTED_PULL_SECRETS PRE_MANIFEST.

Exit codes: 0 ok, 10 restore failed, 11 rollout not complete, 12 budget
exceeded, 13 image mismatch, 14 template mismatch, 15 state unreadable,
16 imagePullSecrets drift, 17 usage/precondition, 20 cleanup failed.
USAGE
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --kubectl)                    KUBECTL=${2:?missing value for --kubectl}; shift 2 ;;
    --namespace)                  NS=${2:?missing value for --namespace}; shift 2 ;;
    --deployment)                 DEPLOY=${2:?missing value for --deployment}; shift 2 ;;
    --secret)                     SECRET=${2:?missing value for --secret}; shift 2 ;;
    --budget)                     BUDGET=${2:?missing value for --budget}; shift 2 ;;
    --expected-image)             EXPECTED_IMAGE=${2:?missing value for --expected-image}; shift 2 ;;
    --expected-template-sha256)   EXPECTED_TEMPLATE_SHA256=${2:?missing value for --expected-template-sha256}; shift 2 ;;
    --expected-pull-secrets)      EXPECTED_PULL_SECRETS=${2-}; PULL_SECRETS_SET=1; shift 2 ;;
    --pre-manifest)               PRE_MANIFEST=${2:?missing value for --pre-manifest}; shift 2 ;;
    --keep-secret)                KEEP_SECRET=1; shift ;;
    -h|--help)                    usage; exit 0 ;;
    *) printf '%s: unknown argument: %s\n' "$PROG" "$1" >&2; usage >&2; exit 17 ;;
  esac
done

log() { printf '%s %s[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$PROG" "$$" "$*"; }

# die CODE REASON SECRET_STATE [detail...]
die() {
  local code=$1 reason=$2 secret_state=$3
  shift 3
  printf '%s %s[%s] RESULT=FAIL code=%s reason=%s secret=%s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$PROG" "$$" "$code" "$reason" "$secret_state"
  if [ "$#" -gt 0 ]; then log "$*"; fi
  exit "$code"
}

T0=$(date +%s)
DEADLINE=$((T0 + BUDGET))
now() { date +%s; }
elapsed() { echo $(( $(now) - T0 )); }
remaining() { echo $(( DEADLINE - $(now) )); }

# ---------------------------------------------------------------- preconditions
case "$BUDGET" in
  ''|*[!0-9]*) die 17 usage-error kept "budget must be an integer, got '$BUDGET'" ;;
esac
if [ "$BUDGET" -lt 1 ] || [ "$BUDGET" -ge "$((HARD_CAP_SECONDS + 1))" ]; then
  die 17 usage-error kept \
    "budget=${BUDGET}s is outside 1..${HARD_CAP_SECONDS}s (the wait budget must stay below 2 minutes); nothing executed"
fi
[ -r "$HELPER" ] || die 17 precondition-error kept "state helper not readable: $HELPER; nothing executed"
command -v python3 >/dev/null 2>&1 || die 17 precondition-error kept "python3 not found; nothing executed"
command -v timeout >/dev/null 2>&1 || die 17 precondition-error kept "coreutils timeout not found; nothing executed"

if [ -n "$PRE_MANIFEST" ]; then
  [ -r "$PRE_MANIFEST" ] || die 17 precondition-error kept "pre-manifest not readable: $PRE_MANIFEST; nothing executed"
  if [ -z "$EXPECTED_IMAGE" ] || [ -z "$EXPECTED_TEMPLATE_SHA256" ]; then
    DERIVED=$(python3 "$HELPER" expected --manifest "$PRE_MANIFEST" 2>&1) \
      || die 17 expected-state-unavailable kept "cannot derive expectations from '$PRE_MANIFEST': $DERIVED"
    while IFS='=' read -r key value; do
      case "$key" in
        EXPECTED_IMAGE)            [ -n "$EXPECTED_IMAGE" ] || EXPECTED_IMAGE=$value ;;
        EXPECTED_TEMPLATE_SHA256)  [ -n "$EXPECTED_TEMPLATE_SHA256" ] || EXPECTED_TEMPLATE_SHA256=$value ;;
        EXPECTED_PULL_SECRETS)     [ "$PULL_SECRETS_SET" -eq 1 ] || EXPECTED_PULL_SECRETS=$value ;;
      esac
    done <<< "$DERIVED"
    log "expectations derived from $PRE_MANIFEST"
  fi
fi
[ -n "$EXPECTED_IMAGE" ] || die 17 precondition-error kept \
  "no pre-mutation image: pass --expected-image or --pre-manifest; nothing executed"
[ -n "$EXPECTED_TEMPLATE_SHA256" ] || die 17 precondition-error kept \
  "no pre-mutation template sha256: pass --expected-template-sha256 or --pre-manifest; nothing executed"
if [ "$KEEP_SECRET" -eq 0 ]; then
  case " $EXPECTED_PULL_SECRETS " in
    *" $SECRET "*)
      die 17 precondition-error kept \
        "pre-state already references Secret/$SECRET in imagePullSecrets; it was not created by this order and must not be removed (use --keep-secret if that is intended)" ;;
  esac
fi

log "START ns=$NS deploy=$DEPLOY secret=$SECRET budget=${BUDGET}s hard_cap=${HARD_CAP_SECONDS}s"
log "expected image=$EXPECTED_IMAGE"
log "expected template_sha256=$EXPECTED_TEMPLATE_SHA256 pull_secrets='${EXPECTED_PULL_SECRETS}'"

# ------------------------------------------------------------------ kubectl exec
# Every call: charged against the single deadline, bounded by a real outer
# `timeout`, rc preserved in KRC, output in KOUT. A 124 means the wait budget
# (or the remaining slice of it) was exhausted -> explicit budget signal.
KOUT=""
KRC=0
kc() {
  local label=$1; shift
  local r
  r=$(remaining)
  if [ "$r" -le 0 ]; then
    KOUT=""
    KRC=124
    log "kubectl ${label}: NOT EXECUTED — wait budget exhausted after $(elapsed)s"
    return 0
  fi
  KOUT=$(timeout -k 2 "${r}s" "$KUBECTL" --request-timeout="${r}s" -n "$NS" "$@" 2>&1)
  KRC=$?
  case "$KRC" in
    0)   log "kubectl ${label}: rc=0" ;;
    124) log "kubectl ${label}: TIMEOUT after ${r}s (wait budget exhausted at $(elapsed)s)" ;;
    137) KRC=124; log "kubectl ${label}: KILLED after ${r}s (wait budget exhausted at $(elapsed)s)" ;;
    *)   log "kubectl ${label}: rc=$KRC" ;;
  esac
  if [ "$KRC" -ne 0 ] && [ -n "$KOUT" ]; then
    printf '%s\n' "$KOUT" | sed 's/^/    | /'
  fi
  return 0
}

# ------------------------------------------------- 1. restore the previous spec
kc rollout-undo rollout undo "deployment/$DEPLOY"
UNDO_RC=$KRC
if [ "$UNDO_RC" -eq 124 ]; then
  die 12 budget-exceeded kept "rollout undo did not return within the ${BUDGET}s wait budget"
fi
if [ "$UNDO_RC" -ne 0 ]; then
  if [ -z "$PRE_MANIFEST" ]; then
    die 10 restore-failed kept \
      "rollout undo rc=$UNDO_RC and no --pre-manifest fallback is available"
  fi
  log "rollout undo rc=$UNDO_RC -> fallback apply of $PRE_MANIFEST"
  kc apply-pre-manifest apply -f "$PRE_MANIFEST"
  APPLY_RC=$KRC
  if [ "$APPLY_RC" -eq 124 ]; then
    die 12 budget-exceeded kept "applying the pre-mutation manifest exceeded the ${BUDGET}s wait budget (rollout undo rc=$UNDO_RC)"
  fi
  if [ "$APPLY_RC" -ne 0 ]; then
    die 10 restore-failed kept "rollout undo rc=$UNDO_RC, pre-manifest apply rc=$APPLY_RC"
  fi
fi

# --------------------------------------------------------------- 2. bounded wait
WAIT_SLICE=$(remaining)
if [ "$WAIT_SLICE" -lt 1 ]; then
  die 12 budget-exceeded kept "no budget left for the rollout wait after $(elapsed)s"
fi
kc rollout-status rollout status "deployment/$DEPLOY" --timeout="${WAIT_SLICE}s"
STATUS_RC=$KRC
if [ "$STATUS_RC" -eq 124 ]; then
  die 12 budget-exceeded kept "rollout status did not finish within the ${BUDGET}s wait budget (elapsed $(elapsed)s)"
fi
if [ "$STATUS_RC" -ne 0 ]; then
  die 11 rollout-not-complete kept "rollout status rc=$STATUS_RC after $(elapsed)s"
fi

# ------------------------------------------- 3. verify against the pre-mutation
# Only reads; on any doubt the Secret stays.
kc get-deployment get deployment "$DEPLOY" -o json
if [ "$KRC" -eq 124 ]; then
  die 12 budget-exceeded kept "reading the deployment back exceeded the ${BUDGET}s wait budget"
fi
if [ "$KRC" -ne 0 ]; then
  die 15 state-unreadable kept "kubectl get deployment rc=$KRC — restored state unknown"
fi

VERIFY_OUT=$(printf '%s' "$KOUT" | python3 "$HELPER" verify \
  --deployment-json - \
  --expected-image "$EXPECTED_IMAGE" \
  --expected-template-sha256 "$EXPECTED_TEMPLATE_SHA256" \
  --expected-pull-secrets "$EXPECTED_PULL_SECRETS" 2>&1)
VERIFY_RC=$?
printf '%s\n' "$VERIFY_OUT"
case "$VERIFY_RC" in
  0) : ;;
  3) die 13 image-mismatch kept "restored image does not match the pre-mutation image/digest" ;;
  4) die 14 template-mismatch kept "restored pod template does not match the pre-mutation template" ;;
  5) die 16 pull-secrets-drift kept "imagePullSecrets still differ from pre-state; removing the Secret could wedge image pulls" ;;
  *) die 15 state-unreadable kept "verification failed with rc=$VERIFY_RC" ;;
esac

TOTAL=$(elapsed)
if [ "$TOTAL" -gt "$HARD_CAP_SECONDS" ]; then
  die 12 budget-exceeded kept \
    "total procedure time ${TOTAL}s exceeds the ${HARD_CAP_SECONDS}s hard cap (state was restored and verified; Secret intentionally kept)"
fi

# ------------------------------------------------------- 4. remove only own Secret
if [ "$KEEP_SECRET" -eq 1 ]; then
  SECRET_STATE=kept-by-flag
  log "cleanup: --keep-secret given; Secret/$SECRET left in place"
else
  kc delete-secret delete secret "$SECRET" --ignore-not-found
  if [ "$KRC" -eq 124 ]; then
    die 20 cleanup-failed may-remain "deleting Secret/$SECRET timed out at the budget edge"
  fi
  if [ "$KRC" -ne 0 ]; then
    die 20 cleanup-failed may-remain "restored+verified, but deleting Secret/$SECRET failed (rc=$KRC)"
  fi
  SECRET_STATE=absent
fi

log "RESULT=PASS code=0 restored=verified image=${EXPECTED_IMAGE} template_sha256=${EXPECTED_TEMPLATE_SHA256} secret=${SECRET_STATE} elapsed=$(elapsed)s"
exit 0
