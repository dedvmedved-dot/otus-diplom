#!/bin/bash
# P8C #335 — read-only preflight run against the trusted context of this host.
#
# Scope of this runner: exactly the two operations the #334 decision admits —
#   * evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault/scripts/live_targeted_gets.sh
#   * .../scripts/preflight_prestate.py --pre-dir <r2> --package-dir <r2> --expect pre
# plus local, non-API reads (hostname, kubeconfig context/server, sha256sum, python version).
# No apply / patch / delete / rollout / exec / certificate issuance / signing / publish.
set -uo pipefail

EV=/tmp/p8c335pre/evidence/P8/20261201T203305Z-332-r2-ct-gate-scan-fault
export KUBECONFIG=/etc/kubernetes/admin.conf
OUT=${1:?usage: run_preflight.sh <out-dir>}
mkdir -p "$OUT"
RUN="$OUT/01-run-transcript.txt"

{
  echo "# P8C #335 read-only preflight — live transcript"
  echo "RUN_START_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "HOST=$(hostname)"
  echo "KERNEL=$(uname -r)"
  echo "EVIDENCE_DIR=$EV"
  echo "KUBECONFIG=$KUBECONFIG mode=$(stat -c '%a %U:%G' "$KUBECONFIG")"
  echo "CONTEXT_NAME=$(kubectl config view --minify -o jsonpath='{.contexts[0].name}' 2>&1)"
  echo "CONTEXT_CLUSTER=$(kubectl config view --minify -o jsonpath='{.contexts[0].context.cluster}' 2>&1)"
  echo "CONTEXT_USER=$(kubectl config view --minify -o jsonpath='{.contexts[0].context.user}' 2>&1)"
  echo "SERVER=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}' 2>&1)"
  echo "KUBECTL_CLIENT=$(kubectl version --client=true 2>&1 | tr '\n' ' ')"
  echo "PYTHON=$(python3 -VV 2>&1)"
  echo "PYAML=$(python3 -c 'import yaml; print(yaml.__version__)' 2>&1)"
  echo
  echo "--- inputs: sha256 as staged on this host (byte identity with the reviewed r2 package) ---"
  ( cd "$EV" && sha256sum \
      scripts/live_targeted_gets.sh \
      scripts/preflight_prestate.py \
      limited-ct-objects.yaml \
      limited-fulcio-patch.json \
      limited-fulcio-config-merge.json \
      fulcio-deployment.json \
      fulcio-config-cm.json \
      trust-anchors-cm.json )
  echo
  echo "######## 1/2  live_targeted_gets.sh ########"
  echo "## CMD: cd $EV && bash scripts/live_targeted_gets.sh"
  ( cd "$EV" && bash scripts/live_targeted_gets.sh ) 2>&1
  rc1=$?
  echo "RC_LIVE_TARGETED_GETS=$rc1"
  echo
  echo "######## 2/2  preflight_prestate.py --expect pre ########"
  echo "## CMD: cd $EV && python3 scripts/preflight_prestate.py --pre-dir $EV --package-dir $EV --expect pre --json-out $OUT/preflight-live.json"
  ( cd "$EV" && python3 scripts/preflight_prestate.py --pre-dir "$EV" --package-dir "$EV" --expect pre --json-out "$OUT/preflight-live.json" ) 2>&1
  rc2=$?
  echo "RC_PREFLIGHT=$rc2"
  echo
  echo "--- $OUT/preflight-live.json (verbatim) ---"
  cat "$OUT/preflight-live.json" 2>&1
  echo "--- end json ---"
  echo "SHA256_PREFLIGHT_JSON=$(sha256sum "$OUT/preflight-live.json" 2>&1 | awk '{print $1}')"
  echo
  echo "RUN_END_UTC=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if [ "$rc1" -eq 0 ] && [ "$rc2" -eq 0 ]; then
    echo "SUMMARY=both-commands-rc0"
  else
    echo "SUMMARY=nonzero-rc rc1=$rc1 rc2=$rc2"
  fi
} > "$RUN" 2>&1

cp "$RUN" /dev/stdout
exit 0
