#!/bin/bash
# Read-only probes: HTTPS routes of the private sigstore contour + registry state.
# No cert is issued, nothing is signed, nothing is pushed. -k is used ONLY to
# observe reachability, because the route TLS anchor is a Secret (not read).
set -u
K="kubectl --kubeconfig=/etc/kubernetes/admin.conf"
echo "# probes utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) host=$(hostname)"
echo
echo "## Gateway / HTTPRoute (sigstore)"
$K -n sigstore get gateway,httproute -o wide 2>&1
echo
echo "## Gateway listeners"
$K -n sigstore get gateway sigstore-gateway -o jsonpath='{range .spec.listeners[*]}{.name}{" host="}{.hostname}{" port="}{.port}{" proto="}{.protocol}{" tls="}{.tls.mode}{"\n"}{end}' 2>&1
echo
echo "## Route TLS certificate Secret NAMES (names only, Secret contents NOT read)"
$K -n sigstore get gateway sigstore-gateway -o jsonpath='{range .spec.listeners[*]}{.tls.certificateRefs[*].name}{"\n"}{end}' 2>&1
echo
GW=$($K -n sigstore get gateway sigstore-gateway -o jsonpath='{.status.addresses[0].value}' 2>/dev/null)
echo "## gateway address: ${GW:-<none>}"
for host in fulcio.demo-pak.test rekor.demo-pak.test trust.demo-pak.test; do
  echo
  echo "-- GET https://$host/healthz via ${GW:-?}:443"
  curl -skS --max-time 8 --resolve "$host:443:${GW}:443" -o /tmp/h.out -w 'http_code=%{http_code} time=%{time_total}s\n' "https://$host/healthz" 2>&1
  echo "body: $(head -c 200 /tmp/h.out 2>/dev/null)"
done
echo
echo "## Forgejo OIDC discovery (live issuer)"
curl -sS --max-time 12 https://git.aiopslab.online/api/actions/.well-known/openid-configuration -o /tmp/oidc.json -w 'http_code=%{http_code}\n' 2>&1
python3 - <<'PY'
import json
d=json.load(open('/tmp/oidc.json'))
print("issuer:", d.get("issuer"))
print("jwks_uri:", d.get("jwks_uri"))
cl=d.get("claims_supported",[])
print("claims:", ",".join(cl))
print("job_workflow_ref present:", "job_workflow_ref" in cl)
print("workflow present:", "workflow" in cl, "| workflow_ref present:", "workflow_ref" in cl)
PY
echo
echo "## Registry state for the Portal MVP image (anonymous, read-only; no credentials used)"
for ref in aiopslab/otus-diplom-portal; do
  for tag in latest candidate main; do
    echo -n "-- HEAD /v2/$ref/manifests/$tag : "
    curl -skS --max-time 8 -X HEAD -o /dev/null -w 'http_code=%{http_code}\n' \
      -H 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json' \
      "https://git.aiopslab.online/v2/$ref/manifests/$tag" 2>&1
  done
done
echo "-- HEAD /v2/ (registry root, anonymous): "
curl -skS --max-time 8 -X GET -o /dev/null -w 'http_code=%{http_code} www_authenticate=%header{www-authenticate}\n' https://git.aiopslab.online/v2/ 2>&1
echo
echo "## Forgejo package registry availability as seen from this node (DNS only, no pull)"
getent hosts git.aiopslab.online 2>&1 | head -2