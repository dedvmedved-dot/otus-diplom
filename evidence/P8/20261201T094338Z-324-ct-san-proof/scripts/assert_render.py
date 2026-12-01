#!/usr/bin/env python3
"""P8C #324 — assertions over the render THAT WAS PRODUCED HERE (evidence/03-render-after.yaml).

Deliberately independent of verify_ct_enable.py: it asserts on the concrete file
saved by apply_in_worktree.sh, not on a temp dir inside the verifier. Nothing here
touches a cluster, a Secret, a certificate or a signature.
"""
import json, sys, hashlib, yaml

render = sys.argv[1]
baseline_render = sys.argv[2]
out_path = sys.argv[3]

CT_URL = "http://ctlog.sigstore.svc/sigstorescaffolding"
SPEC = {
    "Type": "forgejo-subject",
    "Subject": "repo:aiopslab/otus-diplom:ref:refs/heads/main",
    "Workflow": "p8c-portal-forgejo-release.yml",
    "WorkflowRef": "aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main",
}
ISSUER = "https://git.aiopslab.online/api/actions"
AUD = "sigstore"

lines, fails = [], []
def chk(ok, text):
    lines.append(("PASS  " if ok else "FAIL  ") + text)
    if not ok: fails.append(text)

docs = lambda p: [d for d in yaml.safe_load_all(open(p)) if d]
d = docs(render)
b = docs(baseline_render)
raw = open(render).read()

def get(kind, name, ns="sigstore"):
    return [x for x in d if x.get("kind") == kind
            and x.get("metadata", {}).get("name") == name
            and x.get("metadata", {}).get("namespace") == ns]

lines.append(f"# render under test : {render}  sha256={hashlib.sha256(open(render,'rb').read()).hexdigest()}")
lines.append(f"# documents         : {len(d)} (baseline {len(b)})")
lines.append("")

# ---- CT URL on Fulcio
ful = get("Deployment", "fulcio")
chk(len(ful) == 1, "exactly one Deployment/fulcio in ns sigstore")
args = ful[0]["spec"]["template"]["spec"]["containers"][0]["args"] if ful else []
ctu = [a for a in args if a.startswith("--ct-log-url")]
chk(ctu == [f"--ct-log-url={CT_URL}"], f"fulcio --ct-log-url is exactly [{ctu}]")
chk("--ct-log-url=" not in args, "no empty --ct-log-url argument remains")
chk(not [a for a in args if a == "--disable-ct-log" or a == "--disable_ct_log"],
    "fulcio does not pass a disable-CT flag")

# ---- fail-closed health gate
spec = ful[0]["spec"]["template"]["spec"]
inits = spec.get("initContainers") or []
gate = [i for i in inits if i.get("name") == "check-ctlog-health"]
chk(len(gate) == 1, f"initContainer check-ctlog-health present (initContainers={[i['name'] for i in inits]})")
if gate:
    cmd = " ".join(gate[0].get("command") or [])
    chk("until" in cmd and CT_URL in cmd, f"health gate WAITS on the CT log: {cmd[:110]}…")
    chk("@sha256:" in gate[0].get("image", ""), f"health-gate image digest-pinned: {gate[0].get('image')}")
    chk(not gate[0].get("continueOnError"), "health gate cannot be bypassed (no continueOnError)")
chk(spec.get("restartPolicy") in (None, "Always"), "fulcio is a long-running Deployment (rollout blocks on the gate)")

# ---- CT workload
ct_d = get("Deployment", "ctlog")
chk(len(ct_d) == 1, "Deployment/ctlog rendered in ns sigstore")
if ct_d:
    c = ct_d[0]["spec"]["template"]["spec"]["containers"][0]
    chk("@sha256:" in c["image"], f"ctlog image digest-pinned: {c['image']}")
    # the served prefix lives in the Secret-generated log config, not in an env var:
    # ctfe is pointed at the keys dir, and the prefix is produced by createctconfig.
    cargs = c.get("args") or []
    chk("--log_config=/ctfe-keys/config" in cargs, f"ctlog reads log_config from the mounted keys dir: {cargs}")
    mounts = [(m.get("name"), m.get("mountPath")) for m in (c.get("volumeMounts") or [])]
    vols = [(v.get("name"), v.get("secret", {}).get("secretName")) for v in ct_d[0]["spec"]["template"]["spec"].get("volumes", [])]
    chk(("keys", "/ctfe-keys") in mounts and ("keys", "ctlog-secret") in vols,
        f"log config mounted from Secret ctlog-secret (mounts={mounts}, volumes={vols})")
    chk("ctlog-secret" in [v.get("secret", {}).get("secretName") for v in ct_d[0]["spec"]["template"]["spec"].get("volumes", [])],
        "ctlog key/config come from Secret ctlog-secret")

