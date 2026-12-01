#!/usr/bin/env bash
# Offline scenario matrix for the FIXED #307 rollback procedure: argv
# validation (review item 4), budget/grace accounting and Secret state after a
# DELETE (review item 3), digest requirement (review item 2) and the
# manifest/expectation contradiction gate (review item 1).
#
# No cluster, no mutations: KUBECTL is harness/stub-kubectl.py.
# Usage: bash evidence/P8/20261201T0430Z-307-fulcio-rollback-safe-r2/harness/scenario-matrix.sh
set -u
export LC_ALL=C

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=${REPO:-$(cd "$HERE/../../../.." && pwd)}
SH="$REPO/ops/fulcio/rollback.sh"
HELPER="$REPO/ops/fulcio/fulcio_rollback_state.py"
FIXTURE="$REPO/tests/fulcio/fixtures/fulcio-deploy-pre-304.yaml"
WORK=$(mktemp -d /tmp/307-matrix-XXXXXX)
trap 'rm -rf "$WORK"' EXIT

EXP=$(python3 "$HELPER" expected --manifest "$FIXTURE")
IMAGE=$(printf '%s\n' "$EXP" | sed -n 's/^EXPECTED_IMAGE=//p')
SHA=$(printf '%s\n' "$EXP" | sed -n 's/^EXPECTED_TEMPLATE_SHA256=//p')
TAG_ONLY=ghcr.io/sigstore/fulcio:v1.10.2
NEW_304=git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168

python3 - "$FIXTURE" "$WORK/live.json" "$WORK/live-tagonly.json" "$TAG_ONLY" <<'PY'
import json, sys, yaml
fixture, out_ok, out_tag, tag = sys.argv[1:5]
tmpl = yaml.safe_load(open(fixture, encoding="utf-8"))["spec"]["template"]


def dump(path, image=None):
    t = json.loads(json.dumps(tmpl))
    if image:
        for c in t["spec"]["containers"]:
            if c.get("name") == "fulcio":
                c["image"] = image
    live = {"apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": "fulcio", "namespace": "sigstore"},
            "spec": {"template": t}}
    open(path, "w", encoding="utf-8").write(json.dumps(live))


dump(out_ok)
dump(out_tag, tag)
PY

# the same pre-mutation manifest, but already referencing the pull Secret
python3 - "$FIXTURE" "$WORK/pre-with-secret.yaml" <<'PY'
import sys, yaml
doc = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
doc["spec"]["template"]["spec"]["imagePullSecrets"] = [{"name": "fulcio-registry-pull"}]
open(sys.argv[2], "w", encoding="utf-8").write(yaml.safe_dump(doc, sort_keys=False))
PY

LIVE=$(cat "$WORK/live.json")
TAG_LIVE=$(cat "$WORK/live-tagonly.json")
ZEROS=$(printf '0%.0s' $(seq 64))
chmod 755 "$HERE/stub-kubectl.py"

labels() {
  python3 - "$1" <<'PY'
import json, sys
out = []
for line in open(sys.argv[1], encoding="utf-8"):
    argv = json.loads(line)["argv"]
    if "rollout" in argv and "undo" in argv:
        out.append("undo")
    elif "apply" in argv:
        out.append("apply")
    elif "rollout" in argv and "status" in argv:
        out.append("status")
    elif "get" in argv:
        out.append("get")
    elif "delete" in argv:
        out.append("delete")
print(" -> ".join(out) or "(none)")
PY
}

