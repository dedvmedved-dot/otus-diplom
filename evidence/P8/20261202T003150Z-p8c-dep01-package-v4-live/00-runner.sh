#!/usr/bin/env bash
# Live, READ-ONLY re-verification of the #341 package at the review-3 head.
# Runs on node-01 against the real API server. No object is created, patched or
# deleted: the only "mutation" attempted is `kubectl create --dry-run=server`.
set -uo pipefail
export KUBECONFIG=/etc/kubernetes/admin.conf
cd /root/p8c-verify || exit 1
OUT=${1:?usage: run-verify.sh <outdir>}
STATE=/tmp/p8c-state-verify
rm -rf "$STATE"; mkdir -p "$STATE" "$OUT"

snap() { # snap <file>
  {
    echo "## snapshot (object state; the wall-clock time is recorded in 61/65)"
    echo
    echo "### objects in ns portal"
    kubectl -n portal get netpol,hpa,pdb,pods,deploy -o wide 2>&1
    echo
    echo "### our object names anywhere in the cluster"
    kubectl get netpol -A -o name 2>&1 | grep -E 'p8c-|baseline-' || echo '<none>'
    kubectl get hpa,pdb -A -o name 2>&1 | grep -E '/portal($|-db)' || echo '<none>'
    echo
    echo "### resourceVersions / uids of the objects this package would touch"
    for o in deploy/portal; do
      kubectl -n portal get "$o" -o jsonpath='{range .metadata}{'"$o"' uid={.uid} rv={.resourceVersion} gen={.generation}{"\n"}{end}' 2>&1
    done
    for p in $(kubectl -n portal get pods -o name 2>/dev/null); do
      kubectl -n portal get "$p" -o jsonpath="$p uid={.metadata.uid} rv={.metadata.resourceVersion}{'\n'}" 2>&1
    done
    for o in $(kubectl -n portal get netpol,hpa,pdb -o name 2>/dev/null); do
      kubectl -n portal get "$o" -o jsonpath="$o uid={.metadata.uid} rv={.metadata.resourceVersion}{'\n'}" 2>&1
    done
    echo
    echo "### counts"
    echo "netpol=$(kubectl -n portal get netpol --no-headers 2>/dev/null | wc -l)"
    echo "hpa=$(kubectl -n portal get hpa --no-headers 2>/dev/null | wc -l)"
    echo "pdb=$(kubectl -n portal get pdb --no-headers 2>/dev/null | wc -l)"
  } >"$OUT/$1"
}

snap 60-before-snapshot.txt

echo "### dry run with a per-run journal" >"$OUT/61-live-dryrun-unique-journal.txt"
STATE_DIR="$STATE" bash ops/p8c/dep01-apply.sh --dry-run --keep-tunnel --migrator-probe --scl \
  >>"$OUT/61-live-dryrun-unique-journal.txt" 2>&1
echo "dry_run_rc=$?" >>"$OUT/61-live-dryrun-unique-journal.txt"

snap 62-after-snapshot.txt
diff -u "$OUT/60-before-snapshot.txt" "$OUT/62-after-snapshot.txt" >"$OUT/63-diff-before-after.txt" 2>&1
diff_rc=$?
{
  echo "diff_rc=$diff_rc (0 = the dry run changed nothing: same objects, uids and resourceVersions)"
} >>"$OUT/63-diff-before-after.txt"

{
  echo "### journal files reserved under $STATE"
  for f in "$STATE"/journal-*.tsv; do
    [ -e "$f" ] || { echo "<none>"; continue; }
    printf '%s rows=%s\n' "$(basename "$f")" "$(wc -l <"$f")"
  done
  ls -la "$STATE"
  echo
  echo "### deploy_selector on the live Deployment (go-template, no jsonpath)"
  ( set -uo pipefail; P8C_TEST_LIB=''; . ops/p8c/lib.sh
    sel=$(deploy_selector); echo "deploy_selector_rc=$? selector=$sel" )
  echo
  echo "### the pod query that recreate/switch now perform after the rc check"
  ( set -uo pipefail; P8C_TEST_LIB=''; . ops/p8c/lib.sh
    sel=$(deploy_selector) || { echo "selector refused"; exit 1; }
    kubectl -n portal get pods -l "$sel" -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.status.phase}{"\t"}{.status.containerStatuses[0].imageID}{"\n"}{end}' )
  echo
  echo "### DNS structural assertion on the LIVE baseline (no policy exists yet)"
  ( set -uo pipefail; P8C_TEST_LIB=''; . ops/p8c/lib.sh
    dns_egress_assert portal/manifests/networkpolicy.yaml baseline-allow-dns-egress; echo "file_assert_rc=$?"
    dns_live_assert baseline-allow-dns-egress; echo "live_assert_rc=$? (1 expected: policy not applied yet)" )
} >"$OUT/65-live-selector-journal-dns-facts.txt" 2>&1

bash ops/p8c/postcheck.sh >"$OUT/64-live-postcheck-baseline.txt" 2>&1
echo "postcheck_rc=$?" >>"$OUT/64-live-postcheck-baseline.txt"

echo "== files"
ls -la "$OUT"
