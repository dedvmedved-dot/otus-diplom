#!/usr/bin/env python3
"""Reproduce the two PR #308 review #312 counterexamples against two trees.

  --baseline DIR   start HEAD of this round (60f7f074, pre-fix)
  --fixed DIR      the same branch after the fix

Case 1 (review item 1): `EXPECTED_IMAGE=` (empty, set in the environment) while
`--expected-image` carries the fixture image and `--pre-manifest` is the same
fixture. The CLI used to overwrite the environment value before the manifest
cross-check, so the contradiction disappeared and the Secret was deleted.
Expected after the fix: `17 expected-state-conflict`, `secret=kept`, zero calls.
1b/1c do the same for the template sha256 and for the pull-secret list.

Case 2 (review item 2): the expected and the read-back image are the valid
fixture digest plus one trailing LF (template sha256 recomputed), no
`--pre-manifest`. `^...$` + `.match()` used to accept that; `fullmatch` must
reject it: `13 image-digest-invalid`, `secret=kept`, no DELETE sent.

No cluster, no mutations: `kubectl` is a stub that only records argv and echoes
a configured Deployment back for `get deployment`.

Run:
  python3 repro_307_r4.py --baseline /tmp/307r4-baseline --fixed /root/otus-314
"""

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

STUB_KUBECTL = r'''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["STUB_CONFIG"], encoding="utf-8") as fh:
    cfg = json.load(fh)
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": argv}) + "\n")
if "get" in argv and "deployment" in argv:
    sys.stdout.write(json.dumps(cfg["deployment"]) + "\n")
sys.exit(0)
'''


