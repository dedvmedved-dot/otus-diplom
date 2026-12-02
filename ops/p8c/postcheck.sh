#!/usr/bin/env bash
# postcheck.sh — read-only acceptance probe for the P8C cluster section (#341).
# One line per criterion; EVERY criterion below is hard: any failure sets rc=1.
# (Previously netpol absence and the API probe were printed but did not affect rc.)
# Safe at any time: GETs, SELECTs, port-forwards only. Credentials are read from
# the environment/file and never printed.
#
# criteria
#   1  image: Deployment on a registry digest, no `Never`, no single-node pin,
#      and every Ready pod's imageID carries the same ref@digest
#   2  mgmt:  /startupz /readyz /livez = 200
#   3  api:   unauthenticated call through the Service is refused (401/403)
#   4  pub:   authorized 200 on /api/v1/health through the real publication path
#   5  pub:   anonymous call through the publication path is refused (401/403)
#   6  netpol: DEP-01 S1..S3 present (+ addendum if the tunnel is still used)
#   7  dns:   allow-dns + portal flows open kube-dns:53 UDP+TCP (structural)
#   8  db:    a live PostgreSQL backend whose client_addr is a portal pod IP
#   9  migrator: Job Complete + log line + schema ledger version/checksum
#  10  cnpg:  3/3 healthy, 2 streaming standbys, operator PDBs untouched
#  11  scl:   HPA portal + PDB portal present, no policy/HPA in any other namespace
#
# usage: postcheck.sh [--since <RFC3339-UTC>]
#   --since  require a portal→DB backend opened after this instant (proves the
#            post-policy path, including DNS, not just an old pooled connection)
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
. "$HERE/lib.sh"

SINCE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --since) SINCE="${2:?}"; shift 2 ;;
    -h|--help) sed -n '2,28p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done

rc=0
section() { echo; echo "## $*"; }
verdict() { local st="$1" what="$2"; if [ "$st" = 0 ]; then echo "PASS  $what"; else echo "FAIL  $what"; rc=1; fi; }

section "1 inventory: namespace portal"
k -n "$NS" get deploy,rs,pod,svc,job,hpa,pdb,netpol -o wide 2>&1 | sed 's/^/   /'

section "2 image identity (registry digest, not a local import)"
img=$(k_field deploy portal '{.spec.template.spec.containers[?(@.name=="portal")].image}')
pull=$(k_field deploy portal '{.spec.template.spec.containers[?(@.name=="portal")].imagePullPolicy}')
sel=$(k_field deploy portal '{.spec.template.spec.nodeSelector}')
echo "   image=$img"
echo "   pullPolicy=$pull nodeSelector=${sel:-<none>}"
case "${img:-}" in
  *@sha256:*) echo "   digest pinned: yes"; verdict 0 "Deployment image pinned by digest" ;;
  *) echo "   digest pinned: NO"; verdict 1 "Deployment image pinned by digest" ;;
