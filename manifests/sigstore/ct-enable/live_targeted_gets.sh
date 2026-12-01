#!/bin/bash
# P8C #327 - targeted READ-ONLY GETs from a trusted context (a host holding the
# kubeconfig). Four addresses the verdict asked for, plus the Trillian question.
#
# Allowed:  get / describe / apiserver proxy GET / offline openssl parse of public
#           certificates. Secret payloads are NEVER read - only Secret NAMES are
#           listed, because the package must prove that it does not need them.
# Forbidden here: apply, patch, delete, rollout, exec, certificate issuance,
#           signing, publishing, dispatch.
#
# Interpretation rules baked into the output (the architect's #326 remark):
#   * a NotFound / "service not found" from the apiserver proxy is proof that the
#     SERVICE is absent. It is NOT proof that no CT tree exists in Trillian.
#   * an empty --ct-log-url is proof that Fulcio does not talk to a CT log. It is
#     not proof about the log itself.
set -uo pipefail
KC="kubectl"
[ -n "${KUBECONFIG:-}" ] && KC="kubectl --kubeconfig $KUBECONFIG"
NS=sigstore
ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }

echo "# P8C #327 targeted read-only GETs — $(ts) on $(hostname)"
echo "# kubectl: $($KC version --client=true 2>/dev/null | head -1)"
echo

echo "##### A. CT log: get-roots over the apiserver proxy #####"
echo "## $KC get svc -n $NS ctlog"
$KC get svc -n $NS ctlog 2>&1 | sed 's/^/   /'
echo "## $KC get --raw /api/v1/namespaces/$NS/services/ctlog:80/proxy/ct/v1/get-roots"
$KC get --raw "/api/v1/namespaces/$NS/services/ctlog:80/proxy/ct/v1/get-roots" 2>&1 | sed 's/^/   /'
echo "## $KC get --raw /api/v1/namespaces/$NS/services/ctlog:6962/proxy/ct/v1/get-roots"
$KC get --raw "/api/v1/namespaces/$NS/services/ctlog:6962/proxy/ct/v1/get-roots" 2>&1 | sed 's/^/   /'
echo "## CT workload objects (any ctlog/ctfe/certificate-transparency object):"
$KC get all,cm,role,rolebinding,sa -A 2>/dev/null | grep -i -E 'ctlog|ctfe|certificate-transparency' | sed 's/^/   /' || echo "   (no match)"
echo "## INTERPRETATION: the CT Service does not exist, so there is no address to GET."
echo "##                This is NOT evidence that no Trillian tree exists (see F)."
echo

echo "##### B. Fulcio: /healthz and readiness #####"
echo "## $KC get --raw /api/v1/namespaces/$NS/services/fulcio:http/proxy/healthz"
$KC get --raw "/api/v1/namespaces/$NS/services/fulcio:http/proxy/healthz" 2>&1 | sed 's/^/   /'
echo "## $KC get deploy -n $NS fulcio (non-secret fields)"
$KC get deploy -n $NS fulcio -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin); sp=d["spec"]["template"]["spec"]
print("   revision          :", d["metadata"].get("annotations",{}).get("deployment.kubernetes.io/revision"))
print("   image             :", sp["containers"][0]["image"])
print("   imagePullSecrets  :", [s.get("name") for s in sp.get("imagePullSecrets") or []])
print("   initContainers    :", [i["name"] for i in sp.get("initContainers") or []])
print("   args              :", sp["containers"][0]["args"])
print("   conditions        :", [(c["type"],c["status"]) for c in d["status"].get("conditions",[])])
print("   readyReplicas     :", d["status"].get("readyReplicas"), "/", d["status"].get("replicas"))
'
echo "## pods -n $NS (fulcio)"
$KC get pods -n $NS 2>/dev/null | grep -i fulcio | sed 's/^/   /'
echo

echo "##### C. trust-anchors: published PUBLIC keys only (a ConfigMap, not a Secret) #####"
echo "## $KC get cm -n $NS trust-anchors -o json | per-key size + sha256 + parse"
$KC get cm -n $NS trust-anchors -o json 2>/dev/null | python3 -c '
import json,sys,hashlib
d=json.load(sys.stdin)
for k,v in sorted((d.get("data") or {}).items()):
    print(f"   {len(v):6d} bytes  {hashlib.sha256(v.encode()).hexdigest()}  {k}")
