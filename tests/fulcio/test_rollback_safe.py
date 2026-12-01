#!/usr/bin/env python3
"""Offline regression suite for the task #307 Fulcio rollback procedure.

No cluster, no mutations, no network: `ops/fulcio/rollback.sh` is driven with a
stub `kubectl` that records every invocation and replays configured return
codes/outputs/delays. Every failure mode of the procedure is exercised,
together with the contract points of #307 and of the architect review on
PR #308 (issue #307, comment 16014):

  D1  the pull Secret is removed ONLY after a verified success and is kept on
      every failure (restore error, wait error, budget exhaustion, image /
      digest / template / imagePullSecrets mismatch, unreadable state);
  D2  the script's exit status is the outcome (no masked return code), with a
      distinct code per failure class and a machine-readable RESULT= line;
  D3  a single wait budget < 120 s bounds the procedure, its SIGKILL grace is
      charged inside the deadline and its exhaustion is signalled explicitly
      (code 12) instead of hanging;
  R1  with --pre-manifest all three expectations are derived from it, explicit
      values must agree with it, and contradictions are rejected before any
      kubectl call (the review's blocker);
  R2  a matching image reference without a digest never authorises cleanup;
  R3  a DELETE that was actually sent but not confirmed reports the Secret
      state as `unknown`; a DELETE that could not be paid for is not sent
      (code 12, `secret=kept`); the final guard uses the SELECTED budget;
  R4  argv arity and the decimal budget range are validated before any
      computation or kubectl call, and every usage refusal is code 17 with a
      RESULT line;
  R5  an expectation counts as explicit when it comes from the environment too
      — including an explicitly empty EXPECTED_PULL_SECRETS — and a
      contradiction with the saved manifest is code 17 with zero calls;
  R6  a digest only authorises cleanup in the documented `sha256:<64 hex>`
      form, so two identical malformed references are refused;
  R9  an environment expectation is cross-checked against the manifest on its
      own: a `--expected-*` flag that agrees with the manifest cannot hide an
      environment claim that contradicts it, and two contradicting explicit
      claims are refused (review #312, item 1);
  R10 a digest followed by a trailing LF is not the documented form, so it never
      authorises cleanup (review #312, item 2: `$` + `.match()` accepted it;
      `fullmatch` does not);
  R7  the deadline runs on a monotonic clock and its boundary is compared in
      nanoseconds, so a sub-second overrun cannot print PASS (driven by a stub
      clock — no wall-clock sleeping);
  R8  an over-long budget is refused by digit count before any arithmetic
      (no "integer expression expected"), and a missing option value never
      swallows the following flag.

The suite refuses to be vacuously green: a missing PyYAML (needed for the
manifest path) is an ERROR, not a skip, and `main()` fails when fewer tests ran
than declared or when any test was skipped.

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
EXPECTED_MIN_TESTS = 59   # main() fails if fewer tests than this actually run

STUB_CLOCK = r'''#!/usr/bin/env python3
"""Stub monotonic clock for the deadline tests (NOW_NS_CMD).

