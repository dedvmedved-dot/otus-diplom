#!/bin/bash
# P8C #324 step 3 — READ-ONLY: rekor/trust queries on the correct service ports,
# looking for an ALREADY AVAILABLE leaf certificate (to test SCT/SAN on facts).
set -uo pipefail
KC="kubectl --kubeconfig /etc/kubernetes/admin.conf"
TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "# rekor/trust read-only queries — $TS"
echo
echo "##### rekor: log info #####"
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:80/proxy/api/v1/log" 2>&1 | head -c 500; echo
echo
echo "##### rekor: log info (alternate path) #####"
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:80/proxy/api/v1/log/entries?logIndex=0" 2>&1 | head -c 500; echo
echo
echo "##### rekor: index/entries count heuristic #####"
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:80/proxy/api/v1/index/retrieve" -X POST -d '{"hash":"sha256:0000000000000000000000000000000000000000000000000000000000000000"}' 2>&1 | head -c 300; echo
echo
echo "##### trust: TUF root #####"
$KC get --raw "/api/v1/namespaces/sigstore/services/trust:80/proxy/root.json" 2>&1 | head -c 400; echo
echo
echo "##### trust: targets listing (does it ship a ctlog anchor?) #####"
for p in targets/ targets.json 1.root.json; do
  echo "-- /$p"; $KC get --raw "/api/v1/namespaces/sigstore/services/trust:80/proxy/$p" 2>&1 | head -c 300; echo
done
echo
echo "##### Fulcio liveness/readiness through apiserver proxy (read-only GET) #####"
$KC get --raw "/api/v1/namespaces/sigstore/services/fulcio:80/proxy/healthz" 2>&1 | head -c 200; echo
echo
echo "# end — $TS"
