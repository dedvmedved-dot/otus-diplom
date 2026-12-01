#!/usr/bin/env bash
# Offline reproduction of the architect's blocker on #307 / PR #308
# (issue #307, comment 16014, item 1) for the OLD procedure (commit 042906e)
# and the FIXED procedure (this branch). No cluster, no mutations:
# KUBECTL points at a stub that only records argv and replays canned output.
#
# Scenario (verbatim from the review):
#   * the saved pre-mutation manifest references Secret/fulcio-registry-pull;
#   * --expected-image / --expected-template-sha256 are passed explicitly and
#     agree with the manifest;
#   * the read-back Deployment differs by NOT referencing that Secret.
# Expected on the fixed procedure: exit 17, no kubectl call at all.
# Observed on the old procedure: undo -> status -> get -> delete, rc=0,
# secret=absent (the Secret is destroyed while it is still needed).
#
# Usage: bash evidence/P8/20261201T0430Z-307-fulcio-rollback-safe-r2/harness/repro-blocker.sh
set -u
export LC_ALL=C

REPO=${REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)}
OLD_SHA=042906e8b9fe11d1ec2954ec31b541b1553190f7
FIXTURE="$REPO/tests/fulcio/fixtures/fulcio-deploy-pre-304.yaml"
HELPER="$REPO/ops/fulcio/fulcio_rollback_state.py"
NEW_SH="$REPO/ops/fulcio/rollback.sh"
WORK=$(mktemp -d /tmp/307-repro-XXXXXX)
trap 'rm -rf "$WORK"' EXIT

# --- stub kubectl -----------------------------------------------------------
cat > "$WORK/kubectl" <<'STUB'
#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\n")
if "rollout" in argv and "undo" in argv:
    sys.exit(0)
if "rollout" in argv and "status" in argv:
    sys.exit(0)
if "get" in argv and "deployment" in argv:
    with open(os.environ["STUB_DEPLOYMENT"], encoding="utf-8") as fh:
        sys.stdout.write(fh.read())
    sys.exit(0)
if "delete" in argv and "secret" in argv:
    print('secret "fulcio-registry-pull" deleted')
    sys.exit(0)
sys.exit(0)
STUB
chmod 755 "$WORK/kubectl"

# --- manifest that already references the Secret ---------------------------
python3 - "$FIXTURE" "$WORK/pre-with-secret.yaml" <<'PY'
import sys, yaml
src, dst = sys.argv[1], sys.argv[2]
doc = yaml.safe_load(open(src, encoding="utf-8"))
doc["spec"]["template"]["spec"]["imagePullSecrets"] = [{"name": "fulcio-registry-pull"}]
open(dst, "w", encoding="utf-8").write(yaml.safe_dump(doc, sort_keys=False))
PY

# --- read-back Deployment WITHOUT the Secret reference ---------------------
python3 - "$FIXTURE" "$WORK/readback.json" <<'PY'
import json, sys, yaml
doc = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
tmpl = doc["spec"]["template"]
tmpl["spec"].pop("imagePullSecrets", None)
live = {"apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": "fulcio", "namespace": "sigstore"}, "spec": {"template": tmpl}}
open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(live))
PY

EXP=$(python3 "$HELPER" expected --manifest "$WORK/pre-with-secret.yaml")
IMAGE=$(printf '%s\n' "$EXP" | sed -n 's/^EXPECTED_IMAGE=//p')
SHA=$(printf '%s\n' "$EXP" | sed -n 's/^EXPECTED_TEMPLATE_SHA256=//p')

git -C "$REPO" show "$OLD_SHA:ops/fulcio/rollback.sh" > "$WORK/rollback-old.sh"

run_case() {
  local label=$1 script=$2 log="$WORK/calls-$(basename "$1").jsonl"
  : > "$log"
  local out rc
  out=$(STUB_LOG="$log" STUB_DEPLOYMENT="$WORK/readback.json" \
        KUBECTL="$WORK/kubectl" HELPER="$HELPER" PRE_MANIFEST="$WORK/pre-with-secret.yaml" \
        EXPECTED_IMAGE="$IMAGE" EXPECTED_TEMPLATE_SHA256="$SHA" WAIT_BUDGET_SECONDS=30 \
        bash "$script" 2>&1)
  rc=$?
  printf '\n=== %s (%s)\n' "$label" "$(basename "$script")"
  printf 'exit=%s\n' "$rc"
  printf 'kubectl calls: %s\n' "$(python3 - "$log" <<'PY'
import json, sys
labels = []
for line in open(sys.argv[1], encoding="utf-8"):
    rec = json.loads(line)
    argv = rec["argv"] if isinstance(rec, dict) else rec
    if "rollout" in argv and "undo" in argv:
        labels.append("undo")
    elif "apply" in argv:
        labels.append("apply")
    elif "rollout" in argv and "status" in argv:
        labels.append("status")
    elif "get" in argv:
        labels.append("get")
    elif "delete" in argv:
        labels.append("delete")
print(" -> ".join(labels) or "(none)")
PY
)"
  printf 'RESULT/failure line: %s\n' "$(printf '%s\n' "$out" | grep -oE 'RESULT=(PASS|FAIL) code=[0-9]+( reason=[a-z-]+)? secret=[a-z-]+' | tail -1 || true)"
  printf -- '--- output (last 6 lines) ---\n'
  printf '%s\n' "$out" | tail -6 | sed 's/^/    /'
  printf 'calls detail:\n'
  sed 's/^/    /' "$log"
}

echo "repo=$REPO"
echo "old=$OLD_SHA"
echo "fixture expectations: image=$IMAGE"
echo "                      template_sha256=$SHA"
echo "manifest references Secret/fulcio-registry-pull; read-back does NOT."
run_case "OLD procedure" "$WORK/rollback-old.sh"
run_case "FIXED procedure" "$NEW_SH"
