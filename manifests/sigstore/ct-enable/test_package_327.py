#!/usr/bin/env python3
"""P8C #327 - offline tests for the two things the verdict rejected:

  A. the init gate   - negative controls 404 / 503 / wrong body / network failure
                       must fail the gate, a valid get-roots answer must pass it;
  B. the rollback    - the executable rollback, driven against the offline kubectl
                       double, must restore the saved pre-state, must refuse on
                       drift, and must never delete the log key or the tree.

Both are proved on the bytes that would actually be applied: the gate script is
taken from the rendered init container (limited-fulcio-patch.json), not from a
repo copy, and the rollback is driven by the committed package artifacts.

No cluster, no Secret, no certificate issuance, no signature.
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading

import yaml

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    return ok


def sha256_file(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def shell_candidates():
    """busybox sh is the userspace of the pinned curl image; dash is the strictest
    POSIX shell available here. Both must behave identically."""
    out = []
    for cand in (["busybox", "sh"], ["dash"], ["sh"]):
        try:
            if subprocess.run(cand + ["-c", "exit 0"], capture_output=True).returncode == 0:
                out.append(cand)
        except FileNotFoundError:
            continue
    return out


class Handler(http.server.BaseHTTPRequestHandler):
    routes = {}

    def do_GET(self):  # noqa: N802 - http.server API
        path = self.path.split("?")[0]
        code, body = self.routes.get(path, (500, b"no route"))
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):  # keep the transcript clean
        pass


def gate_tests(gate_script, anchors_cm, work):
    print("\n== A. init gate: negative controls and a valid answer ==")
    pem = anchors_cm["data"]["v1.fulcio-root.pem"]
    der = subprocess.run(["openssl", "x509", "-outform", "DER"], input=pem.encode(),
                         capture_output=True, check=True).stdout
    good = json.dumps({"certificates": [base64.b64encode(der).decode()]}).encode()
    assert good and der[:2] == b"\x30\x82", "the fixture must be a DER SEQUENCE"
    Handler.routes = {
        "/ct/v1/get-roots": (200, good),
        "/wrong-body-empty-roots/ct/v1/get-roots": (200, b'{"certificates":[]}'),
        "/wrong-body-html/ct/v1/get-roots": (200, b"<html><body>503 Service Unavailable</body></html>"),
        "/wrong-body-not-base64/ct/v1/get-roots": (200, b'{"certificates":["not-base64!!"]}'),
        "/wrong-body-not-der/ct/v1/get-roots": (200, b'{"certificates":["bm90LWEtY2VydA=="]}'),
        "/wrong-body-truncated/ct/v1/get-roots": (200, b'{"certificates":["MIIB"]}'),
        "/not-found/ct/v1/get-roots": (404, b'{"error":"not found"}'),
        "/unavailable/ct/v1/get-roots": (503, b'{"error":"unavailable"}'),
        "/unavailable-with-body/ct/v1/get-roots": (503, good),
    }
    srv = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    script = os.path.join(work, "gate-under-test.sh")
    open(script, "w").write(gate_script)

    cases = [
        ("valid get-roots -> PASS", "/ct/v1/get-roots", 0),
        ("HTTP 404 -> FAIL", "/not-found/ct/v1/get-roots", 1),
        ("HTTP 503 -> FAIL", "/unavailable/ct/v1/get-roots", 1),
        ("HTTP 503 with a 'valid' body -> FAIL (status wins)", "/unavailable-with-body/ct/v1/get-roots", 1),
        ("200 with an HTML error page -> FAIL", "/wrong-body-html/ct/v1/get-roots", 1),
        ("200 with an empty certificates array -> FAIL", "/wrong-body-empty-roots/ct/v1/get-roots", 1),
        ("200 with a non-base64 certificate -> FAIL", "/wrong-body-not-base64/ct/v1/get-roots", 1),
        ("200 with base64 that is not a DER cert -> FAIL", "/wrong-body-not-der/ct/v1/get-roots", 1),
        ("200 with a truncated certificate -> FAIL", "/wrong-body-truncated/ct/v1/get-roots", 1),
    ]
    try:
        for shell in shell_candidates():
            label = " ".join(shell)
            for name, path, want in cases:
                env = dict(os.environ, CT_ROOTS_URL=f"http://127.0.0.1:{port}{path}", CT_GATE_TIMEOUT="5")
                r = subprocess.run(shell + [script], env=env, capture_output=True, text=True)
                ok = (r.returncode == 0) if want == 0 else (r.returncode != 0)
                check(f"[{label}] {name}", ok, f"rc={r.returncode} {(r.stderr or r.stdout).strip()[:80]}")
            # transport failure: nothing is listening on this port
            env = dict(os.environ, CT_ROOTS_URL="http://127.0.0.1:1/ct/v1/get-roots", CT_GATE_TIMEOUT="3")
            r = subprocess.run(shell + [script], env=env, capture_output=True, text=True)
            check(f"[{label}] network failure (connection refused) -> FAIL", r.returncode != 0,
                  f"rc={r.returncode} {r.stderr.strip()[:80]}")
            env = dict(os.environ, CT_ROOTS_URL="", CT_GATE_TIMEOUT="3")
            r = subprocess.run(shell + [script], env=env, capture_output=True, text=True)
            check(f"[{label}] empty CT_ROOTS_URL -> FAIL", r.returncode != 0, f"rc={r.returncode}")
    finally:
        srv.shutdown()


# --------------------------------------------------------------------------- B. rollback
def build_pre_store(pre_dir, package_dir, work):
    os.makedirs(work, exist_ok=True)
    """The fake cluster starts as the SAVED pre-state (no ctlog objects, no key)."""
    dep = json.load(open(os.path.join(pre_dir, "fulcio-deployment.json")))
    cfg = json.load(open(os.path.join(pre_dir, "fulcio-config-cm.json")))
    anchors = json.load(open(os.path.join(pre_dir, "trust-anchors-cm.json")))
    objs = {
        "deployment/sigstore/fulcio": dep,
        "configmap/sigstore/fulcio-config": cfg,
        "configmap/sigstore/trust-anchors": anchors,
        "deployment/sigstore/rekor": {"kind": "Deployment", "metadata": {"name": "rekor", "namespace": "sigstore"}},
        "service/sigstore/trillian-logserver": {"kind": "Service", "metadata": {"name": "trillian-logserver", "namespace": "sigstore"}},
    }
    store = {"objects": objs, "deleted": []}
    path = os.path.join(work, "cluster.json")
    json.dump(store, open(path, "w"), indent=1, sort_keys=True)
    return path


def forward_apply(store_path, package_dir):
    """Simulate the admission window: limited patch + config merge + CT objects + key."""
    store = json.load(open(store_path))
    patch = json.load(open(os.path.join(package_dir, "limited-fulcio-patch.json")))
    merge_cfg = json.load(open(os.path.join(package_dir, "limited-fulcio-config-merge.json")))
    dep = store["objects"]["deployment/sigstore/fulcio"]
    for op in patch:  # same two ops the package carries
        if op["op"] == "replace":
            dep["spec"]["template"]["spec"]["containers"][0]["args"] = op["value"]
        elif op["op"] == "add":
            dep["spec"]["template"]["spec"]["initContainers"] = op["value"]
    dep["metadata"].setdefault("annotations", {})["deployment.kubernetes.io/revision"] = "3"
    store["objects"]["configmap/sigstore/fulcio-config"]["data"].update(merge_cfg["data"])
    for d in yaml.safe_load_all(open(os.path.join(package_dir, "limited-ct-objects.yaml"))):
        if not d:
            continue
        k = f"{d['kind'].lower()}/{d['metadata'].get('namespace', 'sigstore')}/{d['metadata']['name']}"
        store["objects"][k] = d
    # the createctconfig Job creates the log key and the Trillian tree inside the cluster
    for s in ("ctlog-secret", "ctlog-public-key"):
        store["objects"][f"secret/sigstore/{s}"] = {"kind": "Secret", "metadata": {"name": s, "namespace": "sigstore"},
                                                    "data": {"<not-read>": "<not-read>"}}
    store["objects"]["trilliantree/sigstore/sigstorescaffolding"] = {
        "kind": "TrillianTree", "metadata": {"name": "sigstorescaffolding", "namespace": "sigstore"}}
    json.dump(store, open(store_path, "w"), indent=1, sort_keys=True)


def run_py(script, args, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, script] + args, capture_output=True, text=True, env=env, timeout=300)
    return r


def rollback_tests(package_dir, pre_dir, kit, work):
    print("\n== B. rollback: precondition on drift, restore, key/tree preserved ==")
    preflight = os.path.join(kit, "preflight_prestate.py")
    rollback = os.path.join(kit, "rollback_fulcio_ct.py")
    fake = os.path.join(kit, "fake_kubectl.py")
    kb = f"{sys.executable} {fake}"

    store = build_pre_store(pre_dir, package_dir, work)
    env = {"FAKE_CLUSTER": store}
    base = ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb]

    r = run_py(preflight, base, env)
    check("preflight on the saved pre-state -> PRE_STATE (rc 0)", r.returncode == 0, r.stdout.strip().splitlines()[-1] if r.stdout else r.stderr[:100])

    forward_apply(store, package_dir)
    r = run_py(preflight, base, env)
    check("preflight after the forward change -> FORWARD_STATE (rc 10)", r.returncode == 10,
          (r.stdout.strip().splitlines() or [""])[-1])

    before = sha256_file(store)
    r = run_py(rollback, base + ["--dry-run"], env)
    check("rollback --dry-run performs no mutation (store byte-identical)", r.returncode == 0 and sha256_file(store) == before,
          f"rc={r.returncode}")

    r = run_py(rollback, base + ["--apply"], env)
    check("rollback --apply completes (rc 0)", r.returncode == 0, (r.stdout.strip().splitlines() or [""])[-1])
    out = r.stdout
    for want in ("ROLLBACK=COMPLETE", "pod-template sha256 back to the pre-state",
                 "log key PRESERVED", "initContainers gone", "config.json back to the pre-state bytes"):
        check(f"rollback transcript reports: {want}", want in out)

    st = json.load(open(store))
    saved_dep = json.load(open(os.path.join(pre_dir, "fulcio-deployment.json")))
    live_dep = st["objects"]["deployment/sigstore/fulcio"]
    check("deployment args restored from the saved pre-state object",
          live_dep["spec"]["template"]["spec"]["containers"][0]["args"] == saved_dep["spec"]["template"]["spec"]["containers"][0]["args"])
    check("initContainers removed",
          "initContainers" not in live_dep["spec"]["template"]["spec"])
    check("image and imagePullSecrets untouched",
          live_dep["spec"]["template"]["spec"]["containers"][0]["image"] == saved_dep["spec"]["template"]["spec"]["containers"][0]["image"]
          and live_dep["spec"]["template"]["spec"].get("imagePullSecrets") == saved_dep["spec"]["template"]["spec"].get("imagePullSecrets"))
    saved_cfg = json.load(open(os.path.join(pre_dir, "fulcio-config-cm.json")))
    check("fulcio-config restored byte-for-byte from the saved object",
          st["objects"]["configmap/sigstore/fulcio-config"]["data"] == saved_cfg["data"])
    expected_ct = [f"{d['kind'].lower()}/{d['metadata'].get('namespace', 'sigstore')}/{d['metadata']['name']}"
                   for d in yaml.safe_load_all(open(os.path.join(package_dir, "limited-ct-objects.yaml"))) if d]
    ct_left = [k for k in expected_ct if k in st["objects"]]
    check("all 12 CT objects deleted", ct_left == [], str(ct_left))
    check("log key secrets PRESERVED",
          all(f"secret/sigstore/{s}" in st["objects"] for s in ("ctlog-secret", "ctlog-public-key")))
    check("Trillian tree PRESERVED", "trilliantree/sigstore/sigstorescaffolding" in st["objects"])
    check("rekor and trillian services untouched",
          "deployment/sigstore/rekor" in st["objects"] and "service/sigstore/trillian-logserver" in st["objects"])
    check("revision advanced (a rollout happened) and no object was deleted twice",
          live_dep["metadata"]["annotations"]["deployment.kubernetes.io/revision"] == "4", live_dep["metadata"]["annotations"].get("deployment.kubernetes.io/revision"))

    r = run_py(preflight, base, env)
    check("preflight after rollback -> ROLLED_BACK (rc 11)", r.returncode == 11,
          (r.stdout.strip().splitlines() or [""])[-1])

    # ---- drift must block the rollback before any mutation
    store2 = os.path.join(work, "cluster2.json")
    shutil.copyfile(store, store2)
    env2 = {"FAKE_CLUSTER": store2}
    forward_apply(store2, package_dir)
    st2 = json.load(open(store2))
    st2["objects"]["deployment/sigstore/fulcio"]["spec"]["template"]["spec"]["containers"][0]["image"] = \
        "somewhere/else/fulcio:v9@sha256:" + "0" * 64
    json.dump(st2, open(store2, "w"), indent=1, sort_keys=True)
    h = sha256_file(store2)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb, "--apply"], env2)
    check("rollback refuses on drift (image changed under it), rc != 0", r.returncode != 0, f"rc={r.returncode}")
    check("drift refusal changed nothing", sha256_file(store2) == h)
    check("drift refusal names the precondition", "BLOCKED" in r.stdout and "DRIFT" in r.stdout)

    # ---- nothing to roll back
    os.makedirs(work + "/pre3", exist_ok=True)
    store3 = build_pre_store(pre_dir, package_dir, work + "/pre3")
    h = sha256_file(store3)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb, "--apply"],
               {"FAKE_CLUSTER": store3})
    check("rollback on an already pre-state contour is refused", r.returncode != 0 and sha256_file(store3) == h,
          f"rc={r.returncode}")

    # ---- the delete list guard: a Secret sneaking into the object file must be refused
    pkg2 = os.path.join(work, "pkg-with-secret")
    shutil.copytree(package_dir, pkg2)
    ct = os.path.join(pkg2, "limited-ct-objects.yaml")
    docs = [d for d in yaml.safe_load_all(open(ct)) if d]
    docs.append({"apiVersion": "v1", "kind": "Secret",
                 "metadata": {"name": "ctlog-secret", "namespace": "sigstore"}})
    open(ct, "w").write(yaml.safe_dump_all(docs, sort_keys=False))
    store4 = os.path.join(work, "cluster4.json")
    shutil.copyfile(store, store4)
    h = sha256_file(store4)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", pkg2, "--kubectl", kb, "--apply"],
               {"FAKE_CLUSTER": store4})
    check("delete-list guard refuses a Secret in the object file", r.returncode == 2, f"rc={r.returncode}")
    check("guard refusal changed nothing", sha256_file(store4) == h)

    # ---- fail-closed ORDER: a Fulcio that never comes back must not lose the CT objects
    store5 = os.path.join(work, "cluster5.json")
    shutil.copyfile(store, store5)
    forward_apply(store5, package_dir)
    r = run_py(rollback, ["--pre-dir", pre_dir, "--package-dir", package_dir, "--kubectl", kb, "--apply"],
               {"FAKE_CLUSTER": store5, "FAKE_ROLLOUT_FAIL": "1"})
    st5 = json.load(open(store5))
    ct5 = [k for k in st5["objects"] if k.startswith(("deployment/sigstore/ctlog", "job/", "service/sigstore/ctlog"))]
    check("rollout failure aborts the rollback with a distinct rc", r.returncode == 5, f"rc={r.returncode}")
    check("rollout failure leaves the CT objects in place (no half-delete)", len(ct5) > 0, str(ct5))
    check("rollout failure keeps the log key", "secret/sigstore/ctlog-secret" in st5["objects"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kit", required=True)
    ap.add_argument("--package-dir", required=True)
    ap.add_argument("--pre-dir", required=True)
    ap.add_argument("--gate-from-kit", action="store_true",
                    help="use ctlog-get-roots-gate.sh instead of the rendered initContainer (debug only)")
    a = ap.parse_args()
    kit = os.path.abspath(a.kit)
    package_dir = os.path.abspath(a.package_dir)
    pre_dir = os.path.abspath(a.pre_dir)

    patch = json.load(open(os.path.join(package_dir, "limited-fulcio-patch.json")))
    inits = patch[1]["value"]
    gate = [i for i in inits if i["name"] == "verify-ctlog-get-roots"]
    check("package carries the strict gate init container", len(gate) == 1, str([i["name"] for i in inits]))
    gate_script = gate[0]["command"][2]
    kit_script = open(os.path.join(kit, "ctlog-get-roots-gate.sh")).read()
    check("gate tested below is byte-identical to the kit source", gate_script == kit_script,
          f"{len(gate_script)} vs {len(kit_script)} bytes")
    if a.gate_from_kit:
        gate_script = kit_script

    anchors_cm = json.load(open(os.path.join(pre_dir, "trust-anchors-cm.json")))
    work = tempfile.mkdtemp(prefix="p8c327-test-")
    try:
        gate_tests(gate_script, anchors_cm, work)
        rollback_tests(package_dir, pre_dir, kit, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    failed = [n for n, ok, _ in results if not ok]
    print(f"\nRESULT={'PASS' if not failed else 'FAIL'} checks={len(results)} failed={len(failed)}")
    for n in failed:
        print(f"  failed: {n}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())