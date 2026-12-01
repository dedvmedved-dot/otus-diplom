#!/usr/bin/env python3
"""Run the #307 suite against two trees and report per-test status.

  --baseline DIR   worktree of the start HEAD of this round (60f7f074): the OLD
                   `ops/` sources plus the NEW test file, i.e. "do the new
                   regressions catch the defect?".
  --fixed DIR      this change: NEW `ops/` sources plus the NEW test file.

The test file is copied from --fixed into --baseline (a git worktree, restored
with `git checkout --` afterwards) so both runs execute exactly the same
assertions and only the production sources differ.

Run:
  python3 compare_baseline_vs_fixed.py --baseline /tmp/307r4-baseline --fixed /root/otus-314
"""

import argparse
import pathlib
import re
import subprocess
import sys

NEW_TESTS = [
    "test_cli_flag_cannot_hide_env_image_conflict_with_manifest",
    "test_cli_flag_cannot_hide_env_template_sha_conflict_with_manifest",
    "test_cli_flag_cannot_hide_env_pull_secrets_conflict_with_manifest",
    "test_env_and_cli_agreeing_with_manifest_is_not_a_conflict",
    "test_env_and_cli_contradicting_without_manifest_is_refused",
    "test_trailing_newline_in_digest_from_cli_blocks_cleanup",
    "test_trailing_newline_in_digest_from_environment_blocks_cleanup",
    "test_helper_rejects_digest_with_trailing_newline",
]

TEST_REL = pathlib.Path("tests") / "fulcio" / "test_rollback_safe.py"


def run_suite(tree: pathlib.Path):
    out = subprocess.run([sys.executable, str(tree / TEST_REL), "-v"],
                         capture_output=True, text=True, timeout=600)
    text = out.stdout + out.stderr
    ran = 0
    match = re.search(r"^Ran (\d+) tests", text, re.M)
    if match:
        ran = int(match.group(1))
    failing = set(re.findall(r"^(?:FAIL|ERROR): (test_\w+) ", text, re.M))
    skipped = len(re.findall(r"\.\.\. skipped", text))
    # First line of the assertion message per failing test.
    detail = {}
    for name in failing:
        block = re.split(r"^={20,}", text, flags=re.M)
        for chunk in block:
            if re.search(r"^(?:FAIL|ERROR): %s " % re.escape(name), chunk, re.M):
                for line in chunk.splitlines():
                    if line.startswith(("AssertionError", "TypeError", "ValueError")):
                        detail[name] = line.strip()
                        break
                break
    green = "SUITE RESULT: GREEN" in text
    return {"returncode": out.returncode, "ran": ran, "failing": failing,
            "skipped": skipped, "green": green, "detail": detail, "text": text}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True, type=pathlib.Path)
    ap.add_argument("--fixed", required=True, type=pathlib.Path)
    args = ap.parse_args()
    baseline, fixed = args.baseline.resolve(), args.fixed.resolve()

    (baseline / TEST_REL).write_text((fixed / TEST_REL).read_text(encoding="utf-8"),
                                     encoding="utf-8")
    try:
        print("# #307 round 4 — the same suite (new test file) against the OLD and")
        print("# the NEW `ops/` sources. Only `ops/` differs between the two trees.")
        print("#   baseline tree: %s  (start HEAD 60f7f074, pre-fix)" % baseline)
        print("#   fixed tree   : %s  (this change)" % fixed)
        print("# The test file is copied into the baseline worktree so identical")
        print("# assertions run against both; it is restored with `git checkout --`.")
        print("")
        base = run_suite(baseline)
        newr = run_suite(fixed)

        print("## Totals")
        for label, res in (("baseline (old ops/)", base), ("fixed (this change)", newr)):
            print("  %-22s ran=%d failed=%d skipped=%d exit=%d  %s"
                  % (label, res["ran"], len(res["failing"]), res["skipped"],
                     res["returncode"],
                     "GREEN" if res["green"] else "RED"))
        print("")

        print("## The 8 regression tests added by this round")
        print("  %-64s %-10s %-10s" % ("test", "baseline", "fixed"))
        for name in NEW_TESTS:
            b = "FAIL" if name in base["failing"] else ("pass" if base["ran"] else "not run")
            f = "FAIL" if name in newr["failing"] else ("pass" if newr["ran"] else "not run")
            print("  %-64s %-10s %-10s" % (name, b, f))
        newer_fail_on_baseline = [n for n in NEW_TESTS if n in base["failing"]]
        print("")
        print("  %d of %d new tests are RED on the start HEAD." %
              (len(newer_fail_on_baseline), len(NEW_TESTS)))
        print("  The one that is green on both (test_env_and_cli_agreeing_with_manifest_")
        print("  is_not_a_conflict) is the non-vacuity control: it proves the new")
        print("  cross-checks do not simply reject every run that states expectations")
        print("  on both channels.")
        print("")

        print("## Why each baseline failure fails (assertion text)")
        for name in NEW_TESTS:
            if name in base["failing"]:
                print("  %s" % name)
                print("    %s" % base["detail"].get(name, "<no assertion line captured>"))
        print("")

        print("## Baseline failures that are NOT part of this round")
        leftovers = sorted(base["failing"] - set(NEW_TESTS))
        print("  %s" % (leftovers or "none: every other test passes on the start HEAD too"))
        print("")

        print("## Fixed tree, tail of the run")
        for line in newr["text"].strip().splitlines()[-4:]:
            print("  %s" % line)
        print("")

        print("# Verdict: RED on the start HEAD (%d failing), GREEN on the fix (%d/%d,"
              " %d skipped)." % (len(base["failing"]), newr["ran"], newr["ran"],
                                 newr["skipped"]))
    finally:
        subprocess.run(["git", "-C", str(baseline), "checkout", "--", str(TEST_REL)],
                       capture_output=True, text=True)

    ok = (newr["green"] and not newr["failing"] and newr["skipped"] == 0
          and len(newer_fail_on_baseline) == len(NEW_TESTS) - 1)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
