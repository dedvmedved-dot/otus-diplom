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
#   * refuses to act on contradictory inputs: when --pre-manifest is given, all
#     three expectations (image+digest, pod template, imagePullSecrets) are
#     always derived from it, every explicitly provided expectation must agree
#     with it, and the ONE normalised pull-secret list is used both for the
#     ownership precondition and for verification (code 17, no kubectl call).
#     "Explicitly provided" covers the environment variables as well as the
#     flags, including an explicitly empty pull-secret list; both sources are
#     cross-checked INDEPENDENTLY, so the CLI cannot hide an environment claim
#     that contradicts the manifest, and two contradicting explicit claims are
#     refused as well;
#   * removes the Secret ONLY after the restored state has been verified
#     against the pre-mutation manifest: exact image string AND a present,
#     equal digest, canonical pod-template sha256, and the pull-secret list.
#     A matching image reference that carries no digest never authorises
#     cleanup;
#   * keeps the Secret and exits non-zero on EVERY failure — restore error,
#     rollout wait error/timeout, unreadable state, digest/template mismatch;
#     it never deletes the Secret when the budget cannot pay for the DELETE,
#     and after a DELETE that was actually sent it reports the Secret state as
#     UNKNOWN instead of pretending it was kept;
#   * bounds the whole run by a single monotonic budget measured in
#     nanoseconds (< 120 s hard cap): every kubectl call is charged against the
#     same deadline, the SIGKILL grace is reserved inside that deadline, and
#     exhaustion is signalled explicitly as code 12;
#   * never masks a return code: every kubectl rc is captured explicitly, each
#     call is logged with its phase label, and the exit status of the script IS
#     the outcome. `RESULT=FAIL code=N reason=<slug> secret=<state>` is printed
#     on every failure; `RESULT=PASS code=0 …` on success.
#   * validates argv arity and the decimal budget range before any computation
#     or kubectl call; every usage refusal is code 17 with a RESULT line.
#
# Exit codes (single source of truth; also printed as RESULT=... code=N)
#    0  restored + verified; Secret removed (or kept with --keep-secret)
#   10  restore failed: `rollout undo` rc!=0 and pre-manifest apply rc!=0
#   11  rollout did not complete: `rollout status` rc!=0
#   12  wait budget exceeded (< 120 s hard cap) — Secret kept, unless a DELETE
#       had already been sent, in which case the Secret state is `unknown`
#   13  image does not match the pre-mutation image, or carries no digest
#   14  pod template does not match the pre-mutation template
#   15  state unreadable/unparsable -> outcome unknown, Secret kept
#   16  imagePullSecrets differ from pre-state -> Secret NOT removed
#   17  usage/precondition error (no kubectl call performed)
#   20  restored + verified, but Secret deletion failed -> state `unknown`
#
# Secret states printed in RESULT: kept / kept-by-flag / absent / unknown.
#   `unknown` means a DELETE was sent but its outcome could not be confirmed;
#   the operator must check with `kubectl -n <ns> get secret <name>`.
#
# No cluster is required to exercise this script: point KUBECTL/--kubectl at a
# stub (see tests/fulcio/test_rollback_safe.py).
#
# Requirements: bash 4+, coreutils (`date` for log timestamps only, `timeout`),
# python3 (source of the monotonic deadline clock and the state helper). PyYAML
# is additionally required whenever --pre-manifest is used, because the manifest
# is both the apply fallback and the source of truth for cross-checking the
# expectations; without it the procedure fails closed before any kubectl call.
# ---------------------------------------------------------------------------
set -u
set -o pipefail
export LC_ALL=C

