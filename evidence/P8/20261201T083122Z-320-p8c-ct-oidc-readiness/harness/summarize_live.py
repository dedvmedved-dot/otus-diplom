#!/usr/bin/env python3
"""P8C #320 — render a human-readable, secret-free summary of the live contour.

Inputs are the read-only JSON dumps produced by capture-live-10.sh
(Deployments, ConfigMaps, Pods, Services, Namespaces). No Secret object is read.
"""
import json, os, re, sys, hashlib, base64, subprocess

RAW = sys.argv[1] if len(sys.argv) > 1 else "evidence/P8/20261201T083122Z-320-p8c-ct-oidc-readiness/raw/p8c320"
J = lambda n: json.load(open(os.path.join(RAW, n)))

out = []
w = out.append
w("# P8C #320 — live-contour observation (read-only: Deployments/ConfigMaps/Pods/Services only)")
w("# source files: raw/p8c320/*.json (kubectl -o json), context " + open(os.path.join(RAW, "context.txt")).read().strip())
w("")

ful = J("deploy-fulcio.json")
c = ful["spec"]["template"]["spec"]["containers"][0]
w("## Fulcio (namespace sigstore)")
w(f"image            : {c['image']}")
w(f"args             : {json.dumps(c['args'])}")
w(f"ct-log-url arg   : {[a for a in c['args'] if a.startswith('--ct-log-url')]}")
w(f"env var names    : {[e['name'] for e in c.get('env', [])]}  (values are secretKeyRef — NOT read)")
w(f"imagePullSecrets : {[s['name'] for s in ful['spec']['template']['spec'].get('imagePullSecrets', [])]}")
w(f"revision         : {ful['metadata']['annotations'].get('deployment.kubernetes.io/revision')}")
w(f"ready/available  : {ful['status'].get('readyReplicas')}/{ful['status'].get('availableReplicas')} of {ful['spec']['replicas']}")
w("")

pods = J("pods-sigstore.json")
w("## sigstore pods")
for p in pods["items"]:
    cs = p["status"].get("containerStatuses", [{}])[0]
    w(f"{p['metadata']['name']:42s} {p['status']['phase']:8s} restarts={cs.get('restartCount')} imageID={cs.get('imageID','')}")
w("")

rek = J("deploy-rekor.json")["spec"]["template"]["spec"]["containers"][0]
w("## Rekor")
w(f"image : {rek['image']}")
w(f"args  : {json.dumps(rek['args'])}")
w("")

cm = J("cm-fulcio-config.json")
w("## ConfigMap sigstore/fulcio-config (data.config.json)")
w(cm["data"]["config.json"].strip())
cfg = json.loads(cm["data"]["config.json"])
issuers = cfg.get("OIDCIssuers", {})
for k, v in issuers.items():
    w(f"-> issuer key {k!r}: Type={v.get('Type')!r} ClientID={v.get('ClientID')!r} "
      f"pinned Subject={'Subject' in v} Workflow={'Workflow' in v} WorkflowRef={'WorkflowRef' in v}")
w("")

wl = J("workloads-all-ns.json")
names = [(i["kind"], i["metadata"]["namespace"], i["metadata"]["name"]) for i in wl["items"]]
hits = [n for n in names if re.search(r"ctlog|ctfe|certificate.?transparency", n[2], re.I)]
w("## CT log (Certificate Transparency) presence")
w(f"workloads total across all namespaces: {len(names)}")
w(f"workloads matching ctlog/ctfe        : {hits if hits else 'NONE'}")
w("workload names (deploy/sts)          : " + ", ".join(f"{k}/{ns}/{n}" for k, ns, n in names))
w("")

svc = J("svc-sigstore.json")
w("## services in sigstore")
for s in svc["items"]:
    w(f"{s['metadata']['name']:20s} " + ",".join(f"{p['name']}:{p['port']}->{p['targetPort']}" for p in s["spec"]["ports"]))
w("")

anch = J("cm-trust-anchors.json")
d = anch["data"]
w("## ConfigMap sigstore/trust-anchors (published trust anchors)")
w("keys: " + ", ".join(sorted(d)))
w(f"resourceVersion={anch['metadata']['resourceVersion']} created={anch['metadata']['creationTimestamp']}")
man = json.loads(d["v1.manifest.json"])
w("manifest roles:")
for a in man["anchors"]:
    w(f"  role={a['role']:20s} name={a['name']:26s} sha256(PEM)={a['sha256']} derSha256={a.get('derSha256Fingerprint')}")
w(f"manifest revoked={man.get('revoked')} overlapWith={man.get('overlapWith')}")
w(f"manifest has ctlog role: {'ctlog' in [a['role'] for a in man['anchors']]}")
w("")
w("cross-check: sha256(file bytes in ConfigMap) vs manifest.sha256")
for a in man["anchors"]:
    blob = d.get("v1." + a["name"])
    if blob is None:
        w(f"  {a['name']:26s} MISSING in ConfigMap")
        continue
    h = hashlib.sha256(blob.encode()).hexdigest()
    w(f"  {a['name']:26s} computed={h} {'MATCH' if h == a['sha256'] else 'MISMATCH'}")
w("")

# CA/EKU facts, computed from the published bytes only (openssl, read-only)
try:
    tmp = "/tmp/p8c320-anchors"
    os.makedirs(tmp, exist_ok=True)
    for role, key in (("fulcio-root", "v1.fulcio-root.pem"), ("fulcio-intermediate", "v1.fulcio-intermediate.pem")):
        p = os.path.join(tmp, key)
        open(p, "w").write(d[key])
        txt = subprocess.run(["openssl", "x509", "-in", p, "-noout", "-subject", "-issuer", "-dates", "-ext", "extendedKeyUsage,keyUsage,basicConstraints,subjectKeyIdentifier"],
                             capture_output=True, text=True).stdout
        w(f"## openssl x509 {role} (from published bytes)")
        for line in txt.strip().splitlines():
            if line.strip():
                w("  " + line.strip())
        w("")
except Exception as e:  # pragma: no cover
    w(f"openssl cross-check skipped: {e}")

print("\n".join(out))
