#!/usr/bin/env python3
"""P8C #327 - READ-ONLY precondition: is the live contour still the pre-state the
package was cut from, or is it exactly the forward state the package would create,
or has it drifted?

Every call is `kubectl get`. No apply, no patch, no delete, no rollout, no exec.
Secrets are never read: only `-o name` existence checks are issued for the two CT
Secret names, because a rollback must prove it did NOT delete the log key.

The expected forward state is not retyped here: it is derived by applying the
committed `limited-fulcio-patch.json` / `limited-fulcio-config-merge.json` to the
SAVED pre-state objects. That way the precondition is bound to the exact artifacts
that would be admitted, and a change to the package or to the cluster shows up as
DRIFT instead of being silently tolerated.

Exit codes (stable contract, used by rollback_fulcio_ct.py):
   0  PRE_STATE      live == saved pre-state. Forward change is not applied; a
                     rollback would be a no-op and is refused.
  10  FORWARD_STATE  live == the state the package produces. Rollback may proceed.
  11  ROLLED_BACK    live == saved pre-state PLUS the preserved CT key secrets, i.e.
                     the expected outcome of a rollback that must not delete the
                     log key. Only reachable after rollback_fulcio_ct.py has run.
  20  DRIFT          anything else, with the differing fields listed. Do not touch.
   1  ERROR          a required read failed (no cluster access, missing object).
"""
import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys

import yaml

GATE_NAME = "verify-ctlog-get-roots"
WAIT_NAME = "check-ctlog-health"
CT_URL = "http://ctlog.sigstore.svc/sigstorescaffolding"
CT_SECRET_NAMES = ("ctlog-secret", "ctlog-public-key")
NS = "sigstore"
# Anchors of the saved pre-state (10-live-rollback-anchors.txt in #324). Any change
# here is drift, regardless of which state the Fulcio deployment is in.
PRE_ANCHORS = {
    "current.json": "7f81cd9e2c1f79e80e569735acd94837ae08c7f01c9540fc8ea8293b2b650c43",
    "v1.fulcio-intermediate.pem": "97ee4ce723b365edb9df6b236da481d8eff4e2ead33207d452d295e2330eb091",
    "v1.fulcio-root.pem": "f38e7fe6c8e11b24300624ba9591a4c3a455bbf600ebf7ebb9f2f5144312068c",
    "v1.manifest.json": "57ecb4c852ead3fb08f1247063cfebc24eab5e7419fd4f2ac9d2448f67cfec31",
    "v1.rekor.pem": "e5b443f022fdb510593a0c18899c42077bee11f0d534170042d366e3d66ca39d",
}
PRE_POD_TEMPLATE_SHA = "a8bbe6526cd4a08b91e59812d018e17b296858dac70450f3df0e1b1d3e271db4"
PRE_CONFIG_SHA = "e39bece171465ad30daaef8850c3ee84858be568da2a53f6bd76388fc8d1a145"


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def template_sha(template):
    return sha256_bytes(json.dumps(template, sort_keys=True, separators=(",", ":")).encode())


def apply_json_patch(obj, patch):
    """Only the operations this package actually uses, but applied strictly:
    a path that does not exist for `replace` is an error, never a silent skip."""
    out = copy.deepcopy(obj)
    for op in patch:
        node = out
        parts = [p for p in op["path"].split("/")[1:]]
        for p in parts[:-1]:
            node = node[int(p)] if isinstance(node, list) else node[p]
        last = parts[-1]
        if op["op"] == "replace":
            if isinstance(node, list):
                node[int(last)] = copy.deepcopy(op["value"])
            elif last in node:
                node[last] = copy.deepcopy(op["value"])
            else:
                raise SystemExit(f"preflight: replace path not found: {op['path']}")
        elif op["op"] == "add":
            if isinstance(node, list):
                node.insert(int(last), copy.deepcopy(op["value"]))
            else:
                node[last] = copy.deepcopy(op["value"])
        elif op["op"] == "remove":
            if isinstance(node, list):
                node.pop(int(last))
            else:
                node.pop(last, None)
        else:
            raise SystemExit(f"preflight: unsupported op {op['op']}")
    return out


