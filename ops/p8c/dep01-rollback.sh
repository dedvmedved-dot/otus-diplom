#!/usr/bin/env bash
# dep01-rollback.sh — remove ONLY the objects this package created, by UID precondition.
#
# Semantics (DEP-01 "rollback: только вновь созданные объекты по UID-precondition, no-overwrite"):
#   * journal order is the creation order; deletion runs in reverse (S3 -> S2b -> S2a -> S1),
#     so default-deny / allow-dns disappear BEFORE the existing-flows policy.
#   * for every journal row the CURRENT uid is compared with the recorded uid:
#       equal   -> delete
#       mismatch-> SKIP with an explicit warning (someone replaced the object; it is not ours)
#       missing -> SKIP (already gone)
#   * workloads are never deleted or patched. CNPG Cluster is never touched.
#   * after deletion the script re-probes: portal probes + CNPG 3/3. A non-zero exit means
#     the rollback itself left the service degraded and needs a human look.
#
# usage: dep01-rollback.sh [--from-journal <file>] [--dry-run] [--no-probe]
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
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
[ -f "$JOURNAL" ] || die "journal not found: $JOURNAL"

echo "== dep01-rollback journal=$JOURNAL dry_run=$DRY"
echo "== journal contents (creation order)"
cat "$JOURNAL" | sed 's/^/   /'

deleted=0; skipped=0; failed=0
while IFS=$'\t' read -r label kind name uid ts; do
  [ -n "${name:-}" ] || continue
  cur=$(uid_of "$kind" "$name")
  if [ -z "$cur" ]; then
    echo "SKIP(missing)  $label $kind/$name uid=$uid"; skipped=$((skipped+1)); continue
  fi
  if [ "$cur" != "$uid" ]; then
    echo "SKIP(uid-mismatch) $label $kind/$name recorded=$uid current=$cur — not ours, left in place"
    skipped=$((skipped+1)); continue
  fi
  if [ "$DRY" = 1 ]; then
    echo "[dry-run] would delete $kind/$name uid=$cur"; continue
  fi
  if "${K[@]}" -n "$NS" delete "$kind" "$name" --wait=true --timeout=60s >/dev/null; then
    echo "DELETED        $label $kind/$name uid=$uid"; deleted=$((deleted+1))
  else
    echo "DELETE-FAILED  $label $kind/$name uid=$uid"; failed=$((failed+1))
  fi
done < <(tac "$JOURNAL")

echo "== rollback summary deleted=$deleted skipped=$skipped failed=$failed"

if [ "$DRY" = 0 ]; then
  echo "== post-rollback object check (workloads must be untouched)"
  "${K[@]}" -n "$NS" get pods -o wide 2>&1 | sed 's/^/   /'
  "${K[@]}" -n "$NS" get netpol 2>&1 | sed 's/^/   /'
fi

if [ "$PROBE" = 1 ] && [ "$DRY" = 0 ]; then
  echo "== post-rollback health"
  if cnpg_state; then echo "   PASS: CNPG healthy after rollback"; else echo "   FAIL: CNPG not healthy after rollback"; failed=$((failed+1)); fi
  if portal_probe rollback; then echo "   PASS: portal probes 200 after rollback"; else echo "   FAIL: portal probes after rollback"; failed=$((failed+1)); fi
fi

[ "$failed" = 0 ] || exit 1
echo "== ROLLBACK=COMPLETE"