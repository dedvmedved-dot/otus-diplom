#!/usr/bin/env bash
# dep01-rollback.sh — remove ONLY the objects this package created, by UID.
#
# DEP-01 rollback semantics: "только вновь созданные объекты по UID-precondition".
# Two independent layers, because a GET-then-DELETE-by-name is NOT a precondition:
#   1. informational: the journal uid is compared with the live uid so the report
#      says why an object is skipped;
#   2. authoritative: the DELETE itself carries DeleteOptions.preconditions.uid,
#      evaluated by the API server inside the same request. If the object was
#      deleted and re-created in between, the server answers 409 Conflict and the
#      object survives — no window exists between check and act.
# Deletion order is the reverse of creation (S3 → S2b → S2a → S1), so default-deny
# and allow-dns disappear BEFORE the existing-flows policy.
#
# --dry-run sends no DELETE at all: it prints the plan from the journal and the
# live uid comparison (a "would delete" line is never a performed action).
#
# usage: dep01-rollback.sh [--from-journal <file>] [--dry-run] [--no-probe]
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

JOURNAL_OVERRIDE=""; DRY=0; PROBE=1
while [ $# -gt 0 ]; do
  case "$1" in
    --from-journal) JOURNAL_OVERRIDE="${2:?}"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    --no-probe) PROBE=0; shift ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done
[ -n "$JOURNAL_OVERRIDE" ] && JOURNAL="$JOURNAL_OVERRIDE"
[ -n "${JOURNAL:-}" ] || die "no journal given — use --from-journal <file> (apply prints its per-run journal path)"
[ -f "$JOURNAL" ] || die "journal not found: $JOURNAL"

echo "== dep01-rollback journal=$JOURNAL dry_run=$DRY"
echo "== journal (creation order)"
sed 's/^/   /' "$JOURNAL"

deleted=0; skipped=0; failed=0
while IFS=$'\t' read -r label kind name uid _; do
  [ -n "${name:-}" ] || continue
  cur=$(k_uid "$kind" "$name")
  if [ -z "${cur:-}" ]; then
    echo "SKIP(gone)          $label $kind/$name recorded=$uid"; skipped=$((skipped + 1)); continue
  fi
  if [ "${cur}" != "${uid}" ]; then
    echo "SKIP(uid-mismatch)  $label $kind/$name recorded=$uid current=$cur — replaced, not ours, left in place"
    skipped=$((skipped + 1)); continue
  fi
  if [ "$DRY" = 1 ]; then
    echo "PLAN                $label $kind/$name uid=$cur (no request sent)"
    continue
  fi
  if k_delete_uid "$kind" "$name" "$uid"; then
    echo "DELETED             $label $kind/$name uid=$uid"; deleted=$((deleted + 1))
  else
    echo "DELETE-FAILED       $label $kind/$name uid=$uid"; failed=$((failed + 1))
  fi
done < <(tac "$JOURNAL")

echo "== rollback summary deleted=$deleted skipped=$skipped failed=$failed"

if [ "$DRY" = 0 ]; then
  echo "== post-rollback object check (workloads must be untouched)"
  k -n "$NS" get pods -o wide 2>&1 | sed 's/^/   /'
  k -n "$NS" get netpol 2>&1 | sed 's/^/   /'
fi

if [ "$PROBE" = 1 ] && [ "$DRY" = 0 ]; then
  echo "== post-rollback health"
  if cnpg_state; then echo "   PASS: CNPG healthy after rollback"; else echo "   FAIL: CNPG not healthy after rollback"; failed=$((failed + 1)); fi
  if mgmt_probe rollback; then echo "   PASS: portal probes 200 after rollback"; else echo "   FAIL: portal probes after rollback"; failed=$((failed + 1)); fi
fi

[ "$failed" = 0 ] || exit 1
echo "== ROLLBACK=COMPLETE"
exit 0