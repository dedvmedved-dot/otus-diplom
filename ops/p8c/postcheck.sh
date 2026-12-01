#!/usr/bin/env bash
# postcheck.sh — read-only acceptance probe for the P8C cluster section (#341).
# Prints one line per criterion and exits non-zero if any hard criterion fails.
# Safe to run at any time: GETs, SELECTs and port-forwards only.
#
# usage: postcheck.sh [--json]
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib.sh"

rc=0
section() { echo; echo "## $*"; }
verdict() { local ok="$1" what="$2"; if [ "$ok" = 0 ]; then echo "PASS  $what"; else echo "FAIL  $what"; rc=1; fi; }

section "inventory: namespace portal objects"
"${K[@]}" -n "$NS" get deploy,rs,pod,svc,job,hpa,pdb,netpol -o wide 2>&1 | sed 's/^/   /'

section "CNPG (must stay 3/3; Cluster is never modified by this package)"
cnpg_state; verdict $? "CNPG 3/3 with 2 streaming standbys"
echo "   operator PDBs:"; "${K[@]}" -n "$NS" get pdb -o wide 2>&1 | sed 's/^/     /'

section "portal image identity (must be a registry digest, not docker.io/local/*)"
img=$("${K[@]}" -n "$NS" get deploy portal -o jsonpath='{.spec.template.spec.containers[?(@.name=="portal")].image}')
pull=$("${K[@]}" -n "$NS" get deploy portal -o jsonpath='{.spec.template.spec.containers[?(@.name=="portal")].imagePullPolicy}')
sel=$("${K[@]}" -n "$NS" get deploy portal -o jsonpath='{.spec.template.spec.nodeSelector}')
echo "   image=$img"
echo "   pullPolicy=$pull nodeSelector=${sel:-<none>}"
case "$img" in
  *@sha256:*) echo "   digest pinned: yes"; verdict 0 "image pinned by digest" ;;
  *) echo "   digest pinned: NO (mutable tag)"; verdict 1 "image pinned by digest" ;;
esac
[ "$pull" = "Never" ] && { echo "   imagePullPolicy=Never (local-only image)"; verdict 1 "imagePullPolicy is not Never"; } || verdict 0 "imagePullPolicy not Never"
[ -n "$sel" ] && { echo "   nodeSelector still pins the pod to one node"; verdict 1 "no single-node pin"; } || verdict 0 "no single-node pin"

section "portal health (mgmt 8081 and API through the Service)"
portal_probe postcheck; verdict $? "mgmt /startupz /readyz /livez = 200"
api_probe

section "NetworkPolicy baseline (DEP-01 S1..S3 + optional addendum)"
for n in p8c-cnpg-existing-flows baseline-default-deny-all baseline-allow-dns-egress p8c-portal-flows p8c-migrator-flows; do
  if exists networkpolicy "$n"; then echo "   present: $n uid=$(uid_of networkpolicy "$n")"; else echo "   absent : $n"; fi
done
if exists networkpolicy p8c-portal-tunnel-ingress; then
  echo "   present: p8c-portal-tunnel-ingress (temporary addendum; must be removed when S4/Gateway lands)"
fi

section "SCL-01 HPA / SCL-02 PDB"
if exists hpa portal; then
  "${K[@]}" -n "$NS" get hpa portal -o wide | sed 's/^/   /'; verdict 0 "HPA portal present"
else
  echo "   HPA portal absent"; verdict 1 "HPA portal present"
fi
if exists pdb portal; then
  "${K[@]}" -n "$NS" get pdb portal -o wide | sed 's/^/   /'; verdict 0 "PDB portal present"
else
  echo "   PDB portal absent"; verdict 1 "PDB portal present"
fi

echo; [ "$rc" = 0 ] && echo "POSTCHECK=PASS" || echo "POSTCHECK=FAIL"
exit $rc