esac
case "${img:-}" in
  docker.io/local/*|*/local/*) verdict 1 "image is not a local-only build" ;;
  *) verdict 0 "image is not a local-only build" ;;
esac
[ "$pull" = Never ] && verdict 1 "imagePullPolicy is not Never" || verdict 0 "imagePullPolicy is not Never"
[ -n "${sel:-}" ] && verdict 1 "no single-node pin" || verdict 0 "no single-node pin"
lock_ref=$(awk '/^image:/{f=1} f&&/^  registry:/{gsub(/[" ]/,"",$2); print $2; exit}' "$REPO_ROOT/portal/versions.lock")
lock_dig=$(awk '/^image:/{f=1} f&&/^  digest:/{sub(/#.*/,""); gsub(/[" ]/,"",$2); print $2; exit}' "$REPO_ROOT/portal/versions.lock")
split_registry_ref "${lock_ref:-}"; ref_path="$REG_REF_PATH"
expected_ref=$(full_image_ref_from_lock "${lock_ref:-}" "${lock_dig:-}")
echo "   versions.lock: ref=${lock_ref:-<none>} path=${ref_path:-<none>} digest=${lock_dig:-<none>}"
echo "   expected full reference: ${expected_ref}"
pods_ok=0; pods_bad=0; ready_seen=0
# A selector that cannot be read is its own FAIL: enumerating nothing because the
# selector was empty is not "no pods to check" (#341 review 3).
pods_raw=$(ready_pod_imageids); sel_rc=$?
[ "$sel_rc" = 0 ] || echo "   cannot enumerate pods by the deployment selector (rc=$sel_rc)"
verdict "$sel_rc" "Deployment selector read from the live Deployment"
while IFS=$'\t' read -r pod ready cstats; do
  [ -n "${pod:-}" ] || continue
  [ "${ready:-}" = True ] || continue
  ready_seen=$((ready_seen + 1))
  iid=$(printf '%s' "$cstats" | tr ' ' '\n' | awk -F= '$1=="portal"{sub(/^portal=/,""); print}' | tail -1)
  echo "   ready-pod $pod imageID=${iid:-<none>}"
  if image_ref_eq "${iid:-}" "$expected_ref"; then pods_ok=$((pods_ok + 1)); else pods_bad=$((pods_bad + 1)); fi
done <<<"$pods_raw"
[ "$ready_seen" -ge 1 ] && [ "$pods_bad" = 0 ] \
  && verdict 0 "all $pods_ok ready pod(s) run ${expected_ref}" \
  || verdict 1 "ready pod imageID matches the locked digest (ok=$pods_ok bad=$pods_bad seen=$ready_seen)"

section "3 portal health (mgmt 8081)"
mgmt_probe postcheck; verdict $? "mgmt /startupz /readyz /livez = 200"

section "4 API surface"
api_unauth_is_closed; verdict $? "unauthenticated API through the Service is refused"
pub_authorized_ok;    verdict $? "authorized 200 through the publication path"
pub_anon_is_closed;   verdict $? "anonymous access through the publication path is refused"

section "5 NetworkPolicy baseline (DEP-01 S1..S3 + optional addendum)"
for n in p8c-cnpg-existing-flows baseline-default-deny-all baseline-allow-dns-egress p8c-portal-flows p8c-migrator-flows; do
  if k_exists networkpolicy "$n"; then echo "   present: $n uid=$(k_uid networkpolicy "$n")"; else echo "   ABSENT : $n"; fi
done
miss=0
for n in p8c-cnpg-existing-flows baseline-default-deny-all baseline-allow-dns-egress p8c-portal-flows p8c-migrator-flows; do
  k_exists networkpolicy "$n" || miss=$((miss + 1))
done
verdict "$miss" "all five DEP-01 policies present (missing=$miss)"
if k_exists networkpolicy p8c-portal-tunnel-ingress; then
  echo "   present: p8c-portal-tunnel-ingress (temporary addendum; remove when S4/Gateway lands)"
fi

section "6 DNS egress (LIVE objects, not the files in Git)"
# The manifest in Git being correct proves nothing about the object in the
# cluster; a read failure is a FAIL, never "no data, therefore fine".
dns_live_assert baseline-allow-dns-egress; d1=$?
dns_live_assert p8c-portal-flows;           d2=$?
verdict $((d1 + d2)) "LIVE kube-dns:53 UDP+TCP allowed for portal and namespace baseline"

section "7 portal -> PostgreSQL (server-side)"
if [ -n "$SINCE" ]; then db_connection_proof "$SINCE"; else db_connection_proof; fi
verdict $? "live backend from a portal pod (portal->5432 proven)"

section "8 migrator (Job + ledger)"
job_state=$(k -n "$NS" get job portal-migrate-0001 -o jsonpath='{.status.succeeded}' 2>/dev/null)
echo "   job portal-migrate-0001 succeeded=${job_state:-<none>}"
k -n "$NS" logs job/portal-migrate-0001 --tail=5 2>&1 | sed 's/^/   /'
ledger=$(migrator_ledger | head -1)
echo "   ledger version|checksum|source_revision = ${ledger:-<none>}"
mig_ok=0
[ "${job_state:-0}" -ge 1 ] 2>/dev/null || mig_ok=1
case "$ledger" in 1\|*) : ;; *) mig_ok=1 ;; esac
verdict "$mig_ok" "migrator Job complete and ledger version 1 present"

section "9 CNPG (Cluster is never modified by this package)"
cnpg_state; verdict $? "CNPG 3/3 healthy with 2 streaming standbys"
echo "   operator PDBs:"
k -n "$NS" get pdb -o wide 2>&1 | sed 's/^/     /'
pdb_ok=0
for p in portal-db portal-db-primary; do k_exists pdb "$p" || pdb_ok=1; done
verdict "$pdb_ok" "operator PDBs portal-db and portal-db-primary still present"

section "10 SCL-01 HPA / SCL-02 PDB"
if k_exists hpa portal; then
  k -n "$NS" get hpa portal -o wide | sed 's/^/   /'; verdict 0 "HPA portal present"
else
  echo "   HPA portal absent"; verdict 1 "HPA portal present"
fi
if k_exists pdb portal; then
  k -n "$NS" get pdb portal -o wide | sed 's/^/   /'; verdict 0 "PDB portal present"
else
  echo "   PDB portal absent"; verdict 1 "PDB portal present"
fi
# No foreign namespace is touched: none of our NetworkPolicy/HPA/PDB objects may
# exist outside ns portal. PDB is included (it was skipped), and a refused
# cluster-wide LIST is a FAIL instead of being read as an empty result.
foreign_objects; verdict $? "no DEP-01/SCL object outside ns portal (netpol+hpa+pdb, LIST errors fail)"

echo; [ "$rc" = 0 ] && echo "POSTCHECK=PASS" || echo "POSTCHECK=FAIL"
exit $rc