class Kubectl:
    def __init__(self, cmd):
        self.cmd = cmd.split()

    def run(self, *args):
        r = subprocess.run(self.cmd + list(args), capture_output=True, text=True, timeout=120)
        return r

    def get_json(self, *args):
        r = self.run("get", *args)
        if r.returncode != 0:
            raise RuntimeError(f"kubectl get {' '.join(args)}: {r.stderr.strip()[:300]}")
        return json.loads(r.stdout)

    def exists(self, kind, name, ns=NS):
        r = self.run("get", kind, name, "-n", ns, "--ignore-not-found", "-o", "name")
        if r.returncode != 0:
            raise RuntimeError(f"kubectl get {kind}/{name}: {r.stderr.strip()[:300]}")
        return r.stdout.strip() != ""


def ct_objects(path):
    return [d for d in yaml.safe_load_all(open(path)) if d]


class State:
    def __init__(self, deployment, config_cm, anchors_cm, ct_present, secrets_present):
        self.deployment = deployment
        self.config_cm = config_cm
        self.anchors_cm = anchors_cm
        self.ct_present = ct_present
        self.secrets_present = secrets_present

    @property
    def template(self):
        return self.deployment["spec"]["template"]

    @property
    def pod_spec(self):
        return self.template["spec"]

    @property
    def args(self):
        return self.pod_spec["containers"][0]["args"]

    @property
    def init_names(self):
        return [i["name"] for i in self.pod_spec.get("initContainers") or []]

    @property
    def config_bytes(self):
        return self.config_cm["data"]["config.json"]

    def summary(self):
        return {
            "revision": self.deployment["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision"),
            "pod_template_sha256": template_sha(self.template),
            "image": self.pod_spec["containers"][0]["image"],
            "imagePullSecrets": [s.get("name") for s in self.pod_spec.get("imagePullSecrets") or []],
            "args": self.args,
            "initContainers": self.init_names,
            "config_json_sha256": sha256_bytes(self.config_bytes.encode()),
            "oidc_type": list(json.loads(self.config_bytes)["OIDCIssuers"].values())[0].get("Type"),
            "ct_objects_present": sorted(f"{k}/{n}" for k, n, _ in self.ct_present),
            "ct_secrets_present": sorted(self.secrets_present),
            "anchors": {k: sha256_bytes(v.encode()) for k, v in sorted(self.anchors_cm["data"].items())},
        }


def read_live(kb, ct_paths):
    dep = kb.get_json("deployment", "fulcio", "-n", NS, "-o", "json")
    cfg = kb.get_json("configmap", "fulcio-config", "-n", NS, "-o", "json")
    anchors = kb.get_json("configmap", "trust-anchors", "-n", NS, "-o", "json")
    present = []
    for d in ct_objects(ct_paths):
        kind = d["kind"].lower()
        name = d["metadata"]["name"]
        ns = d["metadata"].get("namespace", NS)
        if kb.exists(kind, name, ns):
            present.append((kind, name, ns))
    secrets_present = [s for s in CT_SECRET_NAMES if kb.exists("secret", s)]
    return State(dep, cfg, anchors, present, secrets_present)


def load_saved(pre_dir):
    dep = json.load(open(os.path.join(pre_dir, "fulcio-deployment.json")))
    cfg = json.load(open(os.path.join(pre_dir, "fulcio-config-cm.json")))
    anchors = json.load(open(os.path.join(pre_dir, "trust-anchors-cm.json")))
    return State(dep, cfg, anchors, [], [])


def expected_forward(saved, package_dir):
    patch = json.load(open(os.path.join(package_dir, "limited-fulcio-patch.json")))
    merge = json.load(open(os.path.join(package_dir, "limited-fulcio-config-merge.json")))
    dep = apply_json_patch(saved.deployment, patch)
    cfg = copy.deepcopy(saved.config_cm)
    cfg.setdefault("data", {}).update(merge["data"])
    names = [(d["kind"].lower(), d["metadata"]["name"], d["metadata"].get("namespace", NS))
             for d in ct_objects(os.path.join(package_dir, "limited-ct-objects.yaml"))]
    return State(dep, cfg, copy.deepcopy(saved.anchors_cm), names, list(CT_SECRET_NAMES))


