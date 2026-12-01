#!/usr/bin/env python3
"""P8C #320 — offline verification of the PREPARED (not applied) sigstore diffs.

What it proves, without touching any cluster:

  1. baseline pin           — the approved spec file equals the recorded sha256;
  2. 320a / 320b apply      — each patch applies cleanly on the baseline, alone
                              and together (`git apply --check`);
  3. absence is reproducible— the UNPATCHED render has an EMPTY --ct-log-url and
                              no ctlog workload at all, i.e. the live-contour
                              observation is reproduced from the approved spec;
  4. CT enabled             — after 320a+320b the render carries a ctlog
                              Deployment/Service/Job in ns sigstore with digest-
                              pinned images, Fulcio gets
                              --ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding
                              and a fail-closed ctlog health initContainer;
  5. SAN contract           — fulcio config renders Type=forgejo-subject with the
                              three exact pinned literals;
  6. rollback               — `git apply -R` both patches returns the render to
                              byte-identical baseline (no residue).

Exit code 0 == every check PASS. Nothing here reads a Secret, issues a
certificate, signs, pushes or deploys.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile

BASELINE_SHA256 = "4a9106a4ccd0e05eb9b89f164553fa05a6ec123a3573b677e03f177e93808ea4"
BASELINE_BLOB = "37ad5534734a397805143835147c0711531b2ac2"
BASELINE_COMMIT = "2dcc9ddcb09b47cf7328bcfd16df2cdb765cae2c"
CHART = "sigstore/scaffold"
CHART_VERSION = "0.6.125"
VALUES_PATH = "manifests/sigstore/values.yaml"

CT_URL = "http://ctlog.sigstore.svc/sigstorescaffolding"
EXPECTED = {
    "Type": "forgejo-subject",
    "Subject": "repo:aiopslab/otus-diplom:ref:refs/heads/main",
    "Workflow": "p8c-portal-forgejo-release.yml",
    "WorkflowRef": "aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main",
}

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    return ok


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def render(chart_dir, values_file, ns="sigstore"):
    r = run(["helm", "template", "sigstore", chart_dir, "-n", ns, "-f", values_file])
    if r.returncode != 0:
        raise SystemExit(f"helm template failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


def docs(text):
    import yaml
    return [d for d in yaml.safe_load_all(text) if d]


def normalized(text):
    """Render comparison key.

    The scaffold chart generates RANDOM values for Secret payloads (mysql/rekor
    passwords), so a byte comparison of two renders is not meaningful. Secrets
    are redacted and the document set is keyed by (kind, namespace, name).
    """
    out = {}
    for d in docs(text):
        meta = d.get("metadata", {})
        key = (d.get("kind"), meta.get("namespace", ""), meta.get("name", ""))
        body = json.loads(json.dumps(d, default=str))
        if body.get("kind") == "Secret":
            body["data"] = {k: "<redacted>" for k in (body.get("data") or {})}
            body["stringData"] = {k: "<redacted>" for k in (body.get("stringData") or {})}
        # chart-managed checksum annotations differ only via the random Secret
        body.get("metadata", {}).pop("annotations", None)
        out[key] = json.dumps(body, sort_keys=True)
    return out


def by_kind_name(ds, kind, name):
    return [d for d in ds if d.get("kind") == kind and d.get("metadata", {}).get("name") == name]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, help="path to the approved manifests/sigstore/values.yaml")
    ap.add_argument("--patch-dir", required=True, help="directory holding 320a/320b patch files")
    ap.add_argument("--chart", help="path to an already extracted scaffold-0.6.125 chart dir")
    ap.add_argument("--keep", action="store_true", help="keep the temp workdir")
    a = ap.parse_args()

    work = tempfile.mkdtemp(prefix="p8c320-")
    chart = a.chart
    if not chart:
        repo = os.path.join(work, "chartrepo")
        os.makedirs(repo)
        run(["helm", "repo", "add", "sigstore", "https://sigstore.github.io/helm-charts"])
        run(["helm", "repo", "update", "sigstore"])
        r = run(["helm", "pull", CHART, "--version", CHART_VERSION, "--untar", "--untardir", repo])
        if r.returncode != 0:
            raise SystemExit(f"helm pull failed:\n{r.stdout}\n{r.stderr}")
        chart = os.path.join(repo, "scaffold")
    print(f"# chart: {chart}  version={CHART_VERSION}")
    cy = open(os.path.join(chart, "Chart.yaml")).read()
    check("chart version is the pinned 0.6.125", re.search(r"^version:\s*0\.6\.125\s*$", cy, re.M) is not None)

    # ---- 1. baseline pin
    got = sha256(a.baseline)
    check("baseline spec sha256 == pinned value", got == BASELINE_SHA256, f"{got[:16]}… vs {BASELINE_SHA256[:16]}…")

    # ---- 2. patches apply cleanly (alone and together)
    repo = os.path.join(work, "repo")
    os.makedirs(os.path.join(repo, "manifests", "sigstore"))
    run(["git", "init", "-q"], cwd=repo)
    tgt = os.path.join(repo, VALUES_PATH)
    shutil.copyfile(a.baseline, tgt)
    run(["git", "add", "-A"], cwd=repo)
    pa = os.path.join(a.patch_dir, "320a-ct-enable.patch")
    pb = os.path.join(a.patch_dir, "320b-fulcio-forgejo-subject.patch")
    for name, p in (("320a", pa), ("320b", pb)):
        r = run(["git", "apply", "--check", "-v", p], cwd=repo)
        check(f"{name} applies on baseline (git apply --check)", r.returncode == 0, (r.stderr or "").strip()[:120])
    r = run(["git", "apply", "--check", pa, pb], cwd=repo)
    check("320a+320b apply together", r.returncode == 0, (r.stderr or "").strip()[:120])

    # ---- 3. baseline render: absence of CT is reproducible
    base_render = render(chart, a.baseline)
    bds = docs(base_render)
    ful = by_kind_name(bds, "Deployment", "fulcio")[0]
    fargs = ful["spec"]["template"]["spec"]["containers"][0]["args"]
    check("UNPATCHED render: --ct-log-url is empty (CT disabled)", "--ct-log-url=" in fargs, str([x for x in fargs if "ct-log" in x]))
    check("UNPATCHED render: no ctlog workload exists", not [d for d in bds if "ctlog" in (d.get("metadata", {}).get("name") or "")])
    cfg_cm = by_kind_name(bds, "ConfigMap", "fulcio-config")[0]
    base_cfg = json.loads(cfg_cm["data"]["config.json"])
    base_type = list(base_cfg["OIDCIssuers"].values())[0]["Type"]
    check("UNPATCHED render: issuer Type is github-workflow (SAN not issuable)", base_type == "github-workflow", base_type)

    # ---- 4/5. patched render
    r = run(["git", "apply", pa, pb], cwd=repo)
    if r.returncode != 0:
        raise SystemExit(f"git apply failed:\n{r.stderr}")
    patched_values = os.path.join(work, "values-patched.yaml")
    shutil.copyfile(tgt, patched_values)
    prender = render(chart, patched_values)
    pds = docs(prender)

    ct_d = by_kind_name(pds, "Deployment", "ctlog")
    check("ctlog Deployment rendered in ns sigstore", len(ct_d) == 1 and ct_d[0]["metadata"]["namespace"] == "sigstore")
    if ct_d:
        c = ct_d[0]["spec"]["template"]["spec"]["containers"][0]
        check("ctlog image is digest-pinned", "@sha256:" in c["image"], c["image"])
        vols = ct_d[0]["spec"]["template"]["spec"].get("volumes", [])
        check("ctlog reads its key/config from Secret ctlog-secret", any(v.get("secret", {}).get("secretName") == "ctlog-secret" for v in vols))
    ct_s = by_kind_name(pds, "Service", "ctlog")
    check("ctlog Service rendered (port 80 -> 6962)",
          len(ct_s) == 1 and ct_s[0]["spec"]["ports"][0] == {"name": "6962-tcp", "port": 80, "protocol": "TCP", "targetPort": 6962})

    ful = by_kind_name(pds, "Deployment", "fulcio")[0]
    spec = ful["spec"]["template"]["spec"]
    fargs = spec["containers"][0]["args"]
    check("Fulcio gets non-empty --ct-log-url", f"--ct-log-url={CT_URL}" in fargs, str([x for x in fargs if "ct-log" in x]))
    check("Fulcio no longer passes an empty --ct-log-url", "--ct-log-url=" not in fargs)
    inits = spec.get("initContainers", [])
    check("fail-closed ctlog health initContainer present", any(i["name"] == "check-ctlog-health" for i in inits),
          ",".join(i["name"] for i in inits))

    jobs = {d["metadata"]["name"]: d for d in pds if d.get("kind") == "Job"}
    cc = jobs.get("sigstore-ctlog-createctconfig")
    check("createctconfig Job rendered", cc is not None)
    if cc:
        args = cc["spec"]["template"]["spec"]["containers"][0]["args"]
        want = ["--log-prefix=sigstorescaffolding", "--trillian-server=trillian-logserver.sigstore:8091",
                "--pubkeysecret=ctlog-public-key", "--secret=ctlog-secret", "--configmap=ctlog-config"]
        for w in want:
            check(f"createctconfig arg {w}", w in args)

    cfg_cm = by_kind_name(pds, "ConfigMap", "fulcio-config")[0]
    cfg = json.loads(cfg_cm["data"]["config.json"])
    iss = list(cfg["OIDCIssuers"].values())
    check("exactly one OIDC issuer configured", len(iss) == 1)
    iss = iss[0]
    for k, v in EXPECTED.items():
        check(f"fulcio config {k} == pinned literal", iss.get(k) == v, str(iss.get(k))[:70])
    check("fulcio config issuer URL unchanged", iss.get("IssuerURL") == "https://git.aiopslab.online/api/actions")
    check("fulcio config audience unchanged", iss.get("ClientID") == "sigstore")

    # the committed target config must be exactly what the chart renders
    target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fulcio-config.forgejo-subject.json")
    if os.path.exists(target):
        want_cfg = json.load(open(target))
        check("rendered config.json equals fulcio-config.forgejo-subject.json", cfg == want_cfg)
    else:
        check("fulcio-config.forgejo-subject.json present next to the harness", False, target)

    # ---- 6. rollback
    r = run(["git", "apply", "-R", pa, pb], cwd=repo)
    check("reverse-apply (rollback) succeeds", r.returncode == 0, (r.stderr or "").strip()[:120])
    back = os.path.join(work, "values-rolledback.yaml")
    shutil.copyfile(tgt, back)
    check("rolled-back file is byte-identical to baseline", sha256(back) == BASELINE_SHA256)
    check("rolled-back render is structurally identical to the baseline render",
          normalized(render(chart, back)) == normalized(base_render),
          "Secrets redacted; document set compared by kind/namespace/name")

    failed = [n for n, ok, _ in results if not ok]
    print()
    print(f"RESULT={'PASS' if not failed else 'FAIL'} checks={len(results)} failed={len(failed)}")
    if failed:
        for n in failed:
            print(f"  failed: {n}")
    if not a.keep:
        shutil.rmtree(work, ignore_errors=True)
    else:
        print(f"workdir kept: {work}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
