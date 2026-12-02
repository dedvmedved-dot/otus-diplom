#!/usr/bin/env bash
# live-inventory.sh — READ-ONLY inventory of the #341 cluster surface (ns portal).
#
# Only `kubectl get/describe/logs` + `curl` probes run here: no create/patch/
# delete/apply, no Secret is read, nothing outside namespace `portal` is
# inspected except the cluster-scoped facts listed in the task (nodes, versions,
# HPA/PDB/NetworkPolicy presence cluster-wide, CNPG status, operator PDBs).
#
# usage: live-inventory.sh <out-dir>
# env:   KUBECONFIG (default /etc/kubernetes/admin.conf), KUBECTL_BIN, NS,
#        FORGEJO_REGISTRY_HOST, FORGEJO_TOKEN (registry GET only), PORTAL_PUBLIC_URL
set -uo pipefail
OUT="${1:?usage: live-inventory.sh <out-dir>}"
mkdir -p "$OUT" || { echo "cannot create $OUT" >&2; exit 1; }
: "${KUBECONFIG:=/etc/kubernetes/admin.conf}"; export KUBECONFIG
K="${KUBECTL_BIN:-kubectl} --request-timeout=25s"
NS="${NS:-portal}"
REG_HOST="${FORGEJO_REGISTRY_HOST:-git.aiopslab.online}"
PUB="${PORTAL_PUBLIC_URL:-https://chaos.jms-learnops.ru}"

hdr() { printf '%s\n' "--- $1 ---" "--- captured $(date -u +%Y-%m-%dT%H:%M:%SZ) host=$(hostname) ns=$NS ---"; }
run() { local f="$1"; shift; hdr "$f" >"$OUT/$f"; "$@" >>"$OUT/$f" 2>&1; printf '%s\n' "rc=$?" >>"$OUT/$f"; }

# ── cluster-scoped facts ───────────────────────────────────────────────────
run 01-node.txt         bash -c "$K version; echo; $K get nodes -o wide"
run 02-ns-objects.txt   bash -c "$K -n $NS get deploy,rs,pod,svc,job,hpa,pdb,netpol,cm,secret,sa -o wide; echo; $K -n $NS get events --sort-by=.lastTimestamp | tail -20"
run 03-deploy.yaml      bash -c "$K -n $NS get deploy portal -o yaml"
run 04-pods-imageid.txt bash -c "$K -n $NS get pods -l app.kubernetes.io/name=pak-portal -o jsonpath='{range .items[*]}{.metadata.name}{\"\\t\"}{.status.conditions[?(@.type==\"Ready\")].status}{\"\\t\"}{.status.podIP}{\"\\t\"}{range .status.containerStatuses[*]}{.name}{\"=\"}{.imageID}{\" \"}{end}{\"\\n\"}{end}'; echo; $K -n $NS get pods -o wide"
run 05-svc-endpoints.txt bash -c "$K -n $NS get svc,endpoints,endpointslices -o wide"
run 06-netpol-hpa-pdb.txt bash -c "echo '## netpol in ns:'; $K -n $NS get netpol -o wide; echo; echo '## netpol cluster-wide (names only):'; $K get netpol -A --no-headers; echo; echo '## hpa cluster-wide:'; $K get hpa -A --no-headers; echo; echo '## pdb ns:'; $K -n $NS get pdb -o wide; echo; echo '## pdb uids:'; for p in \$($K -n $NS get pdb -o name); do printf '%s uid=%s\n' \"\$p\" \"\$($K -n $NS get \$p -o jsonpath='{.metadata.uid}')\"; done"
run 07-cnpg.txt         bash -c "$K -n $NS get cluster.postgresql.cnpg.io -o wide; echo; $K -n $NS get cluster portal-db -o jsonpath='{.spec.instances}{\" instances, enablePDB=\"}{.spec.enablePDB}{\"\\n\"}{range .status.instances[*]}{.name}{\" \"}{.role}{\" \"}{.ready}{\"\\n\"}{end}'; echo; $K -n $NS get pods -l cnpg.io/cluster=portal-db -o wide"
run 08-db-activity.txt  bash -c "P=\$($K -n $NS get cluster portal-db -o jsonpath='{.status.currentPrimary}'); echo primary=\$P; $K -n $NS exec \$P -c postgres -- psql -U postgres -d portal -Atc \"select count(*) from pg_stat_replication where state='streaming'\" 2>/dev/null; $K -n $NS exec \$P -c postgres -- psql -U postgres -d portal -Atc \"select client_addr, state, backend_start from pg_stat_activity where datname=current_database() and client_addr is not null\" 2>/dev/null"
run 09-migrator.txt     bash -c "$K -n $NS get job; echo; $K -n $NS logs job/portal-migrate-0001 --tail=20; echo; P=\$($K -n $NS get cluster portal-db -o jsonpath='{.status.currentPrimary}'); $K -n $NS exec \$P -c postgres -- psql -U postgres -d portal -Atc 'select version, checksum, source_revision from portal.schema_migrations order by version desc limit 3' 2>/dev/null"

