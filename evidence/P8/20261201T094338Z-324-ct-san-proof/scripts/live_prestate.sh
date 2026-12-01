#!/bin/bash
# P8C #324 step 3 — READ-ONLY: precise live pre-state of the objects the kit would touch.
set -uo pipefail
KC="kubectl --kubeconfig /etc/kubernetes/admin.conf"
TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "# live pre-state details — $TS on $(hostname)"
echo
echo "##### A. Deployment/fulcio — full non-secret spec #####"
$KC get deploy -n sigstore fulcio -o json | python3 -c '
import json,sys
d=json.load(sys.stdin)
m=d["metadata"]; sp=d["spec"]["template"]["spec"]
print("labels              :", json.dumps(m.get("labels"),sort_keys=True))
print("annotations(non-hash):", {k:v for k,v in (m.get("annotations") or {}).items() if "revision" in k or "chart" in k})
print("strategy            :", d["spec"].get("strategy"))
print("serviceAccountName  :", sp.get("serviceAccountName"))
print("imagePullSecrets    :", sp.get("imagePullSecrets"))
print("securityContext(pod):", sp.get("securityContext"))
c=sp["containers"][0]
print("container.name      :", c["name"])
print("container.image     :", c["image"])
print("imagePullPolicy     :", c.get("imagePullPolicy"))
print("container.ports     :", c.get("ports"))
print("container.env names :", [e.get("name") for e in c.get("env") or []])
print("volumeMounts        :", [(v.get("name"), v.get("mountPath")) for v in c.get("volumeMounts") or []])
print("volumes             :", [(v.get("name"), list(v.keys())) for v in sp.get("volumes") or []])
print("probes              :", {k: bool(c.get(k)) for k in ("livenessProbe","readinessProbe")})
'
echo
echo "##### B. which ServiceAccount runs fulcio, does it need a pull secret? #####"
$KC get deploy -n sigstore fulcio -o jsonpath='{.spec.template.spec.serviceAccountName}' ; echo
$KC get sa -n sigstore -o json | python3 -c '
import json,sys
d=json.load(sys.stdin)
for it in d["items"]:
    print(" SA:", it["metadata"]["name"], "imagePullSecrets:", it.get("imagePullSecrets"))
'
echo
echo "##### C. rekor Service ports (for a read-only log query) #####"
$KC get svc -n sigstore rekor -o jsonpath='{.spec.ports}'; echo
echo "## rekor log info via apiserver proxy:"
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:3000/proxy/api/v1/log" 2>&1 | head -c 300; echo
$KC get --raw "/api/v1/namespaces/sigstore/services/http:rekor:3000/proxy/api/v1/log" 2>&1 | head -c 300; echo
echo
echo "##### D. trust (TUF) service targets — is a ctlog anchor shipped? #####"
$KC get svc -n sigstore trust -o jsonpath='{.spec.ports}'; echo
$KC get --raw "/api/v1/namespaces/sigstore/services/trust:3000/proxy/root.json" 2>&1 | head -c 300; echo
echo
echo "##### E. sigstore-client-visibility policy (who the signer must be) #####"
$KC get securitypolicy -n sigstore sigstore-client-visibility -o yaml 2>/dev/null | sed -n '1,80p'
echo
echo "##### F. Fulcio pod started-at / uptime (pre-state timestamp) #####"
$KC get pods -n sigstore -o wide | grep fulcio
$KC get rs -n sigstore -l app.kubernetes.io/name=fulcio -o wide 2>/dev/null
echo
echo "# end — $TS"