ct_s = get("Service", "ctlog")
chk(len(ct_s) == 1, "Service/ctlog rendered")
if ct_s:
    chk(ct_s[0]["spec"]["ports"][0] == {"name": "6962-tcp", "port": 80, "protocol": "TCP", "targetPort": 6962},
        f"Service/ctlog port mapping {ct_s[0]['spec']['ports'][0]}")

for jn in ("sigstore-ctlog-createctconfig", "ctlog-createtree"):
    chk(len(get("Job", jn)) == 1, f"Job/{jn} rendered")
cc = get("Job", "sigstore-ctlog-createctconfig")
if cc:
    jargs = cc[0]["spec"]["template"]["spec"]["containers"][0]["args"]
    for want in ("--fulcio-url=http://fulcio.sigstore.svc",
                 "--log-prefix=sigstorescaffolding",
                 "--trillian-server=trillian-logserver.sigstore:8091",
                 "--pubkeysecret=ctlog-public-key", "--secret=ctlog-secret",
                 "--configmap=ctlog-config"):
        chk(want in jargs, f"createctconfig arg {want}")
    # the prefix the tree is created with must be exactly the path Fulcio asks the CT for
    prefix = [a.split("=", 1)[1] for a in jargs if a.startswith("--log-prefix=")]
    chk(len(jargs) == 6, f"createctconfig carries all 6 args: {jargs}")
    chk(prefix == [CT_URL.rsplit("/", 1)[1]],
        f"createctconfig --log-prefix {prefix} == CT URL path {CT_URL.rsplit('/', 1)[1]!r}")

# ---- RBAC created alongside CT (matters for the limited pre-state diff)
rbac = sorted((x["kind"], x["metadata"]["name"]) for x in d
              if x["kind"] in ("Role", "RoleBinding", "ServiceAccount")
              and ("ctlog" in x["metadata"]["name"] or "ctconfig" in x["metadata"]["name"] or "createtree" in x["metadata"]["name"]))
lines.append(f"# CT-related RBAC/SA objects: {rbac}")
chk(len(rbac) >= 6, f"{len(rbac)} CT-related Role/RoleBinding/ServiceAccount objects rendered")

# ---- SAN contract: exact literals
cms = [x for x in d if x["kind"] == "ConfigMap" and x["metadata"]["name"] == "fulcio-config"]
chk(len(cms) == 1, "exactly one ConfigMap/fulcio-config")
cfg = json.loads(cms[0]["data"]["config.json"])
chk(len(cfg["OIDCIssuers"]) == 1, f"exactly one OIDC issuer ({list(cfg['OIDCIssuers'])})")
iss = list(cfg["OIDCIssuers"].values())[0]
for k, v in SPEC.items():
    chk(iss.get(k) == v, f"{k} == spec literal exactly: {iss.get(k)!r}")
    chk(f'"{v}"' in raw, f"{k} literal appears verbatim in the render text (no truncation by templating)")
chk(iss.get("IssuerURL") == ISSUER, f"IssuerURL unchanged: {iss.get('IssuerURL')!r}")
chk(iss.get("ClientID") == AUD, f"ClientID/audience unchanged: {iss.get('ClientID')!r}")

# ---- negative control, restated on the baseline render
bful = [x for x in b if x["kind"] == "Deployment" and x["metadata"]["name"] == "fulcio"][0]
bargs = bful["spec"]["template"]["spec"]["containers"][0]["args"]
chk([a for a in bargs if a.startswith("--ct-log-url")] == ["--ct-log-url="],
    "negative control: unpatched render carries an EMPTY --ct-log-url")
chk(not [x for x in b if "ctlog" in (x["metadata"].get("name") or "")],
    "negative control: unpatched render has no ctlog object at all")
bcfg = json.loads([x for x in b if x["kind"] == "ConfigMap" and x["metadata"]["name"] == "fulcio-config"][0]["data"]["config.json"])
chk(list(bcfg["OIDCIssuers"].values())[0].get("Type") == "github-workflow",
    "negative control: unpatched render is still Type=github-workflow (SAN not issuable)")

lines.append("")
nchk = len([l for l in lines if l.startswith(("PASS  ", "FAIL  "))])
lines.append(f"RENDER RESULT={'PASS' if not fails else 'FAIL'} checks={nchk} failed={len(fails)}")
open(out_path, "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
sys.exit(0 if not fails else 1)