class Tree:
    def __init__(self, root: pathlib.Path, tmp: pathlib.Path):
        self.root = root
        self.script = root / "ops" / "fulcio" / "rollback.sh"
        self.helper = root / "ops" / "fulcio" / "fulcio_rollback_state.py"
        self.fixture = root / "tests" / "fulcio" / "fixtures" / "fulcio-deploy-pre-304.yaml"
        self.tmp = tmp
        self.tmp.mkdir(parents=True, exist_ok=True)
        stub = self.tmp / "kubectl"
        stub.write_text(STUB_KUBECTL, encoding="utf-8")
        stub.chmod(0o755)

    # ------------------------------------------------------------------ helpers
    def expectations(self, manifest):
        out = subprocess.run([sys.executable, str(self.helper), "expected",
                              "--manifest", str(manifest)],
                             capture_output=True, text=True)
        if out.returncode != 0:
            raise SystemExit("cannot derive expectations: %s" % out.stderr)
        result = {}
        for line in out.stdout.splitlines():
            key, _, value = line.partition("=")
            result[key] = value
        return result

    def template(self, manifest):
        code = ("import json,sys,yaml;"
                "print(json.dumps(yaml.safe_load(open(sys.argv[1]))['spec']['template']))")
        out = subprocess.run([sys.executable, "-c", code, str(manifest)],
                             capture_output=True, text=True)
        return json.loads(out.stdout)

    def manifest_with_secret(self):
        import yaml
        doc = yaml.safe_load(self.fixture.read_text(encoding="utf-8"))
        doc["spec"]["template"]["spec"]["imagePullSecrets"] = [{"name": "fulcio-registry-pull"}]
        path = self.tmp / "pre-with-secret.yaml"
        path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
        return path

    def deployment(self, image=None):
        template = self.template(self.fixture)
        if image is not None:
            for container in template["spec"]["containers"]:
                if container.get("name") == "fulcio":
                    container["image"] = image
                    break
        return {"apiVersion": "apps/v1", "kind": "Deployment",
                "metadata": {"name": "fulcio", "namespace": "sigstore",
                             "annotations": {"deployment.kubernetes.io/revision": "3"}},
                "spec": {"template": template}}

    def template_sha(self, deployment):
        out = subprocess.run([sys.executable, str(self.helper), "template-sha256",
                              "--deployment-json", "-"],
                             input=json.dumps(deployment), capture_output=True, text=True)
        if out.returncode != 0:
            raise SystemExit("cannot hash template: %s" % out.stderr)
        return out.stdout.strip()

    def run(self, env_expectations, argv=(), manifest=None, deployment=None):
        cfg_path = self.tmp / "cfg.json"
        log_path = self.tmp / "calls.jsonl"
        cfg_path.write_text(json.dumps({"deployment": deployment}), encoding="utf-8")
        log_path.write_text("", encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": "/root", "TZ": "UTC",
               "KUBECTL": str(self.tmp / "kubectl"),
               "STUB_CONFIG": str(cfg_path), "STUB_LOG": str(log_path),
               "HELPER": str(self.helper), "WAIT_BUDGET_SECONDS": "30"}
        if manifest is not None:
            env["PRE_MANIFEST"] = str(manifest)
        env.update(env_expectations)
        proc = subprocess.run(["bash", str(self.script), *argv], env=env,
                              capture_output=True, text=True, timeout=180)
        calls = [json.loads(line)["argv"] for line in
                 log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        labels = []
        for call in calls:
            if "rollout" in call and "undo" in call:
                labels.append("undo")
            elif "apply" in call:
                labels.append("apply")
            elif "rollout" in call and "status" in call:
                labels.append("status")
            elif "get" in call:
                labels.append("get")
            elif "delete" in call:
                labels.append("delete")
            else:
                labels.append("other")
        return proc, labels, calls


def report(tree, proc, labels):
    last = [line for line in proc.stdout.splitlines() if "RESULT=" in line]
    print("  tree        : %s" % tree.root)
    print("  exit        : %s" % proc.returncode)
    print("  kubectl     : %s" % (labels or "[] (no calls)"))
    print("  RESULT line : %s" % (last[-1] if last else "<none>"))
    for line in proc.stdout.splitlines():
        if line.startswith("VERDICT=") or line.startswith("CHECK image"):
            print("  verify      : %s" % line)
    noise = [line for line in proc.stderr.splitlines() if line.strip()]
    if noise:
        print("  stderr      : %s" % " | ".join(noise[:3]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, type=pathlib.Path)
    ap.add_argument("--fixed", required=True, type=pathlib.Path)
    args = ap.parse_args()

    tmp_root = pathlib.Path(tempfile.mkdtemp(prefix="307-repro-r4-"))
    trees = [Tree(args.baseline.resolve(), tmp_root / "baseline"),
             Tree(args.fixed.resolve(), tmp_root / "fixed")]

    def case(title, want, build):
        print("\n=== %s" % title)
        for tree in trees:
            derived = tree.expectations(tree.fixture)
            env_expectations, argv, manifest, deployment = build(tree, derived)
            proc, labels, _calls = tree.run(env_expectations, argv=argv,
                                            manifest=manifest, deployment=deployment)
            report(tree, proc, labels)
        print("  expected    : %s" % want)

    def c1(tree, derived):
        # The operator's environment states "the pre-mutation image is empty";
        # the CLI flag carries the manifest's image, so the CLI must not be able
        # to make the environment claim disappear.
        manifest = tree.fixture
        deployment = tree.deployment()
        env = {"EXPECTED_IMAGE": "",
               "EXPECTED_TEMPLATE_SHA256": derived["EXPECTED_TEMPLATE_SHA256"],
               "EXPECTED_PULL_SECRETS": ""}
        argv = ["--expected-image", derived["EXPECTED_IMAGE"]]
        return env, argv, manifest, deployment

    def c1b(tree, derived):
        manifest = tree.fixture
        deployment = tree.deployment()
        env = {"EXPECTED_IMAGE": derived["EXPECTED_IMAGE"],
               "EXPECTED_TEMPLATE_SHA256": "",
               "EXPECTED_PULL_SECRETS": ""}
        argv = ["--expected-template-sha256", derived["EXPECTED_TEMPLATE_SHA256"]]
        return env, argv, manifest, deployment

    def c1c(tree, derived):
        manifest = tree.manifest_with_secret()
        with_secret = tree.expectations(manifest)
        deployment = tree.deployment()
        deployment["spec"]["template"]["spec"]["imagePullSecrets"] = [
            {"name": "fulcio-registry-pull"}]
        env = {"EXPECTED_IMAGE": derived["EXPECTED_IMAGE"],
               "EXPECTED_TEMPLATE_SHA256": derived["EXPECTED_TEMPLATE_SHA256"],
               "EXPECTED_PULL_SECRETS": ""}
        argv = ["--expected-pull-secrets", with_secret["EXPECTED_PULL_SECRETS"]]
        return env, argv, manifest, deployment

    def c2(tree, derived, in_env=False):
        image = derived["EXPECTED_IMAGE"] + "\n"
        deployment = tree.deployment(image=image)
        env = {"EXPECTED_TEMPLATE_SHA256": tree.template_sha(deployment),
               "EXPECTED_PULL_SECRETS": ""}
        # The image claim is stated on ONE channel only: whichever channel is
        # used, the trailing LF must be rejected as a malformed digest.
        if in_env:
            env["EXPECTED_IMAGE"] = image
            argv = []
        else:
            argv = ["--expected-image", image]
        return env, argv, None, deployment

    case("1. EXPECTED_IMAGE='' (env) + --expected-image=<manifest image> + --pre-manifest: "
         "the CLI hides the environment/manifest conflict", 
         "baseline = rc 0, secret=absent, DELETE sent; fixed = 17 "
         "expected-state-conflict, secret=kept, zero calls", c1)
    case("1b. EXPECTED_TEMPLATE_SHA256='' (env) + --expected-template-sha256=<manifest sha> "
         "+ --pre-manifest",
         "baseline = rc 0, secret=absent, DELETE sent; fixed = 17 "
         "expected-state-conflict, secret=kept, zero calls", c1b)
    case("1c. EXPECTED_PULL_SECRETS='' (env) + --expected-pull-secrets=<manifest list> "
         "+ --pre-manifest that references the Secret",
         "baseline = rc 0 (the claim is dropped) or a later failure with calls made; "
         "fixed = 17 expected-state-conflict, secret=kept, zero calls", c1c)
    case("2. valid digest + one trailing LF in the expected and the read-back image "
         "(CLI), no --pre-manifest",
         "baseline = rc 0, secret=absent, DELETE sent; fixed = 13 "
         "image-digest-invalid, secret=kept, no DELETE", c2)
    case("2b. same trailing LF, supplied through the environment instead of the CLI",
         "baseline = rc 0, secret=absent, DELETE sent; fixed = 13 "
         "image-digest-invalid, secret=kept, no DELETE",
         lambda tree, derived: c2(tree, derived, in_env=True))

    print("\nHarness finished. baseline=%s fixed=%s" % (args.baseline, args.fixed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