# case_run NAME EXPECTED_RC CONFIG PRE_MANIFEST BUDGET [argv...]
case_run() {
  local name=$1 expected=$2 cfg=$3 pre=$4 budget=$5
  shift 5
  local log="$WORK/calls.log"
  : > "$log"
  printf '%s' "$cfg" > "$WORK/cfg.json"
  local out rc result calls verdict
  out=$(STUB_CONFIG="$WORK/cfg.json" STUB_LOG="$log" KUBECTL="$HERE/stub-kubectl.py" \
        HELPER="$HELPER" PRE_MANIFEST="$pre" \
        EXPECTED_IMAGE="$IMAGE" EXPECTED_TEMPLATE_SHA256="$SHA" \
        WAIT_BUDGET_SECONDS="$budget" bash "$SH" "$@" 2>&1)
  rc=$?
  result=$(printf '%s\n' "$out" | grep -oE 'RESULT=(PASS|FAIL) code=[0-9]+( reason=[a-z-]+)? secret=[a-z-]+' | tail -1)
  [ -n "$result" ] || result="(no RESULT line)"
  calls=$(labels "$log")
  verdict=DIFFERS
  [ "$rc" = "$expected" ] && verdict=AS_EXPECTED
  printf '%-48s rc=%-3s exp=%-3s %-11s %s\n' "$name" "$rc" "$expected" "$verdict" "$result"
  printf '%-48s kubectl: %s\n' "" "$calls"
}

echo "repo=$REPO"
echo "procedure=$SH"
echo "plain manifest=$FIXTURE (no imagePullSecrets)"
echo "secret-owning manifest=$WORK/pre-with-secret.yaml (references fulcio-registry-pull)"
echo "expected image=$IMAGE"
echo "expected template_sha256=$SHA"
echo
echo "-- review item 4: argv validation (every refusal: 17 + RESULT, zero kubectl)"
case_run "missing value: --budget"                    17 "{\"deployment\":$LIVE}" "$FIXTURE" 30 --budget
case_run "missing value: --expected-pull-secrets"      17 "{\"deployment\":$LIVE}" "$FIXTURE" 30 --expected-pull-secrets
case_run "non-numeric --budget abc"                    17 "{\"deployment\":$LIVE}" "$FIXTURE" 30 --budget abc
case_run "budget above the hard cap (120)"             17 "{\"deployment\":$LIVE}" "$FIXTURE" 30 --budget 120
case_run "unknown argument"                            17 "{\"deployment\":$LIVE}" "$FIXTURE" 30 --nope
echo
echo "-- budget accounting: the 2 s kill grace is charged INSIDE the deadline"
case_run "budget=2: no room for the grace, no call"    12 "{\"deployment\":$LIVE}" "$FIXTURE" 2
case_run "budget=6, get consumes its whole slice"      12 "{\"get_sleep\":\"sliced\",\"deployment\":$LIVE}" "$FIXTURE" 6
echo
echo "-- review item 3: Secret state after a DELETE that was actually sent"
case_run "delete rc=1 (unconfirmed)"                   20 "{\"delete_rc\":1,\"deployment\":$LIVE}" "$FIXTURE" 8
case_run "delete times out mid-flight"                 12 "{\"delete_sleep\":12,\"deployment\":$LIVE}" "$FIXTURE" 8
echo
echo "-- review item 2: a tag-only image never authorises cleanup"
case_run "tag-only on both sides"                      13 "{\"deployment\":$TAG_LIVE}" "" 30 --expected-image "$TAG_ONLY" --expected-template-sha256 "$SHA"
echo
echo "-- review item 1: the manifest is the source of truth"
case_run "manifest owns the Secret (image/sha given)"  17 "{\"deployment\":$LIVE}" "$WORK/pre-with-secret.yaml" 30
case_run "explicit image contradicts the manifest"     17 "{\"deployment\":$LIVE}" "$FIXTURE" 30 --expected-image "$NEW_304"
case_run "explicit template sha contradicts manifest"  17 "{\"deployment\":$LIVE}" "$FIXTURE" 30 --expected-template-sha256 "$ZEROS"
echo
echo "-- positive control: an honest run still restores, verifies and cleans up"
case_run "digest matches, no contradiction"             0 "{\"deployment\":$LIVE}" "$FIXTURE" 30
