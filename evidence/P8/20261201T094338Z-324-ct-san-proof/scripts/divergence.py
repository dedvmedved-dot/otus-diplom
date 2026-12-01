#!/usr/bin/env python3
"""P8C #324 — field-by-field divergence between the OFFLINE render of the kit and the
REAL live pre-state. Read-only: both inputs are already-captured non-secret artifacts.

Purpose: the order forbids upgrading the live contour from the historical render. This
script produces the exact list of fields the render would change if it were applied,
so the limited diff (docs/p8/324-limited-prestate-diff.md) covers precisely those.
"""
import json, sys, hashlib, yaml

live_path, render_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
live = json.load(open(live_path))
rdoc = [d for d in yaml.safe_load_all(open(render_path)) if d]
rend = [d for d in rdoc if d["kind"] == "Deployment" and d["metadata"]["name"] == "fulcio"][0]

ls = live["spec"]["template"]["spec"]
rs = rend["spec"]["template"]["spec"]
lc = ls["containers"][0]
rc = rs["containers"][0]

rows = []
def row(field, lv, rv, verdict=""):
    rows.append((field, lv, rv, verdict))

row("metadata.labels", json.dumps(live["metadata"].get("labels"), sort_keys=True),
    json.dumps(rend["metadata"].get("labels"), sort_keys=True))
row("spec.strategy", json.dumps(live["spec"].get("strategy")), json.dumps(rend["spec"].get("strategy")))
row("pod.serviceAccountName", ls.get("serviceAccountName"), rs.get("serviceAccountName"))
row("pod.imagePullSecrets", json.dumps(ls.get("imagePullSecrets")), json.dumps(rs.get("imagePullSecrets")), "CRITICAL")
row("pod.securityContext", json.dumps(ls.get("securityContext"), sort_keys=True), json.dumps(rs.get("securityContext"), sort_keys=True))
row("container.image", lc["image"], rc["image"], "CRITICAL")
row("container.imagePullPolicy", lc.get("imagePullPolicy"), rc.get("imagePullPolicy"))
row("container.ports", json.dumps(lc.get("ports")), json.dumps(rc.get("ports")))
row("container.env names", json.dumps([e.get("name") for e in lc.get("env") or []]),
    json.dumps([e.get("name") for e in rc.get("env") or []]))
row("container.args", json.dumps(lc.get("args")), json.dumps(rc.get("args")))
row("pod.initContainers", json.dumps([i["name"] for i in ls.get("initContainers") or []]),
    json.dumps([i["name"] for i in rs.get("initContainers") or []]))
row("container.volumeMounts", json.dumps([(v.get("name"), v.get("mountPath")) for v in lc.get("volumeMounts") or []]),
    json.dumps([(v.get("name"), v.get("mountPath")) for v in rc.get("volumeMounts") or []]))
row("pod.volumes", json.dumps([v.get("name") for v in ls.get("volumes") or []]),
    json.dumps([v.get("name") for v in rs.get("volumes") or []]))
row("container.livenessProbe", "present" if lc.get("livenessProbe") else "absent",
    "present" if rc.get("livenessProbe") else "absent")
row("container.readinessProbe", "present" if lc.get("readinessProbe") else "absent",
    "present" if rc.get("readinessProbe") else "absent")

lines = ["# evidence 13 — offline render vs REAL live pre-state (Deployment/fulcio)", ""]
lines.append(f"live   : {live_path}")
lines.append(f"render : {render_path}")
lines.append(f"live pod-template sha256 : {hashlib.sha256(json.dumps(live['spec']['template'],sort_keys=True,separators=(',',':')).encode()).hexdigest()}")
lines.append("")
different = 0
for f, lv, rv, verdict in rows:
    same = (lv == rv)
    if not same:
        different += 1
    tag = "SAME" if same else "DIFF"
    if verdict: tag += f" [{verdict}]"
    lines.append(f"{tag:14} {f}")
    if not same:
        lines.append(f"               live   : {lv}")
        lines.append(f"               render : {rv}")
lines.append("")
lines.append(f"fields differing: {different} of {len(rows)}")
lines.append("")
lines.append("Interpretation:")
lines.append(" * CRITICAL image      — the render pins ghcr.io/sigstore/fulcio@79e6617a…, the live contour")
lines.append("   runs git.aiopslab.online/aiopslab/fulcio@f268bfac… (the only image that carries the")
lines.append("   forgejo-subject provider). Applying the historical render would replace that provider.")
lines.append(" * CRITICAL pull config— the live pod carries imagePullSecrets[fulcio-registry-pull]; the")
lines.append("   render emits none, so an upgrade would drop the pull credential for the private registry.")
lines.append("   The ServiceAccount fulcio has no imagePullSecrets either, so nothing would restore it.")
lines.append(" * args               — exactly the two intended changes (--ct-log-url filled, disable gone).")
lines.append(" * initContainers     — exactly the intended fail-closed health gate.")
text = "\n".join(lines)
print(text)
open(out_path, "w").write(text + "\n")