def compare(saved, expected, live, package_dir):
    """Return (state, diffs). state is PRE_STATE / FORWARD_STATE / DRIFT."""
    pre = saved.summary()
    fwd = expected.summary()
    got = live.summary()

    def diff_against(target):
        out = []
        for key in ("pod_template_sha256", "image", "imagePullSecrets", "args",
                    "initContainers", "config_json_sha256", "oidc_type"):
            if got[key] != target[key]:
                out.append((key, target[key], got[key]))
        if got["ct_objects_present"] != target["ct_objects_present"]:
            out.append(("ct_objects", target["ct_objects_present"], got["ct_objects_present"]))
        if got["anchors"] != target["anchors"]:
            out.append(("anchors", target["anchors"], got["anchors"]))
        return out

    pre_diff = diff_against(pre)
    fwd_diff = diff_against(fwd)
    # the saved snapshot itself must still be the documented one
    if pre["pod_template_sha256"] != PRE_POD_TEMPLATE_SHA:
        raise SystemExit(f"preflight: saved deployment template sha {pre['pod_template_sha256']} "
                         f"!= documented {PRE_POD_TEMPLATE_SHA}: the saved object is not the pre-state")
    if pre["config_json_sha256"] != PRE_CONFIG_SHA:
        raise SystemExit(f"preflight: saved config.json sha {pre['config_json_sha256']} "
                         f"!= documented {PRE_CONFIG_SHA}")
    if pre["anchors"] != PRE_ANCHORS:
        raise SystemExit("preflight: saved trust-anchors do not match the documented pre-state anchors")

    if not pre_diff and not got["ct_secrets_present"]:
        return "PRE_STATE", []
    if not pre_diff and sorted(got["ct_secrets_present"]) == sorted(CT_SECRET_NAMES):
        return "ROLLED_BACK", []
    if not fwd_diff:
        return "FORWARD_STATE", []
    diffs = [{"source": "vs_pre", "field": f, "expected": e, "live": g} for f, e, g in pre_diff]
    diffs += [{"source": "vs_forward", "field": f, "expected": e, "live": g} for f, e, g in fwd_diff]
    return "DRIFT", diffs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pre-dir", required=True, help="dir with saved fulcio-deployment.json, fulcio-config-cm.json, trust-anchors-cm.json")
    ap.add_argument("--package-dir", required=True, help="dir with the derived limited-* artifacts")
    ap.add_argument("--kubectl", default="kubectl", help="kubectl command prefix (overridden by the offline test)")
    ap.add_argument("--expect", default="auto", choices=["auto", "pre", "forward", "rolled_back"],
                    help="require a specific state (pre|forward); auto = report only")
    ap.add_argument("--json-out", help="write the summary + verdict as JSON here")
    a = ap.parse_args()

    kb = Kubectl(a.kubectl)
    try:
        saved = load_saved(a.pre_dir)
        expected = expected_forward(saved, a.package_dir)
        live = read_live(kb, os.path.join(a.package_dir, "limited-ct-objects.yaml"))
    except Exception as e:  # noqa: BLE001 - any failed read is a hard error, never a guess
        print(f"PREFLIGHT=ERROR  {e}")
        return 1

    state, diffs = compare(saved, expected, live, a.package_dir)
    print(f"# preflight (read-only) — live vs saved pre-state {a.pre_dir}")
    for k, v in live.summary().items():
        print(f"live.{k:22s}: {v}")
    print()
    for d in diffs:
        print(f"DIFF[{d['source']}] {d['field']}")
        print(f"  expected: {json.dumps(d['expected'], ensure_ascii=False)}")
        print(f"  live    : {json.dumps(d['live'], ensure_ascii=False)}")
    print()
    print(f"PREFLIGHT={state}")
    if a.json_out:
        json.dump({"state": state, "diffs": diffs, "live": live.summary()},
                  open(a.json_out, "w"), indent=2, ensure_ascii=False)

    rc = {"PRE_STATE": 0, "FORWARD_STATE": 10, "ROLLED_BACK": 11, "DRIFT": 20}[state]
    if a.expect == "pre" and state != "PRE_STATE":
        print(f"EXPECT=pre violated (state={state})")
        return 20 if state == "DRIFT" else 2
    if a.expect == "forward" and state != "FORWARD_STATE":
        print(f"EXPECT=forward violated (state={state})")
        return 20 if state == "DRIFT" else 2
    if a.expect == "rolled_back" and state != "ROLLED_BACK":
        print(f"EXPECT=rolled_back violated (state={state})")
        return 20 if state == "DRIFT" else 2
    return rc


if __name__ == "__main__":
    sys.exit(main())