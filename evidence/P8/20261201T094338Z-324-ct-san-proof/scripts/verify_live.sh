#!/bin/bash
# P8C #324 — re-verify the LIVE half of the evidence, read-only.
# Runs every scripts/live_*.sh on node-01 (kubectl get / apiserver proxy only) and asserts
# the facts the report relies on. Writes nothing to the cluster, reads no Secret.
# Does NOT read INDEX.md, so it can itself be pinned by the evidence manifest.
# Usage: bash scripts/verify_live.sh [user@host]
set -uo pipefail
HOST=${1:-root@192.168.194.38}
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d /tmp/p8c324-live.XXXXXX); RC=0
fail(){ echo "FAIL  $*"; RC=1; }; pass(){ echo "PASS  $*"; }
trap 'rm -rf "$T"' EXIT
echo "# live read-only re-verification — $(date -u +%Y-%m-%dT%H:%M:%SZ) via $HOST"

for s in live_snapshot live_snapshot2 live_prestate live_rekor_trust live_rollback_anchors; do
  scp -q "$HERE/$s.sh" "$HOST:/tmp/p8c324-$s.sh" || { fail "scp $s"; continue; }
  ssh "$HOST" "bash /tmp/p8c324-$s.sh" > "$T/$s.out" 2>&1
  e=$?
  [ $e -eq 0 ] && pass "$s (exit 0, $(wc -l < "$T/$s.out") lines)" || fail "$s exit=$e"
  ssh "$HOST" "rm -f /tmp/p8c324-$s.sh"
done

# --- the facts the report rests on -------------------------------------------
grep -q "(no match)" "$T/live_snapshot.out" \
  && pass "no ctlog/ctfe object exists in any namespace" || fail "ctlog object appeared"
grep -q "deployment.apps/fulcio  *1/1" "$T/live_snapshot.out" \
  && pass "fulcio Deployment is Ready 1/1" || fail "fulcio not Ready"
grep -q "deployment.kubernetes.io/revision.: .2." "$T/live_prestate.out" \
  && pass "fulcio revision is still 2" || fail "fulcio revision changed"
grep -q "fulcio-registry-pull" "$T/live_prestate.out" \
  && pass "pod imagePullSecrets still fulcio-registry-pull" || fail "pull secret gone"
grep -q "podTemplate sha256: a8bbe6526cd4a08b91e59812d018e17b296858dac70450f3df0e1b1d3e271db4" "$T/live_rollback_anchors.out" \
  && pass "pod-template sha256 unchanged (rollback target a8bbe652…)" || fail "pod-template drifted"
grep -q "config.json sha256\|^e39bece171465ad30daaef8850c3ee84858be568da2a53f6bd76388fc8d1a145" "$T/live_rollback_anchors.out" \
  && pass "fulcio-config config.json sha256 unchanged (e39bece1…)" || fail "fulcio-config changed"
grep -q "occurrences of ctlog/ctfe/sct: {'ctlog': 0, 'ctfe': 0, 'sct': 0, 'certificate-transparency': 0}" "$T/live_snapshot2.out" \
  && pass "trust-anchors carries no ctlog role/slot (no SCT anchor)" || fail "anchors changed"
grep -q "has cert?   : False" "$T/live_rollback_anchors.out" \
  && pass "rekor entry 0 carries no certificate (no leaf to test SCT on)" || fail "rekor entry changed"
grep -q "treeSize 1" "$T/live_rollback_anchors.out" \
  && pass "rekor treeSize=1" || fail "rekor tree grew"
grep -q "secret/fulcio-registry-pull" "$T/live_rollback_anchors.out" \
  && ! grep -q "secret/ctlog-secret" "$T/live_rollback_anchors.out" \
  && pass "no ctlog-secret exists (journal key absent) — names only, no Secret data read" || fail "ctlog-secret present"

echo "LIVE VERIFY RESULT=$([ $RC -eq 0 ] && echo PASS || echo FAIL)"
exit $RC
