#!/bin/bash
# P8C #324 step 3 — READ-ONLY snapshot of the live contour, part 2 (facts about SCT/SAN).
# All read-only: get/describe and unauthenticated GETs to in-cluster services through
# the apiserver proxy. No apply/edit/exec into a pod, no Secret read, no cert issuance,
# no sign, no dispatch, no publish.
set -uo pipefail
KC="kubectl --kubeconfig /etc/kubernetes/admin.conf"
TS=$(date -u +%Y-%m-%dT%H:%M:%SZ)
echo "# live read-only snapshot (part 2: SCT / SAN / SPKI facts) — $TS on $(hostname)"
echo

echo "##### 4b. trust-anchors manifest: which roles are published? #####"
$KC get cm -n sigstore trust-anchors -o json | python3 -c '
import json,sys
d=json.load(sys.stdin)["data"]
print("current.json:")
print(d["current.json"])
print()
print("v1.manifest.json:")
print(d["v1.manifest.json"])
print()
print("keys present:", sorted(d.keys()))
'
echo
echo "##### 4c. public keys stored in trust-anchors (PEM headers only) #####"
$KC get cm -n sigstore trust-anchors -o json | python3 -c '
import json,sys
for k,v in json.load(sys.stdin)["data"].items():
    if k.endswith(".pem"):
        lines=v.strip().splitlines()
        print(f"--- {k}: {lines[0]} ... {lines[-1]} ({len(v)} bytes, {len(lines)} lines)")
'
echo
echo "##### 4d. is there ANY role/slot for a CT log signing key? #####"
$KC get cm -n sigstore trust-anchors -o json | python3 -c '
import json,sys,re
d=json.load(sys.stdin)["data"]
s=json.dumps(d).lower()
print("occurrences of ctlog/ctfe/sct:", {w: s.count(w) for w in ("ctlog","ctfe","sct","certificate-transparency")})
'
echo
echo "##### 4e. Fulcio CA/leaf facts from the published certs (offline parse, public data) #####"
$KC get cm -n sigstore trust-anchors -o jsonpath='{.data.v1\.fulcio-intermediate\.pem}' > /tmp/fi324.pem 2>/dev/null
$KC get cm -n sigstore trust-anchors -o jsonpath='{.data.v1\.fulcio-root\.pem}' > /tmp/fr324.pem 2>/dev/null
for f in /tmp/fi324.pem /tmp/fr324.pem; do
  echo "--- $f"
  openssl x509 -in $f -noout -subject -issuer -dates -ext basicConstraints,keyUsage,extendedKeyUsage 2>/dev/null
  echo "    SCT extension present in this CA cert: $(openssl x509 -in $f -noout -text 2>/dev/null | grep -c 'Signed Certificate Timestamp')"
done
echo
echo "##### 4f. any leaf certificate already issued by this Fulcio, publicly available? #####"
echo "## Rekor (public transparency log) — read-only through the apiserver proxy:"
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:3000/proxy/api/v1/log" 2>/dev/null | head -c 400; echo
$KC get --raw "/api/v1/namespaces/sigstore/services/rekor:3000/proxy/api/v1/log/entries?logIndex=0" 2>/dev/null | head -c 600; echo
echo
echo "## certificates tracked in git (would be a sample leaf if any):"
if [ -d /root/otus-324 ]; then
  ( cd /root/otus-324 && git ls-files | grep -E '\.(pem|crt|cer)$' | head -20 || echo "(none)" )
fi
echo
echo "##### 8b. Gateway security policy (who may reach the sigstore API) #####"
$KC get securitypolicies -A 2>/dev/null || echo "(no securitypolicies CRD/objects)"
$KC get httproute -n sigstore 2>/dev/null || echo "(no httproute in sigstore)"
$KC get gateway -A 2>/dev/null | head -5
echo
echo "# end of snapshot part 2 — $TS"