PROG=${0##*/}
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
HELPER=${HELPER:-$SCRIPT_DIR/fulcio_rollback_state.py}

KUBECTL=${KUBECTL:-kubectl}
NS=${NS:-sigstore}
DEPLOY=${DEPLOY:-fulcio}
SECRET=${SECRET:-fulcio-registry-pull}

# ------------------------------------------------------- 0. what was explicit
# "Explicitly provided" means the CLI flag OR the environment variable, and it
# includes an explicitly empty value: an operator who exports
# EXPECTED_PULL_SECRETS="" has stated "the pre-mutation state had no pull
# secrets", so a saved manifest that lists one is a CONTRADICTION to be refused,
# not a value to be silently overwritten (review #16086, item 1). Presence has
# to be captured before the defaults below are applied, hence the ${VAR+set}
# probes against the raw environment. The VALUES are captured here too, BEFORE
# the argv loop runs: a CLI flag must never overwrite an environment claim before
# that claim has been cross-checked against the manifest, or
# `EXPECTED_IMAGE="" --expected-image <manifest image>` hides the contradiction
# and the Secret is deleted on a state that the operator explicitly did not claim
# (review #312, item 1).
ENV_IMAGE_SET=0
ENV_SHA_SET=0
ENV_PULL_SET=0
ENV_EXPECTED_IMAGE=
ENV_EXPECTED_TEMPLATE_SHA256=
ENV_EXPECTED_PULL_SECRETS=
if [ "${EXPECTED_IMAGE+set}" = set ]; then
  ENV_IMAGE_SET=1
  ENV_EXPECTED_IMAGE=$EXPECTED_IMAGE
fi
if [ "${EXPECTED_TEMPLATE_SHA256+set}" = set ]; then
  ENV_SHA_SET=1
  ENV_EXPECTED_TEMPLATE_SHA256=$EXPECTED_TEMPLATE_SHA256
fi
if [ "${EXPECTED_PULL_SECRETS+set}" = set ]; then
  ENV_PULL_SET=1
  ENV_EXPECTED_PULL_SECRETS=$EXPECTED_PULL_SECRETS
fi

# CLI-side presence, kept apart from the environment for the same reason: the
# manifest cross-check has to see what came from where.
CLI_IMAGE_SET=0
CLI_SHA_SET=0
CLI_PULL_SET=0

BUDGET=${WAIT_BUDGET_SECONDS:-90}
EXPECTED_IMAGE=${EXPECTED_IMAGE:-}
EXPECTED_TEMPLATE_SHA256=${EXPECTED_TEMPLATE_SHA256:-}
EXPECTED_PULL_SECRETS=${EXPECTED_PULL_SECRETS:-}
PRE_MANIFEST=${PRE_MANIFEST:-}
KEEP_SECRET=0

IMAGE_SET=$ENV_IMAGE_SET
SHA_SET=$ENV_SHA_SET
PULL_SECRETS_SET=$ENV_PULL_SET

HARD_CAP_SECONDS=119        # contract: total wait budget must stay below 2 minutes
GRACE_SECONDS=2             # SIGKILL grace of the outer `timeout`, inside the deadline
DELETE_RESERVE_SECONDS=4    # cleanup needs >=1 s slice + the 2 s grace + headroom inside the deadline
NS_PER_S=1000000000

usage() {
  cat <<'USAGE'
Fulcio rollback, fail-safe variant (task #307).

Usage: rollback.sh [options]

  --kubectl PATH                 kubectl binary (default: $KUBECTL or kubectl)
  --namespace NAME               namespace (default: sigstore)
  --deployment NAME              deployment (default: fulcio)
  --secret NAME                  pull Secret created by the order
                                 (default: fulcio-registry-pull)
  --budget SECONDS               single wait budget, decimal 1..119 (default 90);
                                 the SIGKILL grace is reserved inside it, so a
                                 budget below 3 s leaves no room for any call
  --expected-image IMAGE         pre-mutation image INCLUDING @sha256:<digest>
  --expected-template-sha256 HEX  pre-mutation pod-template sha256 (64 hex)
  --expected-pull-secrets "a b"  pre-mutation imagePullSecrets (default: none)
  --pre-manifest FILE            saved `kubectl get deployment -o yaml`; used
                                 as apply fallback and as the source of truth:
                                 the three expectations are always derived from
                                 it and explicit --expected-* values must agree
  --keep-secret                  do not delete the Secret even on success
  -h, --help                     this text

Environment equivalents: KUBECTL NS DEPLOY SECRET WAIT_BUDGET_SECONDS
EXPECTED_IMAGE EXPECTED_TEMPLATE_SHA256 EXPECTED_PULL_SECRETS PRE_MANIFEST.
A variable that is SET — including EXPECTED_PULL_SECRETS="" — counts as an
explicit claim and is cross-checked against --pre-manifest; a contradiction is
code 17 with no kubectl call. The environment and the flags are checked
separately: a --expected-* flag that agrees with the manifest does NOT excuse a
contradicting environment variable, and two contradicting explicit claims are
refused too (code 17).

Exit codes: 0 ok, 10 restore failed, 11 rollout not complete, 12 budget
exceeded, 13 image/digest mismatch, 14 template mismatch, 15 state unreadable,
16 imagePullSecrets drift, 17 usage/precondition, 20 cleanup failed.
Secret states: kept, kept-by-flag, absent, unknown (DELETE sent, outcome
unconfirmed).
USAGE
}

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

# One canonical form for a pull-secret list, used by the ownership precondition
# and by verification alike: whitespace-separated, sorted, unique, no empties.
norm_pull() {
  printf '%s' "${1-}" | tr -s '[:space:]' '\n' | sed '/^$/d' | sort -u | tr '\n' ' ' \
    | sed 's/ $//'
}

# ------------------------------------------------------- 1. argv (validated first)
while [ "$#" -gt 0 ]; do
  OPT=$1
  case "$OPT" in
    --kubectl|--namespace|--deployment|--secret|--budget|--expected-image|\
    --expected-template-sha256|--expected-pull-secrets|--pre-manifest)
      if [ "$#" -lt 2 ]; then
        die 17 usage-error kept "option $OPT requires a value; nothing executed"
      fi
      VAL=$2
      # A missing value must not swallow the next flag: `--expected-pull-secrets
      # --keep-secret` is an arity error, not an empty list plus a dropped flag
      # (review #16086, item 4). An explicit empty argument ("") stays legal for
      # --expected-pull-secrets, because it is a statement of fact.
      case "$VAL" in
        --*)
          die 17 usage-error kept \
            "option $OPT requires a value but the next argument is the flag '$VAL'; nothing executed" ;;
      esac
      if [ "$OPT" != "--expected-pull-secrets" ] && [ -z "$VAL" ]; then
        die 17 usage-error kept "option $OPT requires a non-empty value; nothing executed"
      fi
      case "$OPT" in
        --kubectl)                  KUBECTL=$VAL ;;
        --namespace)                NS=$VAL ;;
        --deployment)               DEPLOY=$VAL ;;
        --secret)                   SECRET=$VAL ;;
        --budget)                   BUDGET=$VAL ;;
        --expected-image)           EXPECTED_IMAGE=$VAL; IMAGE_SET=1; CLI_IMAGE_SET=1 ;;
        --expected-template-sha256) EXPECTED_TEMPLATE_SHA256=$VAL; SHA_SET=1; CLI_SHA_SET=1 ;;
        --expected-pull-secrets)    EXPECTED_PULL_SECRETS=$VAL; PULL_SECRETS_SET=1; CLI_PULL_SET=1 ;;
        --pre-manifest)             PRE_MANIFEST=$VAL ;;
      esac
      shift 2
      ;;
    --keep-secret) KEEP_SECRET=1; shift ;;
    -h|--help)     usage; exit 0 ;;
    *) die 17 usage-error kept "unknown argument: $OPT; nothing executed" ;;
  esac