Consumes one value per invocation from the file in $CLOCK_SEQ; the last
remaining value repeats forever. Appends every returned value to $CLOCK_LOG
when that is set, so a test can count how many times the procedure read the
clock.
"""
import os

path = os.environ["CLOCK_SEQ"]
with open(path, encoding="utf-8") as fh:
    values = [line.strip() for line in fh if line.strip()]
value = values.pop(0) if len(values) > 1 else values[0]
with open(path, "w", encoding="utf-8") as fh:
    fh.write("".join(item + "\n" for item in values))
log = os.environ.get("CLOCK_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(value + "\n")
print(value)
'''

STUB_KUBECTL = r'''#!/usr/bin/env python3
"""Stub kubectl: replays the scenario in $STUB_CONFIG, records every call."""
import json, os, re, sys, time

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


def sleep_for(value):
    """Numeric seconds, or "sliced" = a fraction of our own kubectl timeout."""
    if value in (None, 0, "0"):
        return
    if value == "sliced":
        for arg in argv:
            if arg.startswith("--request-timeout="):
                limit = float(re.sub(r"[^0-9.]", "", arg.split("=", 1)[1]) or 0)
                time.sleep(0.9 * limit)
                return
        raise SystemExit("stub: get_sleep=sliced without --request-timeout")
    time.sleep(float(value))


if "rollout" in argv and "undo" in argv:
    sleep_for(cfg.get("undo_sleep"))
    finish(cfg.get("undo_rc", 0), cfg.get("undo_out", ""))
if "apply" in argv:
    sleep_for(cfg.get("apply_sleep"))
    finish(cfg.get("apply_rc", 0), cfg.get("apply_out", ""))
if "rollout" in argv and "status" in argv:
    sleep_for(cfg.get("status_sleep"))
    finish(cfg.get("status_rc", 0), cfg.get("status_out", ""))
if "get" in argv and "deployment" in argv:
    sleep_for(cfg.get("get_sleep"))
    rc = cfg.get("get_rc", 0)
    if rc != 0:
        finish(rc, cfg.get("get_out", 'Error from server (NotFound): deployments.apps "fulcio" not found'))
    finish(0, json.dumps(cfg["deployment"]))
if "delete" in argv and "secret" in argv:
    sleep_for(cfg.get("delete_sleep"))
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
        self.clock_reads = []


def _helper(*argv):
    return _run([sys.executable, str(HELPER), *argv])


class FulcioRollbackSafeTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        # A missing PyYAML must fail the suite, not skip it into a green run.
        try:
            import yaml  # noqa: F401
        except ImportError as exc:  # pragma: no cover - environment guard
            raise RuntimeError(
                "PyYAML is required for the manifest path of this suite; a "
                "missing dependency must fail, not silently skip: %s" % exc)

        cls.tmp = pathlib.Path(tempfile.mkdtemp(prefix="fulcio-307-"))
        cls.stub = cls.tmp / "kubectl"
        cls.stub.write_text(STUB_KUBECTL, encoding="utf-8")
        cls.stub.chmod(0o755)
        cls.clock = cls.tmp / "monotonic-clock"
        cls.clock.write_text(STUB_CLOCK, encoding="utf-8")
        cls.clock.chmod(0o755)

        derived = _helper("expected", "--manifest", str(FIXTURE))
        if derived.returncode != 0:
            raise RuntimeError("cannot derive expectations: %s" % derived.stderr)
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

        # Same pre-mutation manifest, but its pod template already references
        # the pull Secret of order #304: the ownership precondition must fire.
        import yaml
        manifest = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
        manifest["spec"]["template"]["spec"]["imagePullSecrets"] = [
            {"name": "fulcio-registry-pull"}]
        cls.manifest_with_secret = cls.tmp / "fulcio-deploy-pre-with-secret.yaml"
        cls.manifest_with_secret.write_text(
            yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")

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
                     with_manifest=True, explicit_expectations=True, manifest=None,
                     clock_seq=None, clock_log=False):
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
            env["PRE_MANIFEST"] = str(manifest or FIXTURE)
        if env_extra:
            env.update(env_extra)
        clock_log_path = self.tmp / "clock-log.txt"
        clock_log_path.unlink(missing_ok=True)
        if clock_seq is not None:
            seq_path = self.tmp / "clock-seq.txt"
            seq_path.write_text(
                "".join("%d\n" % value for value in clock_seq), encoding="utf-8")
            env["NOW_NS_CMD"] = str(self.clock)
            env["CLOCK_SEQ"] = str(seq_path)
            if clock_log:
                env["CLOCK_LOG"] = str(clock_log_path)
        started = time.monotonic()
        proc = _run(["bash", str(SCRIPT), *argv], env=env)
        duration = time.monotonic() - started
        calls = [json.loads(line)["argv"] for line in
                 log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        result = _RollbackResult(proc, duration, calls)
        result.clock_reads = ([line for line in
                               clock_log_path.read_text(encoding="utf-8").splitlines()
                               if line.strip()] if clock_log else [])
        return result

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

    def assert_no_calls(self, proc):
        self.assertEqual(proc.calls, [],
                         "no kubectl call is allowed here; got %r\n%s"
                         % (self.labels(proc.calls), proc.stdout))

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

    def test_manifest_alone_supplies_expectations(self):
        """No --expected-*: all three expectations must come from the manifest."""
        proc = self.run_rollback(explicit_expectations=False)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("expectations derived from", proc.stdout)
        self.assertIn("expected image=%s" % self.image, proc.stdout)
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
        proc = self.run_rollback(self.scenario(status_sleep=9), budget=4)
        self.assert_failure(proc, 12, "budget-exceeded")
        self.assert_secret_kept(proc)
        self.assertLessEqual(proc.duration, 4 + 1.5,
                             "procedure overran its 4 s budget: %.1fs" % proc.duration)
        self.assertIn("TIMEOUT", proc.stdout)
        self.assertEqual(self.labels(proc.calls), ["undo", "status"])

    def test_budget_without_room_for_grace_exits_12_without_calls(self):
        # 2 s budget cannot pay for the 2 s kill grace -> fail closed, no call.
        proc = self.run_rollback(budget=2)
        self.assert_failure(proc, 12, "budget-exceeded")
        self.assert_no_calls(proc)
        self.assertLessEqual(proc.duration, 2 + 1.0)

    def test_budget_above_hard_cap_rejected_before_any_call(self):
        proc = self.run_rollback(budget=120)
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)
        self.assertIn("below 2 minutes", proc.stdout)

    def test_missing_expectations_exits_17_without_calls(self):
        proc = self.run_rollback(explicit_expectations=False, with_manifest=False)
        self.assert_failure(proc, 17, "precondition-error")
        self.assert_no_calls(proc)

    def test_image_mismatch_exits_13(self):
        proc = self.run_rollback(self.scenario(deployment=self.deployment(image=NEW_IMAGE_FROM_304)))
        self.assert_failure(proc, 13, "image-mismatch")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK image status=mismatch", proc.stdout)

    def test_tag_only_drift_exits_13_with_digest_note(self):
        # Same digest, different image reference: the old tag was not restored.
        digest = self.image.split("@", 1)[1]
        proc = self.run_rollback(self.scenario(
            deployment=self.deployment(image="mirror.local/fulcio:v1.10.2@" + digest)))
        self.assert_failure(proc, 13, "image-mismatch")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK image-digest status=ok", proc.stdout)
        self.assertIn("NOTE image tag differs but the digest matches", proc.stdout)

    def test_tag_only_both_sides_blocks_cleanup(self):
        """R2: equal tag-only references prove nothing -> no cleanup."""
        tag_only = "ghcr.io/sigstore/fulcio:v1.10.2"
        proc = self.run_rollback(
            self.scenario(deployment=self.deployment(image=tag_only)),
            with_manifest=False,
            env_extra={"EXPECTED_IMAGE": tag_only,
                       "EXPECTED_TEMPLATE_SHA256": self.template_sha,
                       "EXPECTED_PULL_SECRETS": ""})
        self.assert_failure(proc, 13, "image-digest-missing")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK image status=ok", proc.stdout)
        self.assertIn("CHECK image-digest status=mismatch", proc.stdout)
        self.assertIn("NOTE both image references are tag-only", proc.stdout)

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
        self.assert_no_calls(proc)

    def test_secret_delete_error_reports_unknown_state(self):
        """R3: a DELETE that was sent cannot be claimed as `kept`."""
        proc = self.run_rollback(self.scenario(delete_rc=1))
        self.assertEqual(proc.returncode, 20, proc.stdout + proc.stderr)
        self.assertIn("RESULT=FAIL code=20 reason=cleanup-failed secret=unknown", proc.stdout)
        self.assertEqual(self.labels(proc.calls)[-1], "delete")
        self.assertIn("UNKNOWN", proc.stdout)

    def test_delete_timeout_reports_unknown_state(self):
        proc = self.run_rollback(self.scenario(delete_sleep=12), budget=8)
        self.assert_failure(proc, 12, "budget-exceeded")
        self.assertIn("secret=unknown", proc.stdout)
        self.assertEqual(self.labels(proc.calls)[-1], "delete")
        self.assertLessEqual(proc.duration, 8 + 1.5,
                             "delete overran the 8 s budget: %.1fs" % proc.duration)

    def test_cleanup_refused_when_budget_below_reserve(self):
        """R3: no DELETE when the remaining budget cannot pay for it -> 12, kept."""
        proc = self.run_rollback(self.scenario(get_sleep="sliced"), budget=6)
        self.assert_failure(proc, 12, "budget-exceeded")
        self.assert_secret_kept(proc)
        self.assertEqual(self.labels(proc.calls), ["undo", "status", "get"])
        self.assertIn("NOT deleted", proc.stdout)

    # ---------------------------------------- manifest / explicit contradictions
    def test_manifest_reference_to_secret_is_detected_before_any_call(self):
        """Review blocker (R1/R5): an explicit pull-secret claim hid the Secret.

        Since R5 the environment's `EXPECTED_PULL_SECRETS=""` is itself an
        explicit claim ("the pre-state had no pull secrets"); against a manifest
        that references one it is a *conflict*, reported as `17
        expected-state-conflict`. Either way nothing may run.
        """
        proc = self.run_rollback(manifest=self.manifest_with_secret)
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_secret_kept(proc)
        self.assert_no_calls(proc)
        self.assertIn("contradict the saved manifest", proc.stdout)

    def test_manifest_owned_secret_detected_when_pull_env_is_unset(self):
        """R5 counterpart: no explicit claim -> the ownership check must fire."""
        proc = self.run_rollback(explicit_expectations=False,
                                 manifest=self.manifest_with_secret,
                                 env_extra={"EXPECTED_IMAGE": self.image,
                                            "EXPECTED_TEMPLATE_SHA256": self.template_sha})
        self.assert_failure(proc, 17, "precondition-error")
        self.assert_secret_kept(proc)
        self.assert_no_calls(proc)
        self.assertIn("was not created by this order", proc.stdout)

    def test_manifest_conflicting_pull_secrets_rejected(self):
        # `--expected-pull-secrets ""` is an explicit claim of "no pull secrets";
        # it contradicts a manifest that references one, so it must be refused
        # before any kubectl call instead of being silently overridden.
        proc = self.run_rollback(explicit_expectations=False,
                                 argv=["--expected-pull-secrets", ""],
                                 manifest=self.manifest_with_secret)
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_no_calls(proc)
        self.assertIn("fulcio-registry-pull", proc.stdout)

    def test_manifest_conflicting_image_rejected(self):
        proc = self.run_rollback(env_extra={"EXPECTED_IMAGE": NEW_IMAGE_FROM_304})
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_no_calls(proc)

    def test_manifest_conflicting_template_sha_rejected(self):
        proc = self.run_rollback(env_extra={"EXPECTED_TEMPLATE_SHA256": "0" * 64})
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_no_calls(proc)

    # ----------------------------------------------------------------- CLI argv
    def test_cli_missing_value_for_budget_is_usage_error(self):
        proc = self.run_rollback(argv=["--budget"])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)
        self.assertIn("requires a value", proc.stdout)
        self.assertNotIn("unbound variable", proc.stderr)

    def test_cli_missing_value_for_pull_secrets_is_usage_error(self):
        proc = self.run_rollback(argv=["--expected-pull-secrets"])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)

    def test_cli_non_numeric_budget_is_usage_error(self):
        proc = self.run_rollback(argv=["--budget", "abc"])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)
        self.assertIn("decimal integer", proc.stdout)
        self.assertNotIn("arithmetic", proc.stderr.lower())

    def test_cli_leading_zero_budget_is_decimal(self):
        proc = self.run_rollback(argv=["--budget", "090"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("budget=90s", proc.stdout)

    def test_cli_unknown_argument_is_usage_error(self):
        proc = self.run_rollback(argv=["--nope"])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)

    def test_cli_empty_expected_image_is_usage_error(self):
        proc = self.run_rollback(argv=["--expected-image", ""])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)

    # ------------------------------------- R5: the environment is an explicit claim
    def test_env_empty_pull_secrets_conflicts_with_manifest(self):
        """R5: EXPECTED_PULL_SECRETS="" is a claim, not an absent value."""
        proc = self.run_rollback(explicit_expectations=False,
                                 env_extra={"EXPECTED_IMAGE": self.image,
                                            "EXPECTED_TEMPLATE_SHA256": self.template_sha,
                                            "EXPECTED_PULL_SECRETS": ""},
                                 manifest=self.manifest_with_secret)
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_no_calls(proc)
        self.assertIn("fulcio-registry-pull", proc.stdout)

    def test_env_pull_secrets_conflict_with_manifest(self):
        proc = self.run_rollback(explicit_expectations=False,
                                 env_extra={"EXPECTED_IMAGE": self.image,
                                            "EXPECTED_TEMPLATE_SHA256": self.template_sha,
                                            "EXPECTED_PULL_SECRETS": "some-other"},
                                 manifest=self.manifest_with_secret)
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_no_calls(proc)

    def test_env_pull_secrets_equal_to_manifest_still_hits_ownership_check(self):
        """R5: agreement must not short-circuit the ownership precondition."""
        proc = self.run_rollback(explicit_expectations=False,
                                 env_extra={"EXPECTED_IMAGE": self.image,
                                            "EXPECTED_TEMPLATE_SHA256": self.template_sha,
                                            "EXPECTED_PULL_SECRETS": "fulcio-registry-pull"},
                                 manifest=self.manifest_with_secret)
        self.assert_failure(proc, 17, "precondition-error")
        self.assert_no_calls(proc)

    def test_env_empty_image_conflicts_with_manifest(self):
        proc = self.run_rollback(env_extra={"EXPECTED_IMAGE": ""})
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_no_calls(proc)

    def test_env_expectation_equal_to_manifest_is_not_a_conflict(self):
        """Non-vacuity: presence detection must not flag plain agreement."""
        proc = self.run_rollback(env_extra={"EXPECTED_PULL_SECRETS": "   "})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("secret=absent", proc.stdout)

    # ------------- R9: the CLI cannot hide an environment claim (review #312, 1)
    def test_cli_flag_cannot_hide_env_image_conflict_with_manifest(self):
        """Review #312 item 1: `EXPECTED_IMAGE=` + `--expected-image <manifest>`.

        The flag used to overwrite the environment value *before* the manifest
        cross-check, so the contradiction vanished and the procedure reached
        `RESULT=PASS … secret=absent` after a real `delete secret`.
        """
        proc = self.run_rollback(env_extra={"EXPECTED_IMAGE": ""},
                                 argv=["--expected-image", self.image])
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_secret_kept(proc)
        self.assert_no_calls(proc)
        self.assertIn("environment EXPECTED_IMAGE", proc.stdout)
        self.assertNotIn("RESULT=PASS", proc.stdout)

    def test_cli_flag_cannot_hide_env_template_sha_conflict_with_manifest(self):
        proc = self.run_rollback(env_extra={"EXPECTED_TEMPLATE_SHA256": ""},
                                 argv=["--expected-template-sha256", self.template_sha])
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_secret_kept(proc)
        self.assert_no_calls(proc)
        self.assertIn("environment EXPECTED_TEMPLATE_SHA256", proc.stdout)

    def test_cli_flag_cannot_hide_env_pull_secrets_conflict_with_manifest(self):
        # The environment says "no pull secrets", the manifest references one and
        # the flag repeats the manifest list: the environment claim still loses.
        proc = self.run_rollback(explicit_expectations=False,
                                 manifest=self.manifest_with_secret,
                                 env_extra={"EXPECTED_IMAGE": self.image,
                                            "EXPECTED_TEMPLATE_SHA256": self.template_sha,
                                            "EXPECTED_PULL_SECRETS": ""},
                                 argv=["--expected-pull-secrets", "fulcio-registry-pull"])
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_secret_kept(proc)
        self.assert_no_calls(proc)
        self.assertIn("environment EXPECTED_PULL_SECRETS", proc.stdout)

    def test_env_and_cli_agreeing_with_manifest_is_not_a_conflict(self):
        """Non-vacuity for R9: agreement on both channels must still succeed."""
        proc = self.run_rollback(argv=["--expected-image", self.image,
                                       "--expected-template-sha256", self.template_sha,
                                       "--expected-pull-secrets", ""])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RESULT=PASS code=0", proc.stdout)
        self.assertIn("secret=absent", proc.stdout)

    def test_env_and_cli_contradicting_without_manifest_is_refused(self):
        """Two contradicting explicit claims are refused even with no manifest."""
        proc = self.run_rollback(with_manifest=False,
                                 argv=["--expected-image", NEW_IMAGE_FROM_304])
        self.assert_failure(proc, 17, "expected-state-conflict")
        self.assert_secret_kept(proc)
        self.assert_no_calls(proc)
        self.assertIn("contradicts --expected-image", proc.stdout)

    # ------------- R10: only the exact documented digest (review #312, item 2)
    def sha_of(self, deployment):
        proc = _run([sys.executable, str(HELPER), "template-sha256",
                     "--deployment-json", "-"], input=json.dumps(deployment))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def test_trailing_newline_in_digest_from_cli_blocks_cleanup(self):
        """Review #312 item 2: `$` + `.match()` accepted `sha256:<64 hex>\\n`.

        The expected and the read-back image both carry the valid fixture digest
        plus one LF and the template sha256 is recomputed for that template, so
        the image comparison is "equal" — only the digest form can stop the
        DELETE. `fullmatch` must report `13 image-digest-invalid`.
        """
        image = self.image + "\n"
        deployment = self.deployment(image=image)
        proc = self.run_rollback(self.scenario(deployment=deployment),
                                 with_manifest=False,
                                 explicit_expectations=False,
                                 argv=["--expected-image", image],
                                 env_extra={"EXPECTED_TEMPLATE_SHA256": self.sha_of(deployment),
                                            "EXPECTED_PULL_SECRETS": ""})
        self.assert_failure(proc, 13, "image-digest-invalid")
        self.assert_secret_kept(proc)
        self.assertNotIn("delete", self.labels(proc.calls))
        self.assertEqual(self.labels(proc.calls), ["undo", "status", "get"])
        self.assertIn("CHECK image status=ok", proc.stdout)
        self.assertIn("CHECK image-digest status=mismatch", proc.stdout)
        self.assertIn("documented sha256:<64 hex>", proc.stdout)

    def test_trailing_newline_in_digest_from_environment_blocks_cleanup(self):
        """Same trailing LF, stated through EXPECTED_IMAGE instead of the flag."""
        image = self.image + "\n"
        deployment = self.deployment(image=image)
        proc = self.run_rollback(self.scenario(deployment=deployment),
                                 with_manifest=False,
                                 explicit_expectations=False,
                                 env_extra={"EXPECTED_IMAGE": image,
                                            "EXPECTED_TEMPLATE_SHA256": self.sha_of(deployment),
                                            "EXPECTED_PULL_SECRETS": ""})
        self.assert_failure(proc, 13, "image-digest-invalid")
        self.assert_secret_kept(proc)
        self.assertNotIn("delete", self.labels(proc.calls))
        self.assertIn("CHECK image-digest status=mismatch", proc.stdout)

    def test_helper_rejects_digest_with_trailing_newline(self):
        """Helper level: the LF form is malformed, not "missing"."""
        for image in (self.image + "\n",
                      self.image + "\r\n",
                      self.image + "\n\n"):
            proc = _run([sys.executable, str(HELPER), "verify",
                         "--deployment-json", "-",
                         "--expected-image", image,
                         "--expected-template-sha256", self.template_sha,
                         "--expected-pull-secrets", ""],
                        input=json.dumps(self.deployment(image=image)))
            self.assertEqual(proc.returncode, 3, "%r -> %s" % (image, proc.stdout))
            self.assertIn("VERDICT=FAIL reason=image-digest-invalid", proc.stdout)

    # ------------------------------------------- R6: documented digest format
    def test_matching_malformed_digest_blocks_cleanup(self):
        """R6: equal-but-malformed references prove nothing -> code 13, kept."""
        bad = "git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:deadbeef"
        proc = self.run_rollback(self.scenario(deployment=self.deployment(image=bad)),
                                 with_manifest=False,
                                 env_extra={"EXPECTED_IMAGE": bad,
                                            "EXPECTED_TEMPLATE_SHA256": self.template_sha,
                                            "EXPECTED_PULL_SECRETS": ""})
        self.assert_failure(proc, 13, "image-digest-invalid")
        self.assert_secret_kept(proc)
        self.assertIn("CHECK image status=ok", proc.stdout)
        self.assertIn("CHECK image-digest status=mismatch", proc.stdout)
        self.assertIn("documented sha256:<64 hex>", proc.stdout)

    def test_helper_rejects_malformed_digest_values(self):
        cases = {
            "img:v1@sha256:deadbeef": "image-digest-invalid",       # too short
            "img:v1@sha256:" + "A" * 64: "image-digest-invalid",    # uppercase
            "img:v1@sha256:" + "z" * 64: "image-digest-invalid",    # not hex
            "img:v1@sha256:" + "a" * 63: "image-digest-invalid",    # 63 nibbles
            "img:v1@tag": "image-digest-invalid",                   # tag, not digest
            "img:v1@": "image-digest-missing",                       # empty suffix
        }
        for image, reason in cases.items():
            live = json.dumps(self.deployment(image=image))
            proc = _run([sys.executable, str(HELPER), "verify",
                         "--deployment-json", "-",
                         "--expected-image", image,
                         "--expected-template-sha256", self.template_sha,
                         "--expected-pull-secrets", ""], input=live)
            self.assertEqual(proc.returncode, 3, "%s -> %s" % (image, proc.stdout))
            self.assertIn("VERDICT=FAIL reason=%s" % reason, proc.stdout)

    def test_helper_accepts_a_well_formed_digest(self):
        proc = _run([sys.executable, str(HELPER), "verify",
                     "--deployment-json", "-",
                     "--expected-image", self.image,
                     "--expected-template-sha256", self.template_sha,
                     "--expected-pull-secrets", ""],
                    input=json.dumps(self.deployment()))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("CHECK image-digest status=ok", proc.stdout)

    # ------------------------------------- R7: monotonic clock, ns-precise cut-off
    BASE_NS = 5_000_000_000_000

    def _frozen_clock_reads(self, argv=("--keep-secret",), budget=30):
        """Run with a frozen stub clock; return how many times it was read."""
        proc = self.run_rollback(argv=list(argv), budget=budget,
                                 clock_seq=[self.BASE_NS], clock_log=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertGreaterEqual(len(proc.clock_reads), 4,
                                "the deadline must be read at least once per call")
        # A frozen clock means the injected source really drives the budget.
        self.assertIn("elapsed_ms=0", proc.stdout)
        return len(proc.clock_reads)

    def test_deadline_boundary_is_nanosecond_precise(self):
        """R7: 30.5 s on a 30 s budget must not be rounded down to a PASS."""
        reads = self._frozen_clock_reads()
        late = self.BASE_NS + 30 * 10**9 + 500_000_000     # 30.5 s after start
        proc = self.run_rollback(argv=["--keep-secret"], budget=30,
                                 clock_seq=[self.BASE_NS] * (reads - 2) + [late])
        self.assert_failure(proc, 12, "budget-exceeded")
        self.assertNotIn("RESULT=PASS", proc.stdout)
        self.assert_secret_kept(proc)
        self.assertNotIn("delete", self.labels(proc.calls))
        self.assertIn("500ms over", proc.stdout)

    def test_deadline_clock_is_monotonic_not_wall_clock(self):
        """R7: the deadline source is CLOCK_MONOTONIC, not `date +%s%N`."""
        import re as _re
        text = SCRIPT.read_text(encoding="utf-8")
        match = _re.search(r"now_ns\(\) \{(.*?)\n\}", text, _re.S)
        self.assertIsNotNone(match, "now_ns() is gone: cannot audit the clock source")
        body = match.group(1) if match else ""
        self.assertIn("time.monotonic_ns", body)
        self.assertNotIn("date", body)
        self.assertNotIn("EPOCHREALTIME", text)
        # And the deadline arithmetic is compared without rounding.
        self.assertIn('if [ "$NOW_NS" -ge "$DEADLINE_NS" ]', text)

    # ------------------------------------------- R8: budget digits, argv arity
    def test_overlong_budget_rejected_before_arithmetic(self):
        """R8: the reviewer's 20-digit value must be 17, without shell noise."""
        proc = self.run_rollback(argv=["--budget", "18446744073709551706"])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)
        self.assertNotIn("integer expression expected", proc.stderr)
        self.assertNotIn("integer expression expected", proc.stdout)

    def test_zero_padded_overlong_budget_rejected(self):
        proc = self.run_rollback(argv=["--budget", "0" * 18 + "120"])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)

    def test_overlong_budget_never_reaches_the_kubectl_binary(self):
        """R8 counterexample: /bin/false as kubectl must stay unreached."""
        proc = self.run_rollback(argv=["--budget", "18446744073709551706"],
                                 env_extra={"KUBECTL": "/bin/false"})
        self.assert_failure(proc, 17, "usage-error")
        self.assertNotIn("kubectl rollout-undo", proc.stdout)
        self.assertNotIn("reason=restore-failed", proc.stdout)

    def test_missing_value_does_not_swallow_the_next_flag(self):
        proc = self.run_rollback(argv=["--expected-pull-secrets", "--keep-secret"])
        self.assert_failure(proc, 17, "usage-error")
        self.assert_no_calls(proc)
        self.assertIn("next argument is the flag", proc.stdout)

    # ------------------------------------------------- budget accounting details
    def test_rollout_status_timeout_is_sliced_from_the_budget(self):
        proc = self.run_rollback(budget=45)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for argv in proc.calls:
            timeouts = [a for a in argv if a.startswith("--request-timeout=")
                        or a.startswith("--timeout=")]
            self.assertTrue(1 <= len(timeouts) <= 2, argv)
            for flag in timeouts:
                seconds = int(flag.split("=", 1)[1].rstrip("s"))
                self.assertLessEqual(seconds, 45 - 2,
                                     "the 2 s kill grace must stay inside the 45 s budget: %s"
                                     % flag)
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

    def test_verify_requires_a_digest(self):
        """R2 at helper level: tag-only equality must not pass."""
        tag_only = "ghcr.io/sigstore/fulcio:v1.10.2"
        live = json.dumps(self.deployment(image=tag_only))
        proc = _run([sys.executable, str(HELPER), "verify", "--deployment-json", "-",
                     "--expected-image", tag_only,
                     "--expected-template-sha256", self.template_sha,
                     "--expected-pull-secrets", ""], input=live)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("VERDICT=FAIL reason=image-digest-missing", proc.stdout)

    def test_manifest_dependency_is_present(self):
        """The suite must exercise the manifest path rather than skip it."""
        proc = _helper("expected", "--manifest", str(FIXTURE))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("EXPECTED_TEMPLATE_SHA256=", proc.stdout)

    # ------------------------------------------------------- evidence integrity
    def test_historical_304_evidence_is_not_rewritten(self):
        if not (ROOT / ".git").exists():
            self.fail("not a git checkout: cannot prove the #304 evidence is "
                      "untouched, so the suite must not pass")
        path = "%s/rollback.sh" % HISTORICAL_EVIDENCE
        in_head = _run(["git", "-C", str(ROOT), "cat-file", "-e", "HEAD:%s" % path])
        historical = _run(["git", "-C", str(ROOT), "cat-file", "-p",
                           "%s:%s" % (HISTORICAL_SHA, path)])
        if historical.returncode != 0:
            self.fail("historical blob %s is not present in this clone: cannot "
                      "prove the #304 evidence is untouched" % HISTORICAL_SHA)
        self.assertIn("rollout undo deployment/fulcio", historical.stdout)
        if in_head.returncode == 0:
            current = _run(["git", "-C", str(ROOT), "cat-file", "-p", "HEAD:%s" % path])
            self.assertEqual(current.stdout, historical.stdout,
                             "the #304 evidence rollback.sh must stay byte-identical")
            return
        tracked = _run(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only",
                        "HEAD", "--", HISTORICAL_EVIDENCE])
        self.assertEqual(tracked.returncode, 0, tracked.stderr)
        self.assertEqual(tracked.stdout.strip(), "",
                         "this branch must not add or modify anything under the "
                         "#304 evidence directory")
        bases = []
        for base in ("origin/main", "main"):
            ref = _run(["git", "-C", str(ROOT), "rev-parse", "--verify",
                        "%s^{commit}" % base])
            if ref.returncode == 0:
                bases.append(base)
        if not bases:
            self.fail("no main/origin-main ref to diff against: cannot prove the "
                      "#304 evidence is untouched")
        for base in bases:
            diff = _run(["git", "-C", str(ROOT), "diff", "--name-status",
                         "%s...HEAD" % base, "--", HISTORICAL_EVIDENCE])
            self.assertEqual(diff.returncode, 0, diff.stderr)
            self.assertEqual(diff.stdout.strip(), "",
                             "this change must not touch the #304 evidence directory")


if __name__ == "__main__":
    program = unittest.main(exit=False, verbosity=2)
    result = program.result
    ran = result.testsRun
    problems = []
    if not result.wasSuccessful():
        problems.append("failures/errors present")
    if ran < EXPECTED_MIN_TESTS:
        problems.append("only %d of %d expected tests ran" % (ran, EXPECTED_MIN_TESTS))
    if result.skipped:
        problems.append("%d test(s) skipped: %s"
                        % (len(result.skipped), [t.id() for t, _ in result.skipped]))
    if problems:
        print("\nSUITE RESULT: RED — %s" % "; ".join(problems))
        sys.exit(1)
    print("\nSUITE RESULT: GREEN — %d/%d tests, 0 skipped" % (ran, EXPECTED_MIN_TESTS))
    sys.exit(0)
