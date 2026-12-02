#!/usr/bin/env python3
"""#355 non-vacuity control: the new checks must FAIL on the pre-fix revision.

Runs the same four boundaries against two kits:

  OLD  argv[1] = kit built from b86f3e4 (before #355)
  NEW  argv[2] = kit under review

Expected (the control itself fails if the prefix already refuses):
  A. verify(run_id) without a capability : OLD accepts (0)      NEW refuses (32)
  B. release of a replaced lock instance  : OLD deletes it      NEW refuses (32)
  C. rollback --now 10:01 --apply         : OLD mutates (rc 0)  NEW rc 2, store untouched
  D. preflight --now 10:01                : OLD rc 10           NEW rc 2
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

OLD = os.path.abspath(sys.argv[1])
NEW = os.path.abspath(sys.argv[2])
PKG = os.path.abspath(sys.argv[3])          # r2 package (read-only input)
FIXTURE = os.path.join(NEW, "fixtures", "fulcio-deployment.forward-window-339.json")
WORK = tempfile.mkdtemp(prefix="p355-prefix-")
KB = "%s %s" % (sys.executable, os.path.join(NEW, "fake_kubectl.py"))
fails = []


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + ("  [%s]" % detail if detail else ""))
    if not ok:
        fails.append(name)


old_lock = load(os.path.join(OLD, "window_lock.py"), "old_lock")
new_lock = load(os.path.join(NEW, "window_lock.py"), "new_lock")

# ---------------------------------------------------------------- A. run ID only
d = tempfile.mkdtemp(dir=WORK)
old_lock.acquire(d, "run-x", "old")
try:
    old_lock.verify(d, "run-x")
    a_old = "ACCEPT rc=0"
except Exception as e:  # noqa: BLE001
    a_old = "REFUSE %s" % e
check("A. OLD verify(run_id) without a capability ACCEPTS (the finding)", a_old.startswith("ACCEPT"), a_old)

d = tempfile.mkdtemp(dir=WORK)
tok = os.path.join(WORK, "a.token")
new_lock.acquire(d, "run-x", "new", tok)
try:
    new_lock.verify(d, "run-x")
    a_new = "ACCEPT rc=0"
except new_lock.LockError as e:
    a_new = "REFUSE rc=%d" % e.code
check("A. NEW verify(run_id) without a capability REFUSES with 32", a_new == "REFUSE rc=32", a_new)

# --------------------------------------------------- B. release of a successor lock
d = tempfile.mkdtemp(dir=WORK)
old_lock.acquire(d, "run-y", "old")
p = os.path.join(d, "window.lock")
doc = json.load(open(p))
doc["instance"] = "ab" * 16
json.dump(doc, open(p, "w"), indent=2, sort_keys=True)
try:
    old_lock.release(d, "run-y")
    b_old = "DELETED" if not os.path.exists(p) else "kept"
except Exception as e:  # noqa: BLE001
    b_old = "REFUSE %s" % e
check("B. OLD release deletes a lock whose instance changed (the finding)", b_old == "DELETED", b_old)

d = tempfile.mkdtemp(dir=WORK)
tok = os.path.join(WORK, "b.token")
new_lock.acquire(d, "run-y", "new", tok)
p = os.path.join(d, "window.lock")
doc = json.load(open(p))
doc["instance"] = "ab" * 16
json.dump(doc, open(p, "w"), indent=2, sort_keys=True)
try:
    new_lock.release(d, "run-y", new_lock.resolve_token(tok))
    b_new = "DELETED" if not os.path.exists(p) else "kept"
except new_lock.LockError as e:
    b_new = "REFUSE rc=%d" % e.code
check("B. NEW release REFUSES a changed instance (32) and keeps the file",
      b_new == "REFUSE rc=32" and os.path.exists(p), b_new)

# ------------------------------------------------- C/D. test clock on the CLI path
sys.path.insert(0, NEW)
import test_package_327 as T  # noqa: E402

run_id = "run-prefix"
ev = T.write_evidence(os.path.join(WORK, "evidence.json"), T.evidence_doc(run_id))
store = T.window_store(WORK, PKG, PKG, FIXTURE, present=[], name="cluster-prefix.json")
call_log = os.path.join(WORK, "calls-c.log")


def store_state(path):
    st = json.load(open(path))
    return "deleted=%d objects=%d" % (len(st.get("deleted", [])), len(st["objects"]))


print("     store before C: %s" % store_state(store))

# C. OLD rollback with the test clock: the architect's finding is that it mutates
d = tempfile.mkdtemp(dir=WORK)
old_lock.acquire(d, run_id, "old")
before = T.sha256_file(store)
r = subprocess.run([sys.executable, os.path.join(OLD, "rollback_fulcio_ct.py"),
                    "--pre-dir", PKG, "--package-dir", PKG, "--kubectl", KB,
                    "--lock-dir", d, "--run-id", run_id, "--job-evidence", ev,
                    "--now", "2026-12-02T10:01:00Z", "--apply"],
                   capture_output=True, text=True,
                   env=dict(os.environ, FAKE_CLUSTER=store, FAKE_CALL_LOG=call_log))
c_old = "rc=%d %s" % (r.returncode, store_state(store))
check("C. OLD rollback --now --apply MUTATES the contour (the finding)",
      r.returncode == 0 and T.sha256_file(store) != before, c_old)

# C. NEW: the same invocation is rejected before the cluster is read
store2 = T.window_store(WORK, PKG, PKG, FIXTURE, present=[], name="cluster-prefix2.json")
d = tempfile.mkdtemp(dir=WORK)
tok = os.path.join(WORK, "c.token")
new_lock.acquire(d, run_id, "new", tok)
before = T.sha256_file(store2)
log2 = os.path.join(WORK, "calls-c-new.log")
r = subprocess.run([sys.executable, os.path.join(NEW, "rollback_fulcio_ct.py"),
                    "--pre-dir", PKG, "--package-dir", PKG, "--kubectl", KB,
                    "--lock-dir", d, "--run-id", run_id, "--token-file", tok,
                    "--job-evidence", ev, "--now", "2026-12-02T10:01:00Z", "--apply"],
                   capture_output=True, text=True,
                   env=dict(os.environ, FAKE_CLUSTER=store2, FAKE_CALL_LOG=log2))
c_new = "rc=%d %s" % (r.returncode, store_state(store2))
check("C. NEW rollback --now is rejected (rc 2), no kubectl, store byte-identical",
      r.returncode == 2 and T.sha256_file(store2) == before
      and (not os.path.exists(log2) or open(log2).read().strip() == ""), c_new)

# D. preflight with the test clock
store3 = T.window_store(WORK, PKG, PKG, FIXTURE, present=[], name="cluster-prefix3.json")
d = tempfile.mkdtemp(dir=WORK)
old_lock.acquire(d, run_id, "old")
r = subprocess.run([sys.executable, os.path.join(OLD, "preflight_prestate.py"),
                    "--pre-dir", PKG, "--package-dir", PKG, "--kubectl", KB,
                    "--lock-dir", d, "--run-id", run_id, "--job-evidence", ev,
                    "--now", "2026-12-02T10:01:00Z"],
                   capture_output=True, text=True, env=dict(os.environ, FAKE_CLUSTER=store3))
check("D. OLD preflight accepts --now and reports FORWARD (10)", r.returncode == 10,
      "rc=%d" % r.returncode)

d = tempfile.mkdtemp(dir=WORK)
tok = os.path.join(WORK, "d.token")
new_lock.acquire(d, run_id, "new", tok)
store4 = T.window_store(WORK, PKG, PKG, FIXTURE, present=[], name="cluster-prefix4.json")
r = subprocess.run([sys.executable, os.path.join(NEW, "preflight_prestate.py"),
                    "--pre-dir", PKG, "--package-dir", PKG, "--kubectl", KB,
                    "--lock-dir", d, "--run-id", run_id, "--token-file", tok,
                    "--job-evidence", ev, "--now", "2026-12-02T10:01:00Z"],
                   capture_output=True, text=True, env=dict(os.environ, FAKE_CLUSTER=store4))
check("D. NEW preflight rejects --now (rc 2)", r.returncode == 2,
      "rc=%d %s" % (r.returncode, (r.stderr or r.stdout).strip().splitlines()[-1][:70]))

shutil.rmtree(WORK, ignore_errors=True)
print("\nRESULT=%s checks=6 failed=%d" % ("PASS" if not fails else "FAIL", len(fails)))
for f in fails:
    print("  failed: %s" % f)
sys.exit(0 if not fails else 1)