done

# ------------------------------------------------- 2. scalar validation (no maths)
for pair in "namespace:$NS" "deployment:$DEPLOY" "secret:$SECRET" "kubectl:$KUBECTL"; do
  name=${pair%%:*}
  value=${pair#*:}
  [ -n "$value" ] || die 17 usage-error kept "$name must not be empty; nothing executed"
done

case "$BUDGET" in
  ''|*[!0-9]*) die 17 usage-error kept \
    "budget must be a decimal integer number of seconds, got '$BUDGET'; nothing executed" ;;
esac
# Normalise leading zeros before any arithmetic: `090` must never be read as an
# invalid octal literal by the shell.
BUDGET=$(printf '%s' "$BUDGET" | sed 's/^0*//')
[ -n "$BUDGET" ] || BUDGET=0
# Length gate BEFORE the numeric comparison: a 20-digit value overflows bash's
# signed 64-bit arithmetic ("integer expression expected" on stderr, then the
# comparison silently succeeds and the run continues) — review #16086, item 4.
# Anything longer than the hard cap's own digit count cannot be in range, so it
# is refused here without ever being used in $((...)).
HARD_CAP_DIGITS=${#HARD_CAP_SECONDS}
if [ "${#BUDGET}" -gt "$HARD_CAP_DIGITS" ]; then
  die 17 usage-error kept \
    "budget has ${#BUDGET} digits after removing leading zeros, which cannot be inside 1..${HARD_CAP_SECONDS}s (the wait budget must stay below 2 minutes); nothing executed"
fi
if [ "$BUDGET" -lt 1 ] || [ "$BUDGET" -gt "$HARD_CAP_SECONDS" ]; then
  die 17 usage-error kept \
    "budget=${BUDGET}s is outside 1..${HARD_CAP_SECONDS}s (the wait budget must stay below 2 minutes); nothing executed"
fi

[ -r "$HELPER" ] || die 17 precondition-error kept "state helper not readable: $HELPER; nothing executed"
command -v python3 >/dev/null 2>&1 || die 17 precondition-error kept "python3 not found; nothing executed"
command -v timeout >/dev/null 2>&1 || die 17 precondition-error kept "coreutils timeout not found; nothing executed"

# ------------------------------- 3. expectations: manifest is the source of truth
if [ -n "$PRE_MANIFEST" ]; then
  [ -r "$PRE_MANIFEST" ] || die 17 precondition-error kept \
    "pre-manifest not readable: $PRE_MANIFEST; nothing executed"
  python3 -c 'import yaml' >/dev/null 2>&1 || die 17 precondition-error kept \
    "PyYAML is required to cross-check --pre-manifest against the explicit expectations; install it or omit --pre-manifest; nothing executed"
  DERIVED=$(python3 "$HELPER" expected --manifest "$PRE_MANIFEST" 2>&1) || die 17 \
    expected-state-unavailable kept "cannot derive expectations from '$PRE_MANIFEST': $DERIVED"
  M_IMAGE=""; M_SHA=""; M_PULL=""
  while IFS='=' read -r key value; do
    case "$key" in
      EXPECTED_IMAGE)           M_IMAGE=$value ;;
      EXPECTED_TEMPLATE_SHA256) M_SHA=$value ;;
      EXPECTED_PULL_SECRETS)    M_PULL=$value ;;
    esac
  done <<< "$DERIVED"
  [ -n "$M_IMAGE" ] && [ -n "$M_SHA" ] || die 17 expected-state-unavailable kept \
    "manifest '$PRE_MANIFEST' does not describe an image/pod template"
  M_PULL=$(norm_pull "$M_PULL")
  # Every explicitly provided expectation is cross-checked ON ITS OWN, one source
  # at a time (review #312, item 1). The effective value used from here on is
  # resolved CLI-over-environment, so comparing only that value lets a CLI flag
  # which agrees with the manifest swallow an environment claim that contradicts
  # it — `EXPECTED_IMAGE="" --expected-image <manifest image>` used to pass and
  # then delete the Secret. All three expectations are handled identically, and
  # the environment is checked FIRST so its contradiction is the one reported.
  if [ "$ENV_IMAGE_SET" -eq 1 ] && [ "$ENV_EXPECTED_IMAGE" != "$M_IMAGE" ]; then
    die 17 expected-state-conflict kept \
      "environment EXPECTED_IMAGE '${ENV_EXPECTED_IMAGE}' contradicts the saved manifest '${M_IMAGE}'; a CLI flag cannot override an explicit environment claim; nothing executed"
  fi
  if [ "$ENV_SHA_SET" -eq 1 ] && [ "$ENV_EXPECTED_TEMPLATE_SHA256" != "$M_SHA" ]; then
    die 17 expected-state-conflict kept \
      "environment EXPECTED_TEMPLATE_SHA256 '${ENV_EXPECTED_TEMPLATE_SHA256}' contradicts the saved manifest '${M_SHA}'; a CLI flag cannot override an explicit environment claim; nothing executed"
  fi
  if [ "$ENV_PULL_SET" -eq 1 ] && [ "$(norm_pull "$ENV_EXPECTED_PULL_SECRETS")" != "$M_PULL" ]; then
    die 17 expected-state-conflict kept \
      "environment EXPECTED_PULL_SECRETS '$(norm_pull "$ENV_EXPECTED_PULL_SECRETS")' contradict the saved manifest '${M_PULL}'; a CLI flag cannot override an explicit environment claim; nothing executed"
  fi
  if [ "$CLI_IMAGE_SET" -eq 1 ] && [ "$EXPECTED_IMAGE" != "$M_IMAGE" ]; then
    die 17 expected-state-conflict kept \
      "explicitly provided image '${EXPECTED_IMAGE}' contradicts the saved manifest '${M_IMAGE}'; nothing executed"
  fi
  if [ "$CLI_SHA_SET" -eq 1 ] && [ "$EXPECTED_TEMPLATE_SHA256" != "$M_SHA" ]; then
    die 17 expected-state-conflict kept \
      "explicitly provided template sha256 '${EXPECTED_TEMPLATE_SHA256}' contradicts the saved manifest '${M_SHA}'; nothing executed"
  fi
  if [ "$CLI_PULL_SET" -eq 1 ] && [ "$(norm_pull "$EXPECTED_PULL_SECRETS")" != "$M_PULL" ]; then
    die 17 expected-state-conflict kept \
      "explicitly provided imagePullSecrets '$(norm_pull "$EXPECTED_PULL_SECRETS")' contradict the saved manifest '${M_PULL}'; nothing executed"
  fi
  [ "$IMAGE_SET" -eq 1 ]           || EXPECTED_IMAGE=$M_IMAGE
  [ "$SHA_SET" -eq 1 ]             || EXPECTED_TEMPLATE_SHA256=$M_SHA
  [ "$PULL_SECRETS_SET" -eq 1 ]    || EXPECTED_PULL_SECRETS=$M_PULL
  log "expectations derived from $PRE_MANIFEST and cross-checked"