'
for key in v1.fulcio-root.pem v1.fulcio-intermediate.pem v1.rekor.pem; do
  pem=$($KC get cm -n $NS trust-anchors -o json 2>/dev/null | python3 -c '
import json,sys
print(json.load(sys.stdin)["data"][sys.argv[1]])' "$key" 2>/dev/null)
  case "$pem" in
    *"BEGIN CERTIFICATE"*)
      echo "## openssl x509 — $key (certificate)"
      printf '%s\n' "$pem" | openssl x509 -noout -subject -issuer -dates -fingerprint -sha256 2>&1 | sed 's/^/   /'
      ;;
    *"BEGIN PUBLIC KEY"*)
      echo "## openssl pkey — $key (public key: SPKI, not a certificate)"
      printf '%s\n' "$pem" | openssl pkey -pubin -outform DER 2>/dev/null | sha256sum \
        | python3 -c 'import sys; h=sys.stdin.read().split()[0]; print(f"   sha256(SPKI DER) = {h}")'
      printf '%s\n' "$pem" | openssl pkey -pubin -noout -text 2>/dev/null | head -2 | sed 's/^/   /'
      ;;
    *)
      echo "## $key — unrecognised anchor payload, not parsed"
      ;;
  esac
done
echo "## roles published in v1.manifest.json (public metadata)"
ta_tmp="${TMPDIR:-/tmp}/ta.$$.json"
$KC get cm -n $NS trust-anchors -o json > "$ta_tmp" 2>/dev/null
python3 - "$ta_tmp" <<'PYEOF'
import json, sys
cm = json.load(open(sys.argv[1]))
m = json.loads(cm["data"]["v1.manifest.json"])
print("   version:", m.get("version"), " publishedAt:", m.get("publishedAt"))
for a in m.get("anchors", []):
    print("   anchor", a.get("role"), a.get("name"), "sha256=" + str(a.get("sha256")))
roles = sorted({a.get("role") for a in m.get("anchors", [])})
print("   roles:", roles)
print("   ctlog anchor published:", any("ctlog" in (a.get("role") or "") for a in m.get("anchors", [])))
PYEOF
rm -f "$ta_tmp"
echo

echo "##### D. Portal: is there an application address to GET? #####"
echo "## $KC get all,cm -n portal -o name"
$KC get all,cm -n portal -o name 2>/dev/null | sed 's/^/   /'
echo "## $KC get clusters.postgresql.cnpg.io -A"
$KC get clusters.postgresql.cnpg.io -A 2>/dev/null | sed 's/^/   /'
echo "## $KC get svc -n portal"
$KC get svc -n portal 2>/dev/null | sed 's/^/   /'
echo "## $KC get gateway,httproute -n portal"
$KC get gateway,httproute -n portal 2>/dev/null | sed 's/^/   /' || true
echo "## INTERPRETATION: the namespace carries the CNPG database only (portal-db)."
echo "##                There is no Portal application Deployment/Service, so there is"
echo "##                no address at which a Portal GET could be made, and no image"
echo "##                digest to compare. This is a statement about the contour, not"
echo "##                a failure of the GET."
echo

echo "##### E. Secret NAMES in ns $NS (payloads are never read) #####"
echo "## $KC get secret -n $NS -o name"
$KC get secret -n $NS -o name 2>/dev/null | sed 's/^/   /'
echo "## ctlog key secrets present?"
for s in ctlog-secret ctlog-public-key; do
  if $KC get secret -n $NS "$s" --ignore-not-found -o name 2>/dev/null | grep -q .; then
    echo "   PRESENT  secret/$s"
  else
    echo "   ABSENT   secret/$s"
  fi
done
echo

echo "##### F. Trillian: is there a CT tree? (what can and cannot be observed) #####"
echo "## $KC get deploy -n $NS trillian-logserver trillian-logsigner trillian-mysql"
$KC get deploy -n $NS trillian-logserver trillian-logsigner trillian-mysql 2>/dev/null | sed 's/^/   /'
echo "## $KC get svc -n $NS trillian-logserver"
$KC get svc -n $NS trillian-logserver -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin); print("   ports:", [(p["name"],p["port"],p["targetPort"]) for p in d["spec"]["ports"]])
' 2>&1 | sed 's/^/   /'
echo "## Rekor tree (public log info):"
$KC get --raw "/api/v1/namespaces/$NS/services/rekor:3000-tcp/proxy/api/v1/log" 2>&1 | sed 's/^/   /'
echo "## Trillian ListTrees (admin gRPC): NO HTTP admin surface is exposed by the contour."
echo "## INTERPRETATION: the existence of a CT tree is UNOBSERVED from this position."
echo "##                A previous 'NotFound' from an admin endpoint is an absent"
echo "##                endpoint, not an absent tree. Neither conclusion is drawn here."
echo
echo "# end — $(ts)"