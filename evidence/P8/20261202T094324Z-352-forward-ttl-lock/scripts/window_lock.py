#!/usr/bin/env python3
"""P8C #352 - one window, one executor: the shared lock every run must hold.

Why this exists
---------------
The 02.12.2026 window (#339) was executed twice: a backup cron trigger fired at
09:01:05Z and its `tee` overwrote the owner run's stage-1 transcript in the shared
`$OUT` (docs/p8/339-window-result.md §4.4). The architect's decision
(docs/p8/350-architect-decision.md) makes exclusivity a precondition, not a
convention:

  * before a run opens ANY OUT file or calls kubectl it must atomically acquire a
    lock shared by all executors of the window;
  * the lock records the run ID, the owner and the UTC acquisition time;
  * the loser stops before it touches the cluster or OUT;
  * evidence directories are unique and never reused;
  * there is NO automatic takeover of a lock by age.

How
---
`acquire` writes a complete JSON document to `window.lock` inside the lock
directory with an atomic `os.link` of a fully written temp file: either the lock
appears with all of its content, or it does not appear at all. `O_EXCL`-style
creation means exactly one of N racing processes can win. Nothing is ever
overwritten, and an existing lock is never removed because it "looks old" - the
`utc_acquired` field is evidence for a human, not an expiry timer.

`run` is the entry point for a window executor: acquire -> create a unique OUT
directory -> run the command with P8C_RUN_ID / P8C_LOCK_DIR / P8C_OUT in the
environment -> release. A losing run exits 30 and its command is never started;
a reused evidence directory exits 31 and its command is never started.

`verify` is what the read-only preflight and the mutating rollback call before
their first kubectl invocation. A direct script invocation that does not hold
the window lock therefore refuses with 30 instead of reading the cluster.

Exit codes (stable contract):
   0  acquired / released / verified / command exited 0
  30  LOCK_BUSY (or LOCK_NOT_HELD for verify, or stale lock - never taken over)
  31  EVIDENCE_DIR_REUSED (the OUT directory already exists)
  32  NOT_OWNER (release refused: the lock belongs to another run)
  33  LOCK_UNREADABLE / LOCK_INVALID (fail-closed, never guessed)
  N  the wrapped command's own exit code (128+N for a signal)
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

SCHEMA = "p8c-window-lock/1"
LOCK_FILE = "window.lock"
RC_BUSY = 30
RC_EVIDENCE_REUSED = 31
RC_NOT_OWNER = 32
RC_INVALID = 33


class LockError(RuntimeError):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_rfc3339(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty timestamp")
    t = text.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    dt = datetime.fromisoformat(t)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def lock_path(lock_dir):
    return os.path.join(lock_dir, LOCK_FILE)


def read(lock_dir):
    """Read and validate the lock. Raises LockError(RC_INVALID) on anything odd."""
    path = lock_path(lock_dir)
    if not os.path.isdir(lock_dir):
        raise LockError(RC_BUSY, f"lock directory {lock_dir} does not exist")
    try:
        with open(path) as f:
            d = json.load(f)
    except FileNotFoundError:
        raise LockError(RC_BUSY, f"window lock {path} does not exist: no run holds the window")
    except (OSError, ValueError) as e:
        raise LockError(RC_INVALID, f"window lock {path} is unreadable: {e}")
    if not isinstance(d, dict) or d.get("schema") != SCHEMA:
        raise LockError(RC_INVALID, f"window lock {path} is not a {SCHEMA} document")
    for key in ("run_id", "owner", "utc_acquired"):
        if not isinstance(d.get(key), str) or not d[key].strip():
            raise LockError(RC_INVALID, f"window lock {path}: {key} is missing or empty")
    try:
        parse_rfc3339(d["utc_acquired"])
    except ValueError as e:
        raise LockError(RC_INVALID, f"window lock {path}: utc_acquired is not RFC3339: {e}")
    return d


def acquire(lock_dir, run_id, owner):
    """Atomically create the window lock. Exactly one of N racers can win.

    The content is written to a temp file first and published with os.link, which
    fails with EEXIST if the lock already exists - so a reader can never observe a
    half-written lock, and an existing lock is never replaced.
    """
    if not isinstance(run_id, str) or not run_id.strip():
        raise LockError(RC_INVALID, "run_id must be a non-empty string")
    if not isinstance(owner, str) or not owner.strip():
        raise LockError(RC_INVALID, "owner must be a non-empty string")
    os.makedirs(lock_dir, exist_ok=True)
    doc = {
        "schema": SCHEMA,
        "run_id": run_id,
        "owner": owner,
        "utc_acquired": utc_now(),
        "host": socket.gethostname(),
        "pid": os.getpid(),
    }
    path = lock_path(lock_dir)
    fd, tmp = tempfile.mkstemp(prefix=".window-lock-", dir=lock_dir)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            existing = read(lock_dir)  # report WHOSE lock it is, never take it over
            raise LockError(RC_BUSY, f"window lock is held by run {existing['run_id']!r} "
                                     f"owner {existing['owner']!r} since {existing['utc_acquired']}")
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    return doc


def release(lock_dir, run_id):
    """Remove the lock, but only the one this run owns."""
    d = read(lock_dir)
    if d["run_id"] != run_id:
        raise LockError(RC_NOT_OWNER, f"refusing to release run {d['run_id']!r}'s lock as {run_id!r}")
    os.unlink(lock_path(lock_dir))
    return d


def verify(lock_dir, run_id):
    """Fail-closed check used by preflight/rollback: this run must hold the lock."""
    d = read(lock_dir)
    if d["run_id"] != run_id:
        raise LockError(RC_BUSY, f"window lock is held by run {d['run_id']!r}, not this run {run_id!r}")
    return d


def unique_out(out_root, run_id):
    """Create the run's evidence directory; never reuse an existing one."""
    os.makedirs(out_root, exist_ok=True)
    out = os.path.join(out_root, run_id)
    try:
        os.mkdir(out)
    except FileExistsError:
        raise LockError(RC_EVIDENCE_REUSED, f"evidence directory {out} already exists - "
                                            f"a run ID is never reused")
    return out