fi

# Two explicit claims that contradict EACH OTHER are refused as well, manifest or
# not: silently preferring one source is the same defect class as letting a CLI
# flag hide an environment claim (review #312, item 1). Unreachable when the
# manifest path above already ran, because both sources were checked against it.
if [ "$ENV_IMAGE_SET" -eq 1 ] && [ "$CLI_IMAGE_SET" -eq 1 ] \
   && [ "$ENV_EXPECTED_IMAGE" != "$EXPECTED_IMAGE" ]; then
  die 17 expected-state-conflict kept \
    "environment EXPECTED_IMAGE '${ENV_EXPECTED_IMAGE}' contradicts --expected-image '${EXPECTED_IMAGE}'; state one claim or make them agree; nothing executed"
fi
if [ "$ENV_SHA_SET" -eq 1 ] && [ "$CLI_SHA_SET" -eq 1 ] \
   && [ "$ENV_EXPECTED_TEMPLATE_SHA256" != "$EXPECTED_TEMPLATE_SHA256" ]; then
  die 17 expected-state-conflict kept \
    "environment EXPECTED_TEMPLATE_SHA256 '${ENV_EXPECTED_TEMPLATE_SHA256}' contradicts --expected-template-sha256 '${EXPECTED_TEMPLATE_SHA256}'; state one claim or make them agree; nothing executed"
