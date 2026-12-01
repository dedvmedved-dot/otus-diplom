#!/usr/bin/env python3
"""Offline regression suite for the task #307 Fulcio rollback procedure.

No cluster, no mutations, no network: `ops/fulcio/rollback.sh` is driven with a
stub `kubectl` that records every invocation and replays configured return
codes/outputs. Every failure mode of the procedure is exercised, together with
the three contract points of #307:

  D1  the pull Secret is removed ONLY after a verified success and is kept on
      every failure (restore error, wait error, budget exhaustion, image /
      template / imagePullSecrets mismatch, unreadable state);
  D2  the script's exit status is the outcome (no masked return code), with a
      distinct code per failure class and a machine-readable RESULT= line;
  D3  a single wait budget < 120 s bounds the procedure and its exhaustion is
      signalled explicitly (code 12) instead of hanging.

Run: python3 tests/fulcio/test_rollback_safe.py -v
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "fulcio" / "rollback.sh"
HELPER = ROOT / "ops" / "fulcio" / "fulcio_rollback_state.py"
FIXTURE = ROOT / "tests" / "fulcio" / "fixtures" / "fulcio-deploy-pre-304.yaml"
HISTORICAL_EVIDENCE = "evidence/P8/20261201T0300Z-304-fulcio-image-mutation"
HISTORICAL_SHA = "e7d7a14b74c5c59924bcc000ca14abe5d6ec760d"
NEW_IMAGE_FROM_304 = ("git.aiopslab.online/aiopslab/fulcio:v1.10.2@"
                      "sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168")

STUB_KUBECTL = r'''#!/usr/bin/env python3
"""Stub kubectl: replays the scenario in $STUB_CONFIG, records every call."""
import json, os, sys, time

argv = sys.argv[1:]
with open(os.environ["STUB_CONFIG"], encoding="utf-8") as fh:
    cfg = json.load(fh)
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": argv}) + "\n")


def finish(rc, out=""):
    if out:
        sys.stdout.write(out if out.endswith("\n") else out + "\n")
    sys.stdout.flush()
    sys.exit(rc)


if "rollout" in argv and "undo" in argv:
    finish(cfg.get("undo_rc", 0), cfg.get("undo_out", ""))
if "apply" in argv:
    finish(cfg.get("apply_rc", 0), cfg.get("apply_out", ""))
if "rollout" in argv and "status" in argv:
    time.sleep(cfg.get("status_sleep", 0))
    finish(cfg.get("status_rc", 0), cfg.get("status_out", ""))
if "get" in argv and "deployment" in argv:
    rc = cfg.get("get_rc", 0)
    if rc != 0:
        finish(rc, cfg.get("get_out", 'Error from server (NotFound): deployments.apps "fulcio" not found'))
    finish(0, json.dumps(cfg["deployment"]))
if "delete" in argv and "secret" in argv:
    finish(cfg.get("delete_rc", 0), cfg.get("delete_out", ""))
finish(0)
'''


def _run(argv, **kwargs):
    return subprocess.run(argv, capture_output=True, text=True, timeout=180, **kwargs)


class _RollbackResult:
    """subprocess result plus the stub call log and wall-clock duration."""

    def __init__(self, proc, duration, calls):
        self.returncode = proc.returncode
        self.stdout = proc.stdout
        self.stderr = proc.stderr
        self.duration = duration
        self.calls = calls


def _helper(*argv):
    return _run([sys.executable, str(HELPER), *argv])


class FulcioRollbackSafeTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="fulcio-307-"))
        cls.stub = cls.tmp / "kubectl"
        cls.stub.write_text(STUB_KUBECTL, encoding="utf-8")
        cls.stub.chmod(0o755)

        derived = _helper("expected", "--manifest", str(FIXTURE))
        if derived.returncode != 0:
            raise unittest.SkipTest("cannot derive expectations: %s" % derived.stderr)
        cls.expectations = {}
        for line in derived.stdout.splitlines():
            key, _, value = line.partition("=")
            cls.expectations[key] = value
        cls.image = cls.expectations["EXPECTED_IMAGE"]
        cls.template_sha = cls.expectations["EXPECTED_TEMPLATE_SHA256"]
        assert cls.image and cls.template_sha

        template = json.loads(_run([sys.executable, "-c",
                                    "import json,sys,yaml;"
                                    "print(json.dumps(yaml.safe_load(open(sys.argv[1]))"
                                    "['spec']['template']))", str(FIXTURE)]).stdout)
        cls.template = template

    # ------------------------------------------------------------------ helpers
    def deployment(self, image=None, template=None):
        spec_template = json.loads(json.dumps(template if template is not None else self.template))
        if image is not None:
            for container in spec_template["spec"]["containers"]:
                if container.get("name") == "fulcio":
                    container["image"] = image
                    break
        return {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": "fulcio", "namespace": "sigstore",
                         "annotations": {"deployment.kubernetes.io/revision": "3"}},
            "spec": {"template": spec_template},
        }

    def scenario(self, **overrides):
        cfg = {
            "undo_rc": 0,
            "apply_rc": 0,
            "status_rc": 0,
            "status_sleep": 0,
            "get_rc": 0,
            "delete_rc": 0,
            "deployment": self.deployment(),
        }
        cfg.update(overrides)
        return cfg

    def run_rollback(self, cfg=None, budget=30, argv=(), env_extra=None,
                     with_manifest=True, explicit_expectations=True):
        cfg = cfg if cfg is not None else self.scenario()
        cfg_path = self.tmp / "stub-config.json"
        log_path = self.tmp / "stub-log.jsonl"
        log_path.write_text("", encoding="utf-8")
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/root"),
            "KUBECTL": str(self.stub),
            "STUB_CONFIG": str(cfg_path),
            "STUB_LOG": str(log_path),
            "WAIT_BUDGET_SECONDS": str(budget),
            "HELPER": str(HELPER),
            "TZ": "UTC",
        }
        if explicit_expectations:
            env["EXPECTED_IMAGE"] = self.image
            env["EXPECTED_TEMPLATE_SHA256"] = self.template_sha
            env["EXPECTED_PULL_SECRETS"] = ""
        if with_manifest:
            env["PRE_MANIFEST"] = str(FIXTURE)
        if env_extra:
            env.update(env_extra)
        started = time.monotonic()
        proc = _run(["bash", str(SCRIPT), *argv], env=env)
        duration = time.monotonic() - started
        calls = [json.loads(line)["argv"] for line in
                 log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return _RollbackResult(proc, duration, calls)

    @staticmethod
    def labels(calls):
        out = []
        for argv in calls:
            if "rollout" in argv and "undo" in argv:
                out.append("undo")
            elif "apply" in argv:
                out.append("apply")
            elif "rollout" in argv and "status" in argv:
                out.append("status")
            elif "get" in argv:
                out.append("get")
            elif "delete" in argv:
                out.append("delete")
            else:
                out.append("other")
        return out

    def assert_secret_kept(self, proc):
        self.assertNotIn("delete", self.labels(proc.calls),
                         "Secret was deleted on a failing path\n%s" % proc.stdout)
        self.assertIn("secret=kept", proc.stdout)

    def assert_failure(self, proc, code, reason):
        self.assertEqual(proc.returncode, code,
                         "expected exit %d\nstdout:\n%s\nstderr:\n%s"
                         % (code, proc.stdout, proc.stderr))
        self.assertIn("RESULT=FAIL code=%d reason=%s" % (code, reason), proc.stdout)

    # -------------------------------------------------------------- happy paths
    def test_success_removes_secret_after_verification(self):
        proc = self.run_rollback()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        labels = self.labels(proc.calls)
        self.assertEqual(labels, ["undo", "status", "get", "delete"],
                         "call order must verify before deleting: %r" % labels)
        self.assertLess(labels.index("get"), labels.index("delete"))
        self.assertIn("VERDICT=PASS", proc.stdout)
        self.assertIn("RESULT=PASS code=0", proc.stdout)
        self.assertIn("secret=absent", proc.stdout)

    def test_success_with_keep_secret_flag(self):
        proc = self.run_rollback(argv=["--keep-secret"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("delete", self.labels(proc.calls))
        self.assertIn("RESULT=PASS code=0", proc.stdout)
        self.assertIn("secret=kept-by-flag", proc.stdout)

    def test_fallback_apply_recovers_and_still_verifies(self):
        proc = self.run_rollback(self.scenario(undo_rc=1, apply_rc=0))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.labels(proc.calls),
                         ["undo", "apply", "status", "get", "delete"])
        self.assertIn("VERDICT=PASS", proc.stdout)
        self.assertIn("secret=absent", proc.stdout)

    # ----------------------------------------------------------------- failures
    def test_restore_failure_keeps_secret_and_exits_10(self):
        proc = self.run_rollback(self.scenario(undo_rc=1, apply_rc=1))
        self.assert_failure(proc, 10, "restore-failed")
        self.assert_secret_kept(proc)
        self.assertEqual(self.labels(proc.calls), ["undo", "apply"])

    def test_undo_failure_without_fallback_exits_10(self):
        proc = self.run_rollback(self.scenario(undo_rc=1), with_manifest=False)
        self.assert_failure(proc, 10, "restore-failed")
        self.assert_secret_kept(proc)
        self.assertEqual(self.labels(proc.calls), ["undo"])

    def test_wait_failure_keeps_secret_and_exits_11(self):
        proc = self.run_rollback(self.scenario(
            status_rc=1, status_out='error: deployment "fulcio" exceeded its progress deadline'))
        self.assert_failure(proc, 11, "rollout-not-complete")
        self.assert_secret_kept(proc)
        self.assertNotIn("delete", self.labels(proc.calls))
        self.assertIn("progress deadline", proc.stdout)

    def test_budget_exhaustion_exits_12_and_keeps_secret(self):
        proc = self.run_rollback(self.scenario(status_sleep=8), budget=2)
        self.assert_failure(proc, 12, "budget-exceeded")
        self.assert_secret_kept(proc)
        self.assertLess(proc.duration, 6.0,
                        "procedure overran its 2 s budget: %.1fs" % proc.duration)
        self.assertIn("TIMEOUT", proc.stdout)
        self.assertEqual(self.labels(proc.calls), ["undo", "status"])

    def test_budget_above_hard_cap_rejected_before_any_call(self):
        proc = self.run_rollback(budget=120)
        self.assert_failure(proc, 17, "usage-error")
        self.assert_secret_kept(proc)
        self.assertEqual(proc.calls, [], "kubectl must not run when the budget is invalid")
        self.assertIn("below 2 minutes", proc.stdout)

    def test_missing_expectations_exits_17_without_calls(self):
        proc = self.run_rollback(explicit_expectations=False, with_manifest=False)
        self.assert_failure(proc, 17, "precondition-error")
        self.assertEqual(proc.calls, [])

    def test_image_mismatch_exits_13(self):
        proc = self.run_rollback(self.scenario(deployment=self.deployment(image=NEW_IMAGE_FROM_304)))
        self.assert_failure(proc, 13, "image-mismatch")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK image status=mismatch", proc.stdout)
        self.assertIn("CHECK image-digest status=mismatch", proc.stdout)

    def test_tag_only_drift_exits_13_with_digest_note(self):
        # Same digest, different image reference: the old tag was not restored.
        digest = self.image.split("@", 1)[1]
        proc = self.run_rollback(self.scenario(
            deployment=self.deployment(image="mirror.local/fulcio:v1.10.2@" + digest)))
        self.assert_failure(proc, 13, "image-mismatch")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK image-digest status=ok", proc.stdout)
        self.assertIn("NOTE image tag differs but the digest matches", proc.stdout)

    def test_template_mismatch_exits_14(self):
        template = json.loads(json.dumps(self.template))
        template["spec"]["containers"][0]["args"].append("--extra-flag")
        proc = self.run_rollback(self.scenario(deployment=self.deployment(template=template)))
        self.assert_failure(proc, 14, "template-mismatch")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK template status=mismatch", proc.stdout)

    def test_pull_secrets_drift_exits_16(self):
        template = json.loads(json.dumps(self.template))
        template["spec"]["imagePullSecrets"] = [{"name": "fulcio-registry-pull"}]
        proc = self.run_rollback(self.scenario(deployment=self.deployment(template=template)))
        self.assert_failure(proc, 16, "pull-secrets-drift")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK pull-secrets status=mismatch", proc.stdout)
        self.assertIn("CHECK template status=ok", proc.stdout)

    def test_state_unreadable_exits_15(self):
        proc = self.run_rollback(self.scenario(get_rc=1))
        self.assert_failure(proc, 15, "state-unreadable")
        self.assert_secret_kept(proc)

    def test_prestate_referencing_the_secret_is_rejected(self):
        proc = self.run_rollback(explicit_expectations=False, with_manifest=False,
                                 env_extra={"EXPECTED_IMAGE": self.image,
                                            "EXPECTED_TEMPLATE_SHA256": self.template_sha,
                                            "EXPECTED_PULL_SECRETS": "other fulcio-registry-pull"})
        self.assert_failure(proc, 17, "precondition-error")
        self.assert_secret_kept(proc)
        self.assertEqual(proc.calls, [], "nothing may run when the Secret is not owned by the order")

    def test_secret_delete_failure_exits_20(self):
        proc = self.run_rollback(self.scenario(delete_rc=1))
        self.assertEqual(proc.returncode, 20, proc.stdout + proc.stderr)
        self.assertIn("RESULT=FAIL code=20 reason=cleanup-failed secret=may-remain", proc.stdout)
        self.assertIn("restored+verified", proc.stdout)
        self.assertEqual(self.labels(proc.calls)[-1], "delete")

    # ------------------------------------------------- budget accounting details
    def test_rollout_status_timeout_is_sliced_from_the_budget(self):
        proc = self.run_rollback(budget=45)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        status = next(argv for argv in proc.calls if "status" in argv)
        timeout_args = [a for a in status if a.startswith("--timeout=")]
        self.assertEqual(len(timeout_args), 1, status)
        seconds = int(timeout_args[0].split("=", 1)[1].rstrip("s"))
        self.assertLessEqual(seconds, 45)
        self.assertLess(seconds, 120)

    # --------------------------------------------------------- helper round-trip
    def test_expected_values_roundtrip_through_live_json(self):
        live = json.dumps(self.deployment())
        proc = _run([sys.executable, str(HELPER), "verify", "--deployment-json", "-",
                     "--expected-image", self.image,
                     "--expected-template-sha256", self.template_sha,
                     "--expected-pull-secrets", ""], input=live)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("VERDICT=PASS", proc.stdout)
        sha = _run([sys.executable, str(HELPER), "template-sha256",
                    "--deployment-json", "-"], input=live)
        self.assertEqual(sha.stdout.strip(), self.template_sha)

    # ------------------------------------------------------- evidence integrity
    def test_historical_304_evidence_is_not_rewritten(self):
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        head = _run(["git", "-C", str(ROOT), "rev-parse", "--verify", "HEAD"])
        if head.returncode != 0:
            self.skipTest("git HEAD unavailable")
        path = "%s/rollback.sh" % HISTORICAL_EVIDENCE
        in_head = _run(["git", "-C", str(ROOT), "cat-file", "-e", "HEAD:%s" % path])
        historical = _run(["git", "-C", str(ROOT), "cat-file", "-p",
                           "%s:%s" % (HISTORICAL_SHA, path)])
        if historical.returncode != 0:
            self.skipTest("historical blob %s not present in this clone" % HISTORICAL_SHA)
        self.assertIn("rollout undo deployment/fulcio", historical.stdout)
        if in_head.returncode == 0:
            current = _run(["git", "-C", str(ROOT), "cat-file", "-p", "HEAD:%s" % path])
            self.assertEqual(current.stdout, historical.stdout,
                             "the #304 evidence rollback.sh must stay byte-identical")
        else:
            tracked = _run(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only",
                            "HEAD", "--", HISTORICAL_EVIDENCE])
            self.assertEqual(tracked.returncode, 0, tracked.stderr)
            self.assertEqual(tracked.stdout.strip(), "",
                             "this branch must not add or modify anything under the "
                             "#304 evidence directory")
            for base in ("origin/main", "main"):
                ref = _run(["git", "-C", str(ROOT), "rev-parse", "--verify",
                            "%s^{commit}" % base])
                if ref.returncode != 0:
                    continue
                diff = _run(["git", "-C", str(ROOT), "diff", "--name-status",
                             "%s...HEAD" % base, "--", HISTORICAL_EVIDENCE])
                self.assertEqual(diff.returncode, 0, diff.stderr)
                self.assertEqual(diff.stdout.strip(), "",
                                 "this change must not touch the #304 evidence directory")
                break
            else:
                self.skipTest("no main/origin-main ref to diff against")


if __name__ == "__main__":
    unittest.main(verbosity=2)
