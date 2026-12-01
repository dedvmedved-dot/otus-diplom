#!/bin/bash
# Read-only JSON dump for P8C #320. Deployments / ConfigMaps only — no Secret.
set -u
K="kubectl --kubeconfig=/etc/kubernetes/admin.conf"
O=/tmp/p8c320
rm -rf "$O"; mkdir -p "$O"
$K config current-context > "$O/context.txt" 2>&1
$K -n sigstore get deploy fulcio -o json   > "$O/deploy-fulcio.json" 2>&1; echo "fulcio rc=$?" >> "$O/rc.txt"
$K -n sigstore get deploy rekor  -o json   > "$O/deploy-rekor.json" 2>&1;  echo "rekor rc=$?"  >> "$O/rc.txt"
$K -n sigstore get cm fulcio-config -o json > "$O/cm-fulcio-config.json" 2>&1
$K -n sigstore get cm trust-anchors -o json > "$O/cm-trust-anchors.json" 2>&1
$K -n sigstore get pods -o json            > "$O/pods-sigstore.json" 2>&1
$K get deploy,sts -A -o json               > "$O/workloads-all-ns.json" 2>&1
$K -n sigstore get svc -o json             > "$O/svc-sigstore.json" 2>&1
$K get ns -o json                          > "$O/ns.json" 2>&1
echo done