# ── probes (port-forward inside the node; creates no cluster object) ───────
{
  hdr 10-probes.txt
  port=$((19400 + RANDOM % 200))
  $K -n "$NS" port-forward deploy/portal "$port":8081 >/dev/null 2>&1 &
  pid=$!
  up=0
  for _ in $(seq 1 40); do curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port/livez" && { up=1; break; }; sleep 0.5; done
  if [ "$up" = 1 ]; then
    for p in startupz readyz livez healthz; do
      printf '/%s=%s\n' "$p" "$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "http://127.0.0.1:$port/$p")"
    done
  else
    echo "port-forward=FAILED"
  fi
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
  echo "## Service API without credentials"
  port2=$((19600 + RANDOM % 200))
  $K -n "$NS" port-forward svc/portal "$port2":80 >/dev/null 2>&1 &
  pid=$!
  for _ in $(seq 1 40); do curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$port2/" && break; sleep 0.5; done
  printf '/api/v1/health (no creds)=%s\n' "$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "http://127.0.0.1:$port2/api/v1/health")"
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
} >"$OUT/10-probes.txt" 2>&1

# ── publication path (no credentials used: anonymous only) ─────────────────
{
  hdr 11-publication.txt
  printf 'anonymous GET %s/api/v1/health=%s\n' "$PUB" "$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$PUB/api/v1/health")"
  printf 'root GET %s/=%s\n' "$PUB" "$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$PUB/")"
  curl -sS -o /dev/null -D - --max-time 20 "$PUB/" 2>&1 | grep -iE '^HTTP/|^server:|^strict-transport|^www-authenticate' || true
  echo | openssl s_client -connect "${PUB#https://}:443" -servername "${PUB#https://}" 2>/dev/null | openssl x509 -noout -subject -issuer -dates 2>/dev/null
} >"$OUT/11-publication.txt" 2>&1

# ── registry + release state (read-only HTTP GET) ──────────────────────────
{
  hdr 12-registry.txt
  # credential via stdin config (curl -K -): never in argv / ps
  tok_cfg() { printf 'user = "oauth2:%s"\n' "$(printf '%s' "${FORGEJO_TOKEN:-}" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"; }
  echo "## /v2/_catalog"
  tok_cfg | curl -sS -K - --max-time 20 "https://${REG_HOST}/v2/_catalog"; echo
  echo "## tags for the portal repository"
  tok_cfg | curl -sS -K - -o /tmp/.p8c_tags -w 'http=%{http_code}\n' --max-time 20 \
    "https://${REG_HOST}/v2/aiopslab/otus-diplom-portal/tags/list"
  cat /tmp/.p8c_tags; echo; rm -f /tmp/.p8c_tags
} >"$OUT/12-registry.txt" 2>&1

echo "inventory written to $OUT"
