#!/bin/bash
# P8C #324 step 3 — READ-ONLY: rollback anchors of the real pre-state.
# Produces sha256 pins of exactly the non-secret objects a limited mutation would touch,
# so a rollback can be proven against these numbers instead of "the historical render".
set -uo pipefail
KC="kubectl --kubeconfig /etc/kubernetes/admin.conf"
TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "# rollback anchors of the live pre-state — $TS on $(hostname)"
echo
echo "## Deployment/fulcio: pod-template sha256 + revision + image"
$KC get deploy -n sigstore fulcio -o json | python3 -c '
import json,sys,hashlib
d=json.load(sys.stdin)
pt=d["spec"]["template"]
print("revision          :", d["metadata"]["annotations"].get("deployment.kubernetes.io/revision"))
print("podTemplate sha256:", hashlib.sha256(json.dumps(pt,sort_keys=True,separators=(",",":")).encode()).hexdigest())
print("image             :", pt["spec"]["containers"][0]["image"])
print("imagePullSecrets  :", pt["spec"].get("imagePullSecrets"))
print("args              :", pt["spec"]["containers"][0]["args"])
print("initContainers    :", [i["name"] for i in pt["spec"].get("initContainers") or []])
'
echo
echo "## ConfigMap/fulcio-config config.json sha256"
$KC get cm -n sigstore fulcio-config -o jsonpath='{.data.config\.json}' | sha256sum
echo
echo "## ConfigMap/trust-anchors: per-key sha256"
$KC get cm -n sigstore trust-anchors -o json | python3 -c '
import json,sys,hashlib
d=json.load(sys.stdin)["data"]
for k in sorted(d): print(f"  {hashlib.sha256(d[k].encode()).hexdigest()}  {k}  ({len(d[k])} bytes)")
'
echo
echo "## existing ctlog-related objects: (expect none)"
$KC get sa,role,rolebinding,job,cm,secret -n sigstore 2>/dev/null | grep -iE 'ctlog|ctfe|createtree' || echo "  (none)"
echo
echo "## Secret names in ns sigstore (NAMES ONLY — no data is read)"
$KC get secret -n sigstore -o name | sed 's/^/  /'
echo
echo "## Trillian trees currently allocated (logserver admin surface, read-only GET):"
$KC get --raw "/api/v1/namespaces/sigstore/services/trillian-logserver:8090/proxy/" 2>&1 | head -c 200; echo
echo "## rekor tree (public): treeID / treeSize"
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:80/proxy/api/v1/log" 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin); print("  treeID", d["treeID"], "treeSize", d["treeSize"], "rootHash", d["rootHash"])
'
echo
echo "## Rekor entry 0 — is it a Fulcio leaf or the key self-test?"
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:80/proxy/api/v1/log/entries?logIndex=0" 2>/dev/null | python3 -c '
import json,sys,base64
d=json.load(sys.stdin); e=list(d.values())[0]
body=json.loads(base64.b64decode(e["body"]))
spec=body["spec"]
print("  kind        :", body["kind"])
print("  has cert?   :", "certificate" in spec["signature"]["publicKey"] or "x509CertificateChain" in spec["signature"]["publicKey"])
print("  pk format   :", list(spec["signature"]["publicKey"]))
print("  logID       :", e["logID"])
print("  integrated  :", e["integratedTime"])
'
echo
echo "# end — $TS"
