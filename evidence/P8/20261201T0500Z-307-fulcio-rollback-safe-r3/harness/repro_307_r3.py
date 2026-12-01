#!/usr/bin/env python3
"""Reproduce the four PR #308 review counterexamples (issue #307, comment 16086)
against two trees and print a side-by-side verdict.

  --baseline DIR   pre-fix tree (PR head 79da0387, source d37ed7a3)
  --fixed DIR      this change

No cluster, no mutations: `kubectl` is a stub that only records its argv and
echoes a configured Deployment back for `get deployment`.

Run:
  python3 repro_307_r3.py --baseline /tmp/307-baseline --fixed /root/otus-307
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

STUB_CLOCK = r'''#!/usr/bin/env python3
import os
path = os.environ["CLOCK_SEQ"]
with open(path, encoding="utf-8") as fh:
    values = [line.strip() for line in fh if line.strip()]
value = values.pop(0) if len(values) > 1 else values[0]
with open(path, "w", encoding="utf-8") as fh:
    fh.write("".join(v + "\n" for v in values))
log = os.environ.get("CLOCK_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(value + "\n")
print(value)
'''

BASE_NS = 5_000_000_000_000
SHORT_DIGEST_IMAGE = "git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:12ab"


class Tree:
    def __init__(self, root: pathlib.Path, tmp: pathlib.Path):
        self.root = root
        self.script = root / "ops" / "fulcio" / "rollback.sh"
        self.helper = root / "ops" / "fulcio" / "fulcio_rollback_state.py"
        self.fixture = root / "tests" / "fulcio" / "fixtures" / "fulcio-deploy-pre-304.yaml"
        self.tmp = tmp
        self.tmp.mkdir(parents=True, exist_ok=True)
        for name, body in (("kubectl", STUB_KUBECTL), ("clock", STUB_CLOCK)):
            path = self.tmp / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)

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

    def deployment(self, image=None, template_from=None):
        template = self.template(template_from or self.fixture)
        if image:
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

    def run(self, manifest, env_expectations, argv=(), kubectl=None,
            clock_seq=None, clock_log=False, read_back_image=None,
            read_back_from=None, use_manifest=True, deployment=None):
        if deployment is None:
            deployment = self.deployment(image=read_back_image,
                                         template_from=read_back_from or manifest)
        cfg = {"deployment": deployment}
        cfg_path = self.tmp / "cfg.json"
        log_path = self.tmp / "calls.jsonl"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        log_path.write_text("", encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": "/root", "TZ": "UTC",
               "KUBECTL": str(kubectl or (self.tmp / "kubectl")),
               "STUB_CONFIG": str(cfg_path), "STUB_LOG": str(log_path),
               "HELPER": str(self.helper),
               "WAIT_BUDGET_SECONDS": "30"}
        if use_manifest:
            env["PRE_MANIFEST"] = str(manifest)
        env.update(env_expectations)
        clock_log_path = self.tmp / "clock.log"
        clock_log_path.unlink(missing_ok=True)
        if clock_seq is not None:
            seq = self.tmp / "clock.seq"
            seq.write_text("".join("%d\n" % v for v in clock_seq), encoding="utf-8")
            env["NOW_NS_CMD"] = str(self.tmp / "clock")
            env["CLOCK_SEQ"] = str(seq)
            if clock_log:
                env["CLOCK_LOG"] = str(clock_log_path)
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
        reads = []
        if clock_log and clock_log_path.exists():
            reads = [x for x in clock_log_path.read_text(encoding="utf-8").splitlines() if x]
        return proc, labels, reads


def report(tree, proc, labels, extra=()):
    last = [line for line in proc.stdout.splitlines() if "RESULT=" in line]
    print("  tree        : %s" % tree.root)
    print("  exit        : %s" % proc.returncode)
    print("  kubectl     : %s" % (labels or "[] (no calls)"))
    print("  RESULT line : %s" % (last[-1] if last else "<none>"))
    for line in extra:
        print("  note        : %s" % line)
    noise = [line for line in proc.stderr.splitlines() if line.strip()]
    if noise:
        print("  stderr      : %s" % " | ".join(noise[:3]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, type=pathlib.Path)
    ap.add_argument("--fixed", required=True, type=pathlib.Path)
    args = ap.parse_args()

    tmp_root = pathlib.Path(tempfile.mkdtemp(prefix="307-repro-"))
    trees = [Tree(args.baseline.resolve(), tmp_root / "baseline"),
             Tree(args.fixed.resolve(), tmp_root / "fixed")]

    cases = [
        ("1. EXPECTED_PULL_SECRETS='some-extra' (env) while the saved manifest "
         "lists none: the environment claim is silently dropped", 1),
        ("2. identical image references carrying a malformed digest "
         "(sha256:12ab)", 2),
        ("3. 0.500 s overrun of a 30 s budget, driven by a stub monotonic clock", 3),
        ("4. --budget 18446744073709551706 with /bin/false as kubectl", 4),
        ("4b. --expected-pull-secrets followed by the flag --keep-secret", 5),
    ]

    for title, index in cases:
        print("\n=== %s" % title)
        for tree in trees:
            manifest = tree.fixture
            read_back_image = None
            environ = {}
            argv = []
            kubectl = None
            clock_seq = None
            clock_log = False
            use_manifest = index == 1
            deployment = None
            extra = []

            derived = tree.expectations(tree.fixture)
            environ = {"EXPECTED_IMAGE": derived["EXPECTED_IMAGE"],
                       "EXPECTED_TEMPLATE_SHA256": derived["EXPECTED_TEMPLATE_SHA256"],
                       "EXPECTED_PULL_SECRETS": ""}

            if index == 1:
                # Operator states the pre-state referenced a pull Secret; the
                # saved manifest says it did not. Nothing may be deleted.
                environ["EXPECTED_PULL_SECRETS"] = "some-extra"
                extra.append("env claim = 'some-extra', manifest claim = ''")
            elif index == 2:
                read_back = tree.deployment(image=SHORT_DIGEST_IMAGE)
                environ["EXPECTED_IMAGE"] = SHORT_DIGEST_IMAGE
                environ["EXPECTED_TEMPLATE_SHA256"] = tree.template_sha(read_back)
                extra.append("read-back image = %s (template sha recomputed for it)"
                             % SHORT_DIGEST_IMAGE)
                deployment = read_back
            elif index == 3:
                argv = ["--keep-secret"]
                clock_seq = [BASE_NS]
                clock_log = True
            elif index == 4:
                argv = ["--budget", "18446744073709551706"]
                kubectl = pathlib.Path("/bin/false")
            elif index == 5:
                argv = ["--expected-pull-secrets", "--keep-secret"]

            if index == 3:
                # Calibrate on a frozen clock: how many times does the procedure
                # read the deadline clock in this scenario?
                proc, labels, reads = tree.run(manifest, environ, argv=argv,
                                               clock_seq=clock_seq, clock_log=True,
                                               use_manifest=use_manifest)
                if proc.returncode == 0 and len(reads) >= 4:
                    late = BASE_NS + 30 * 10**9 + 500_000_000
                    clock_seq = [BASE_NS] * (len(reads) - 2) + [late]
                    extra.append("frozen for %d reads, then +30.500 s"
                                 % (len(reads) - 2))
                else:
                    extra.append("stub clock NOT honoured (%d reads, rc=%d): the "
                                 "baseline has no injectable clock source"
                                 % (len(reads), proc.returncode))

            proc, labels, reads = tree.run(manifest, environ, argv=argv,
                                           kubectl=kubectl, clock_seq=clock_seq,
                                           clock_log=clock_log,
                                           read_back_image=read_back_image,
                                           use_manifest=use_manifest,
                                           deployment=deployment)
            report(tree, proc, labels, extra)
            if "integer expression expected" in proc.stderr:
                print("  DEFECT      : bash arithmetic overflow noise on stderr")

        print("  expected    : baseline = env claim ignored (calls made, Secret "
              "deleted) / PASS / rc=0 or 10; fixed = 17|13|12, Secret kept")

    print("\nHarness finished. baseline=%s fixed=%s" % (args.baseline, args.fixed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