fi
if [ "$ENV_PULL_SET" -eq 1 ] && [ "$CLI_PULL_SET" -eq 1 ] \
   && [ "$(norm_pull "$ENV_EXPECTED_PULL_SECRETS")" != "$(norm_pull "$EXPECTED_PULL_SECRETS")" ]; then
  die 17 expected-state-conflict kept \
    "environment EXPECTED_PULL_SECRETS '$(norm_pull "$ENV_EXPECTED_PULL_SECRETS")' contradict --expected-pull-secrets '$(norm_pull "$EXPECTED_PULL_SECRETS")'; state one claim or make them agree; nothing executed"
fi

EXPECTED_PULL_SECRETS=$(norm_pull "$EXPECTED_PULL_SECRETS")

[ -n "$EXPECTED_IMAGE" ] || die 17 precondition-error kept \
  "no pre-mutation image: pass --expected-image or --pre-manifest; nothing executed"
[ -n "$EXPECTED_TEMPLATE_SHA256" ] || die 17 precondition-error kept \
  "no pre-mutation template sha256: pass --expected-template-sha256 or --pre-manifest; nothing executed"
case "$EXPECTED_TEMPLATE_SHA256" in
  *[!0-9a-f]*|'') die 17 usage-error kept \
    "expected template sha256 must be 64 lowercase hex characters, got '$EXPECTED_TEMPLATE_SHA256'; nothing executed" ;;