def run_wrapped(lock_dir, out_root, run_id, owner, cmd):
    acquire(lock_dir, run_id, owner)
    try:
        out = unique_out(out_root, run_id)
    except LockError:
        release(lock_dir, run_id)
        raise
    env = dict(os.environ)
    env.update({"P8C_RUN_ID": run_id, "P8C_LOCK_DIR": os.path.abspath(lock_dir),
                "P8C_OUT": os.path.abspath(out)})
    print(f"LOCK=ACQUIRED run_id={run_id} owner={owner} out={os.path.abspath(out)}", flush=True)
    try:
        r = subprocess.run(cmd, env=env)
        rc = r.returncode
    except FileNotFoundError as e:
        print(f"LOCK=RELEASED run_id={run_id} (command not found: {e})", flush=True)
        release(lock_dir, run_id)
        return 127
    finally:
        if os.path.exists(lock_path(lock_dir)):
            try:
                release(lock_dir, run_id)
                print(f"LOCK=RELEASED run_id={run_id}", flush=True)
            except LockError as e:
                print(f"LOCK=RELEASE-REFUSED {e}", flush=True)
    return rc if rc >= 0 else 128 - rc


def main(argv=None):
    ap = argparse.ArgumentParser(description="P8C #352 window exclusivity lock")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("acquire")
    p.add_argument("--lock-dir", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--owner", default=os.environ.get("USER", "unknown"))

    p = sub.add_parser("release")
    p.add_argument("--lock-dir", required=True)
    p.add_argument("--run-id", required=True)

    p = sub.add_parser("verify")
    p.add_argument("--lock-dir", required=True)
    p.add_argument("--run-id", required=True)

    p = sub.add_parser("status")
    p.add_argument("--lock-dir", required=True)

    p = sub.add_parser("run")
    p.add_argument("--lock-dir", required=True)
    p.add_argument("--out-root", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--owner", default=os.environ.get("USER", "unknown"))
    p.add_argument("command", nargs=argparse.REMAINDER)

    a = ap.parse_args(argv)
    try:
        if a.cmd == "acquire":
            d = acquire(a.lock_dir, a.run_id, a.owner)
            print(f"LOCK=ACQUIRED run_id={d['run_id']} owner={d['owner']} utc={d['utc_acquired']}")
            return 0
        if a.cmd == "release":
            d = release(a.lock_dir, a.run_id)
            print(f"LOCK=RELEASED run_id={d['run_id']}")
            return 0
        if a.cmd == "verify":
            d = verify(a.lock_dir, a.run_id)
            print(f"LOCK=HELD run_id={d['run_id']} owner={d['owner']} utc={d['utc_acquired']}")
            return 0
        if a.cmd == "status":
            d = read(a.lock_dir)
            print(json.dumps(d, indent=2, sort_keys=True))
            return 0
        if a.cmd == "run":
            cmd = list(a.command)
            if cmd and cmd[0] == "--":
                cmd = cmd[1:]
            if not cmd:
                print("window_lock: run needs a command after --", file=sys.stderr)
                return 2
            return run_wrapped(a.lock_dir, a.out_root, a.run_id, a.owner, cmd)
    except LockError as e:
        print(f"LOCK=REFUSED rc={e.code} {e}", file=sys.stderr)
        return e.code
    return 2


if __name__ == "__main__":
    sys.exit(main())
