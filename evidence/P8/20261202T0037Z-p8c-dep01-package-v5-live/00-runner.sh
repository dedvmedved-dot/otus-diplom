#!/usr/bin/env bash
# Independent, READ-ONLY re-verification of the #341 package at review-3 head
# (1861211 code / 01df112 evidence). Runs on node-01 against the real API server.
# Nothing is created, patched or deleted; the only write-shaped call is
# `kubectl create --dry-run=server`, which the API server answers without
# persisting. TWO consecutive dry runs share one STATE_DIR on purpose: they must
# reserve TWO different journal files (per-run journal, O_EXCL).
set -uo pipefail
export KUBECONFIG=/etc/kubernetes/admin.conf
cd /root/p8c-verify || exit 1
OUT=${1:?usage: run-verify.sh <outdir>}
STATE=/tmp/p8c-state-verify-v5
rm -rf "$STATE"; mkdir -p "$STATE" "$OUT"

snap() { # snap <file>
  {
    echo "## snapshot (object state; wall-clock time recorded in the header of 61/65)"
    echo
    echo "### objects in ns portal"
    kubectl -n portal get netpol,hpa,pdb,pods,deploy -o wide 2>&1
    echo
    echo "### our object names anywhere in the cluster"
    kubectl get netpol -A -o name 2>&1 | grep -E 'p8c-|baseline-' || echo '<none>'
    kubectl get hpa,pdb -A -o name 2>&1 | grep -E '/portal($|-db)' || echo '<none>'
    echo
    echo "### uid / resourceVersion / generation of the objects this package would touch"
    kubectl -n portal get deploy/portal -o jsonpath='deploy/portal uid={.metadata.uid} rv={.metadata.resourceVersion} gen={.metadata.generation}{"\n"}' 2>&1
    for p in $(kubectl -n portal get pods -o name 2>/dev/null); do
      kubectl -n portal get "$p" -o jsonpath="$p uid={.metadata.uid} rv={.metadata.resourceVersion}{'\n'}" 2>&1
    done
    for o in $(kubectl -n portal get netpol,hpa,pdb -o name 2>/dev/null); do
      kubectl -n portal get "$o" -o jsonpath="$o uid={.metadata.uid} rv={.metadata.resourceVersion}{'\n'}" 2>&1
    done
    for o in $(kubectl get pdb -A -o name 2>/dev/null | grep portal-db); do
      kubectl -n portal get "$o" -o jsonpath="$o uid={.metadata.uid} rv={.metadata.resourceVersion} expectedPods={.status.expectedPods}{'\n'}" 2>&1
    done
    echo
    echo "### counts"
    echo "netpol=$(kubectl -n portal get netpol --no-headers 2>/dev/null | wc -l)"
    echo "hpa=$(kubectl -n portal get hpa --no-headers 2>/dev/null | wc -l)"
    echo "pdb=$(kubectl -n portal get pdb --no-headers 2>/dev/null | wc -l)"
  } >"$OUT/$1"
}

echo "## run $(date -u +%Y-%m-%dT%H:%M:%SZ) on $(hostname); package head ${PKG_SHA:-unknown}" >"$OUT/61-live-dryrun-unique-journal.txt"
snap 60-before-snapshot.txt

for n in 1 2; do
  echo "" >>"$OUT/61-live-dryrun-unique-journal.txt"
  echo "### dry run #$n (STATE_DIR=$STATE)" >>"$OUT/61-live-dryrun-unique-journal.txt"
  STATE_DIR="$STATE" bash ops/p8c/dep01-apply.sh --dry-run --keep-tunnel --migrator-probe --scl \
    >>"$OUT/61-live-dryrun-unique-journal.txt" 2>&1
  echo "dry_run_${n}_rc=$?" >>"$OUT/61-live-dryrun-unique-journal.txt"
done

snap 62-after-snapshot.txt
diff -u "$OUT/60-before-snapshot.txt" "$OUT/62-after-snapshot.txt" >"$OUT/63-diff-before-after.txt" 2>&1
diff_rc=$?
echo "diff_rc=$diff_rc (0 = the dry runs changed nothing: same objects, uids and resourceVersions)" >>"$OUT/63-diff-before-after.txt"

{
  echo "### journal files reserved under $STATE (two dry runs -> two files, O_EXCL)"
  for f in "$STATE"/journal-*.tsv; do
    [ -e "$f" ] || { echo "<none>"; continue; }
    printf '%s rows=%s\n' "$(basename "$f")" "$(wc -l <"$f")"
  done
  echo
  echo "### second dry run must not resurrect the first journal: any shared name?"
  ls -1 "$STATE"/journal-*.tsv 2>/dev/null | wc -l
  echo
  echo "### deploy_selector on the live Deployment (go-template, rc propagated)"
  ( set -uo pipefail; export P8C_TEST_LIB=''; . ops/p8c/lib.sh
    sel=$(deploy_selector); rc=$?; echo "deploy_selector_rc=$rc selector=$sel" )
  echo
  echo "### the pod query recreate/switch perform AFTER the rc check"
  ( set -uo pipefail; export P8C_TEST_LIB=''; . ops/p8c/lib.sh
    sel=$(deploy_selector) || { echo "selector refused"; exit 1; }
    kubectl -n portal get pods -l "$sel" -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.status.phase}{"\t"}{.status.containerStatuses[0].imageID}{"\n"}{end}' )
  echo
  echo "### DNS structural assertion: manifest in Git (expected rc=0)"
  ( set -uo pipefail; export P8C_TEST_LIB=''; . ops/p8c/lib.sh
    dns_egress_assert portal/manifests/networkpolicy.yaml baseline-allow-dns-egress; echo "file_assert_rc=$?" )
  echo
  echo "### DNS structural assertion on the LIVE object (expected rc=1: policy not applied yet)"
  ( set -uo pipefail; export P8C_TEST_LIB=''; . ops/p8c/lib.sh
    dns_live_assert baseline-allow-dns-egress; echo "live_assert_rc=$?" )
  echo
  echo "### negative control on a real-world-shaped wrong document (5353/UDP + 5353/TCP)"
  ( set -uo pipefail; export P8C_TEST_LIB=''; . ops/p8c/lib.sh
    bad='apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: baseline-allow-dns-egress
  namespace: portal
spec:
  podSelector: {}
  policyTypes: [Egress]
  egress:
  - to:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: kube-system
      podSelector:
        matchLabels:
          k8s-app: kube-dns
    ports:
    - port: 5353
      protocol: UDP
    - port: 5353
      protocol: TCP
'
    dns_shape_assert "$bad" negative-5353; echo "negative_5353_rc=$? (1 expected)" )
} >"$OUT/65-live-selector-journal-dns-facts.txt" 2>&1

bash ops/p8c/postcheck.sh >"$OUT/64-live-postcheck-baseline.txt" 2>&1
echo "postcheck_rc=$?" >>"$OUT/64-live-postcheck-baseline.txt"

echo "== files"
ls -la "$OUT"