esac
[ "${#EXPECTED_TEMPLATE_SHA256}" -eq 64 ] || die 17 usage-error kept \
  "expected template sha256 must be 64 lowercase hex characters (got ${#EXPECTED_TEMPLATE_SHA256}); nothing executed"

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

# ------------------------------------------------------- 4. one monotonic budget
# The deadline is measured on CLOCK_MONOTONIC, not on the wall clock: `date
# +%s%N` follows the (steppable, NTP-adjustable) realtime clock, so a backward
# step could extend the wait past the budget and a forward step could abort a
# healthy run (review #16086, item 3). `time.monotonic_ns()` is system-wide, so
# separate invocations agree, and it cannot go backwards.
# NOW_NS_CMD is a test hook: the offline suite substitutes a stub clock to drive
# the deadline boundary deterministically.
now_ns() {
  if [ -n "${NOW_NS_CMD:-}" ]; then
    "$NOW_NS_CMD"
  else
    python3 -c 'import time; print(time.monotonic_ns())'
  fi
}
T0_NS=$(now_ns)
case "$T0_NS" in
  ''|*[!0-9]*) die 17 clock-unavailable kept \
    "cannot read a monotonic nanosecond clock (got '$T0_NS'); nothing executed" ;;
esac
DEADLINE_NS=$(( T0_NS + BUDGET * NS_PER_S ))
elapsed_ms() { echo $(( ($(now_ns) - T0_NS) / 1000000 )); }
elapsed_s() { echo $(( ($(now_ns) - T0_NS) / NS_PER_S )); }
remaining_ns() { echo $(( DEADLINE_NS - $(now_ns) )); }
# Sub-second-precise deadline verdict: no rounding to whole seconds, because a
# 0.5 s overrun rounded down to `BUDGET` would let a late run print PASS
# (review #16086, item 3).
overrun_ms() { echo $(( ($(now_ns) - DEADLINE_NS) / 1000000 )); }

