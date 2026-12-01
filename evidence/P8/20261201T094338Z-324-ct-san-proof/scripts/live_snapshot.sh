#!/bin/bash
# P8C #324 step 3 — READ-ONLY snapshot of the live contour, for the architect.
# Every command here is a get/describe/log or an offline openssl/x509 parse of data
# that is already public in the cluster. No apply, no edit, no secret read, no cert
# issuance, no sign, no dispatch.
set -uo pipefail
KC="kubectl --kubeconfig /etc/kubernetes/admin.conf"
TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "# live read-only snapshot — $TS on $(hostname)"
echo

echo "##### 1. CT workload: does ANY ctlog/ctfe object exist? #####"
echo '## kubectl get all,cm,role,rolebinding,sa -A | grep -i ctlog'
$KC get all,cm,role,rolebinding,sa -A 2>/dev/null | grep -i -E 'ctlog|ctfe|certificate-transparency' || echo "(no match)"
echo
echo '## kubectl get deploy,sts,ds,job,cronjob -A'
$KC get deploy,sts,ds,job,cronjob -A 2>/dev/null
echo

echo "##### 2. Fulcio: args, image, revision #####"
echo '## kubectl get deploy -n sigstore fulcio -o yaml (trimmed)'
$KC get deploy -n sigstore fulcio -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin)
sp=d["spec"]["template"]["spec"]
print("revision           :", d["metadata"].get("annotations",{}).get("deployment.kubernetes.io/revision"))
print("image              :", sp["containers"][0]["image"])
print("imagePullPolicy    :", sp["containers"][0].get("imagePullPolicy"))
print("initContainers     :", [i["name"] for i in sp.get("initContainers") or []])
print("args               :")
for a in sp["containers"][0]["args"]: print("   ", a)
print("volumes            :", [v.get("name") for v in sp.get("volumes") or []])
print("conditions         :", [(c["type"],c["status"]) for c in d["status"].get("conditions",[])])
'
echo
echo '## running pod for fulcio'
$KC get pods -n sigstore -l app.kubernetes.io/name=fulcio -o wide 2>/dev/null
$KC get pods -n sigstore 2>/dev/null | grep -i fulcio
echo

echo "##### 3. fulcio-config ConfigMap (non-secret) #####"
$KC get cm -n sigstore fulcio-config -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin)
print(d["data"]["config.json"])
'
echo

echo "##### 4. published trust anchors / SPKI (non-secret public keys) #####"
$KC get cm -n sigstore -o name 2>/dev/null | grep -i -E 'anchor|trust|root|pubkey|spki' || echo "(no anchor-like ConfigMap)"
for cm in $($KC get cm -n sigstore -o name 2>/dev/null | grep -i -E 'anchor|root' | sed 's|configmap/||'); do
  echo "## ConfigMap/$cm keys:"
  $KC get cm -n sigstore "$cm" -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin)
for k,v in (d.get("data") or {}).items():
    first=v.strip().splitlines()[0] if v.strip() else ""
    print(f"   {k}: {len(v)} bytes  first={first[:40]!r}")
'
done
echo

echo "##### 5. is a ctlog anchor published? #####"
$KC get cm -n sigstore -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin)
hits=[]
for it in d["items"]:
    for k,v in (it.get("data") or {}).items():
        if "ctlog" in k.lower() or "ctlog" in (v or "").lower()[:200]:
            hits.append((it["metadata"]["name"],k,len(v)))
print("ctlog mention in ConfigMap data:", hits if hits else "(none)")
'
echo

echo "##### 6. any already-issued Fulcio leaf certificate available (public, in-cluster)? #####"
echo '## Secrets are NOT read. Only non-secret hints are collected.'
echo '## pods whose image is a signer/verifier (would hold a leaf):'
$KC get pods -A -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin)
for p in d["items"]:
    ns=p["metadata"]["namespace"]; n=p["metadata"]["name"]
    for c in p["spec"]["containers"]:
        img=c["image"]
        if any(x in img for x in ("cosign","sigstore","fulcio","rekor","forgejo")):
            print(f"   {ns}/{n}  {img}")
'
echo
echo '## Rekor entries (public transparency log) — tree size and any fulcio-issued leaf:'
$KC get cm -n sigstore -o json 2>/dev/null | python3 -c '
import json,sys
d=json.load(sys.stdin)
for it in d["items"]:
    data=it.get("data") or {}
    for k,v in data.items():
        if "tree" in k.lower() or "treeID" in (v or "")[:400]:
            print(f"   ConfigMap/{it[\"metadata\"][\"name\"]} key {k}: {v[:200].replace(chr(10),\" \")}")
'
echo

echo "##### 7. portal namespace reality (digest question) #####"
$KC get all -n portal 2>/dev/null || echo "(ns portal empty/absent)"
echo '## any deployment of the Portal MVP anywhere:'
$KC get deploy -A 2>/dev/null | grep -i portal || echo "(no Portal deployment)"
echo

echo "##### 8. cosign / verifier position reachability (read-only) #####"
echo '## security policy objects affecting sigstore:'
$KC get -A 2>/dev/null | grep -i -E 'securitypolicy|ciliumnetworkpolicy|networkpolicy' | head -20
echo
echo "# end of snapshot $TS"