# Every call: charged against the single deadline, bounded by a real outer
# `timeout` whose SIGKILL grace is RESERVED INSIDE the deadline (so a 119 s
# budget can never take ~121 s). KEXEC records whether the binary was actually
# started — the difference between "kept, nothing sent" and "unknown, sent".
KOUT=""
KRC=0
KEXEC=0
kc() {
  local label=$1; shift
  local rem_ns slice_ns slice
  rem_ns=$(remaining_ns)
  slice_ns=$(( rem_ns - GRACE_SECONDS * NS_PER_S ))
  KOUT=""
  if [ "$slice_ns" -lt "$NS_PER_S" ]; then
    KRC=124
    KEXEC=0
    log "kubectl ${label}: NOT EXECUTED — less than $(( GRACE_SECONDS + 1 ))s of the ${BUDGET}s budget left after $(elapsed_s)s (the ${GRACE_SECONDS}s kill grace is charged inside the deadline)"
    return 0
  fi
  slice=$(( slice_ns / NS_PER_S ))
  KEXEC=1
  KOUT=$(timeout -k "${GRACE_SECONDS}s" "${slice}s" "$KUBECTL" --request-timeout="${slice}s" -n "$NS" "$@" 2>&1)
  KRC=$?
  case "$KRC" in
    0)   log "kubectl ${label}: rc=0 (slice=${slice}s, elapsed=$(elapsed_s)s)" ;;
    124) log "kubectl ${label}: TIMEOUT after ${slice}s — wait budget exhausted at $(elapsed_s)s" ;;
    137) KRC=124; log "kubectl ${label}: KILLED after ${slice}s — wait budget exhausted at $(elapsed_s)s" ;;
    *)   log "kubectl ${label}: rc=$KRC (elapsed=$(elapsed_s)s)" ;;
  esac
  if [ "$KRC" -ne 0 ] && [ -n "$KOUT" ]; then
    printf '%s\n' "$KOUT" | sed 's/^/    | /'
  fi
  return 0
}

# ------------------------------------------------- 5. restore the previous spec
kc rollout-undo rollout undo "deployment/$DEPLOY"
UNDO_RC=$KRC
if [ "$KEXEC" -eq 0 ]; then
  die 12 budget-exceeded kept \
    "the ${BUDGET}s wait budget left no room to start 'rollout undo' after $(elapsed_s)s"
fi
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
  if [ "$KEXEC" -eq 0 ]; then
    die 12 budget-exceeded kept \
      "the ${BUDGET}s wait budget left no room to apply the pre-mutation manifest after $(elapsed_s)s"
  fi
  if [ "$APPLY_RC" -eq 124 ]; then
    die 12 budget-exceeded kept \
      "applying the pre-mutation manifest exceeded the ${BUDGET}s wait budget (rollout undo rc=$UNDO_RC)"
  fi
  if [ "$APPLY_RC" -ne 0 ]; then
    die 10 restore-failed kept "rollout undo rc=$UNDO_RC, pre-manifest apply rc=$APPLY_RC"
  fi
fi

# --------------------------------------------------------------- 6. bounded wait
# The rollout wait must fit into the same slice the outer `timeout` will allow:
# kubectl's own --timeout is never larger than the remaining budget minus grace.
kc rollout-status rollout status "deployment/$DEPLOY" --timeout="$(( ($(remaining_ns) - GRACE_SECONDS * NS_PER_S) / NS_PER_S ))s"
STATUS_RC=$KRC
if [ "$KEXEC" -eq 0 ]; then
  die 12 budget-exceeded kept \
    "the ${BUDGET}s wait budget left no room for 'rollout status' after $(elapsed_s)s"
fi
if [ "$STATUS_RC" -eq 124 ]; then
  die 12 budget-exceeded kept "rollout status did not finish within the ${BUDGET}s wait budget (elapsed $(elapsed_s)s)"
fi
if [ "$STATUS_RC" -ne 0 ]; then
  die 11 rollout-not-complete kept "rollout status rc=$STATUS_RC after $(elapsed_s)s"
fi

# ------------------------------------------- 7. verify against the pre-mutation
# Only reads; on any doubt the Secret stays.
kc get-deployment get deployment "$DEPLOY" -o json
if [ "$KEXEC" -eq 0 ]; then
  die 12 budget-exceeded kept \
    "the ${BUDGET}s wait budget left no room to read the deployment back after $(elapsed_s)s"
fi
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
VERIFY_REASON=$(printf '%s\n' "$VERIFY_OUT" | sed -n 's/^VERDICT=FAIL reason=\([a-z0-9-]*\).*/\1/p' | tail -n 1)
[ -n "$VERIFY_REASON" ] || VERIFY_REASON=verification-failed
case "$VERIFY_RC" in
  0) : ;;
  3) die 13 "$VERIFY_REASON" kept "restored image does not match the pre-mutation image/digest — cleanup refused" ;;
  4) die 14 "$VERIFY_REASON" kept "restored pod template does not match the pre-mutation template" ;;
  5) die 16 "$VERIFY_REASON" kept "imagePullSecrets still differ from pre-state; removing the Secret could wedge image pulls" ;;
  *) die 15 state-unreadable kept "verification failed with rc=$VERIFY_RC" ;;
esac

# Deadline verdict in nanoseconds, compared without rounding: reaching the
# deadline at all is an overrun, and a 0.5 s overrun must not be reported as
# `elapsed=30s`-and-therefore-fine (review #16086, item 3).
NOW_NS=$(now_ns)
if [ "$NOW_NS" -ge "$DEADLINE_NS" ]; then
  OVER_MS=$(( (NOW_NS - DEADLINE_NS) / 1000000 ))
  die 12 budget-exceeded kept \
    "state was restored and verified, but the run reached the ${BUDGET}s deadline (${OVER_MS}ms over; sub-second overruns are not rounded away) — Secret/$SECRET intentionally kept"
fi

# ------------------------------------------------------- 8. remove only own Secret
if [ "$KEEP_SECRET" -eq 1 ]; then
  SECRET_STATE=kept-by-flag
  log "cleanup: --keep-secret given; Secret/$SECRET left in place"
else
  rem_ns=$(remaining_ns)
  if [ "$rem_ns" -lt $(( DELETE_RESERVE_SECONDS * NS_PER_S )) ]; then
    die 12 budget-exceeded kept \
      "restored+verified, but only $(( rem_ns / NS_PER_S ))s of the ${BUDGET}s budget is left, less than the ${DELETE_RESERVE_SECONDS}s needed to issue the DELETE safely; Secret/$SECRET intentionally NOT deleted"
  fi
  kc delete-secret delete secret "$SECRET" --ignore-not-found
  if [ "$KEXEC" -eq 0 ]; then
    die 12 budget-exceeded kept \
      "restored+verified, but the wait budget was exhausted before the DELETE of Secret/$SECRET was issued; Secret intentionally kept"
  fi
  case "$KRC" in
    0) SECRET_STATE=absent ;;
    124) die 12 budget-exceeded unknown \
      "DELETE Secret/$SECRET was sent but did not return inside the ${BUDGET}s budget; its state is UNKNOWN — check 'kubectl -n $NS get secret $SECRET'" ;;
    *) die 20 cleanup-failed unknown \
      "restored+verified, but DELETE Secret/$SECRET returned rc=$KRC after being sent; its state is UNKNOWN — check 'kubectl -n $NS get secret $SECRET'" ;;
  esac
fi

log "RESULT=PASS code=0 secret=${SECRET_STATE} restored=verified image=${EXPECTED_IMAGE} template_sha256=${EXPECTED_TEMPLATE_SHA256} elapsed_ms=$(elapsed_ms)"
exit 0
