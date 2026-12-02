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

Ownership is a capability, not a string (#355)
-----------------------------------------------
`run_id` is an evidence attribute: it is printed, committed and quoted in the
report, so anyone can retype it. Matching it is NOT proof that this process was
the one that won the race. Therefore `acquire` mints a random 256-bit token,
stores only its SHA-256 in the lock together with a random lock `instance`, and
hands the plaintext token to the winner alone:

  * `run` keeps it in memory and passes it to its child via `P8C_LOCK_TOKEN`;
  * a standalone `acquire --token-file F` writes it to a new file (0600,
    O_EXCL), so it never lands in a shared transcript;
  * `verify` and `release` require the token AND the run ID; a process that
    knows the run ID but not the token is refused with 32 (NOT_OWNER) before
    any kubectl call or OUT write;
  * `release` deletes the lock only if the file still carries the same
    `instance` this process acquired (compare-and-delete), so it can never
    release a successor's lock. The digest stored in the lock covers the
    instance, so an old token stops matching as soon as a new instance exists.

A lock written by the previous schema is unreadable by this version and is
refused as LOCK_INVALID (33) - fail-closed, never guessed.

Publication and deletion are serialized (#356)
-----------------------------------------------
Checking that the lock still carries our `instance` and then `unlink`-ing the
name are two operations: a successor may publish a new lock at the same path in
between, and the unlink would then delete the SUCCESSOR's lock. A capability
cannot close that interval by itself, and assuming a compromised token is not
needed for it - the wrapped child and its wrapper both legitimately hold the
release right.

Therefore every writer takes an exclusive `flock` on a permanent, never deleted
service inode (`window.lock`'s sibling `GATE_FILE` in the same directory, so the
same local filesystem) and does its whole publication or removal inside it:

  * `acquire` publishes the lock (`os.link`) under the gate;
  * `release` re-reads, re-verifies OUR instance and `unlink`s under the SAME
    gate hold, so no successor can publish between the check and the delete.

The gate inode is created once with `O_CREAT` (never `O_EXCL`, never unlinked),
so every process maps the same inode on the same filesystem. `flock` is released
by the kernel when the descriptor closes, so a killed holder cannot wedge the
window; a holder that stays stuck past GATE_WAIT_SECONDS fails closed with 30
instead of hanging forever. A network filesystem with unreliable flock semantics
is not a valid lock directory - the window lock is a local-FS contract.

Capability channel is mandatory for `acquire` (#356)
-----------------------------------------------------
A direct `acquire` without `--token-file` used to succeed, leave the window
locked and throw away the only copy of the token: nobody could ever release it.
Such a call is now refused with 35 BEFORE the lock directory, the lock or the
token is created - zero side effects. `run` is the in-memory channel and keeps
the token in its own process/environment on purpose; a direct CLI `acquire` must
name a file. The capability is never printed to stdout by any subcommand.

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
  32  NOT_OWNER (the run ID matches but the capability does not, the lock belongs
      to another run, or the instance changed before release)
  33  LOCK_UNREADABLE / LOCK_INVALID (fail-closed, never guessed)
  34  TOKEN_FILE_EXISTS (a capability file is never reused)
  35  TOKEN_CHANNEL_REQUIRED (a direct acquire without a capability channel)
  N  the wrapped command's own exit code (128+N for a signal)
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

SCHEMA = "p8c-window-lock/2"
LOCK_FILE = "window.lock"
GATE_FILE = ".window-gate"
TOKEN_ENV = "P8C_LOCK_TOKEN"
GATE_WAIT_SECONDS = 30.0
RC_BUSY = 30
RC_EVIDENCE_REUSED = 31
RC_NOT_OWNER = 32
RC_INVALID = 33
RC_TOKEN_EXISTS = 34
RC_NO_CHANNEL = 35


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


@contextlib.contextmanager
def gate(lock_dir):
    """Exclusive inter-process gate serializing every writer of the lock (#356).

    The gate lives on a permanent inode in the lock directory itself, so it is on
    the same local filesystem as `window.lock` and every process that touches the
    lock opens the SAME inode. It is created with O_CREAT and is never unlinked:
    deleting it would let two processes hold locks on two different inodes under
    one name and silently reopen the release/acquire interval.

    `flock` is dropped by the kernel when the descriptor closes (including on
    SIGKILL), so a dead holder cannot wedge the window. A live holder that keeps
    the gate for longer than GATE_WAIT_SECONDS is reported as LOCK_BUSY rather
    than blocking the caller forever.
    """
    if not os.path.isdir(lock_dir):
        raise LockError(RC_BUSY, f"lock directory {lock_dir} does not exist")
    path = os.path.join(lock_dir, GATE_FILE)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:
        raise LockError(RC_INVALID, f"cannot open the window gate {path}: {e}")
    try:
        deadline = time.monotonic() + GATE_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LockError(RC_BUSY, f"the window gate {path} stayed locked for "
                                             f"{GATE_WAIT_SECONDS:g}s: another writer of the window "
                                             f"lock is still inside its critical section")
                time.sleep(0.05)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def token_hash(instance, token):
    """The capability digest binds the token to THIS lock instance (#355).

    A successor lock has a different `instance`, so an old holder's token no
    longer matches even though the run ID is the same - the digest is what makes
    "release the instance I acquired" checkable.
    """
    return hashlib.sha256(f"{instance}:{token}".encode("utf-8")).hexdigest()


def resolve_token(token_file=None):
    """Return the capability this process presents. No token, no ownership."""
    if token_file:
        try:
            with open(token_file) as f:
                token = f.read().strip()
        except FileNotFoundError:
            raise LockError(RC_NOT_OWNER, f"capability file {token_file} does not exist")
        except OSError as e:
            raise LockError(RC_NOT_OWNER, f"capability file {token_file} is unreadable: {e}")
    else:
        token = (os.environ.get(TOKEN_ENV) or "").strip()
    if not token:
        raise LockError(RC_NOT_OWNER, f"no capability token presented: pass --token-file "
                                      f"or set {TOKEN_ENV}; the run ID alone is not ownership")
    return token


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
        raise LockError(RC_INVALID, f"window lock {path} is not a {SCHEMA} document "
                                    f"(a pre-capability lock carries no ownership proof and is "
                                    f"never guessed)")
    for key in ("run_id", "owner", "utc_acquired", "instance", "token_sha256"):
        if not isinstance(d.get(key), str) or not d[key].strip():
            raise LockError(RC_INVALID, f"window lock {path}: {key} is missing or empty")
    if not all(c in "0123456789abcdef" for c in d["instance"]) or len(d["instance"]) != 32:
        raise LockError(RC_INVALID, f"window lock {path}: instance is not a 32-hex string")
    if not all(c in "0123456789abcdef" for c in d["token_sha256"]) or len(d["token_sha256"]) != 64:
        raise LockError(RC_INVALID, f"window lock {path}: token_sha256 is not a sha256 hex digest")
    try:
        parse_rfc3339(d["utc_acquired"])
    except ValueError as e:
        raise LockError(RC_INVALID, f"window lock {path}: utc_acquired is not RFC3339: {e}")
    return d


def _write_token_file(path, token):
    """Create the capability file exclusively; it is never reused or overwritten."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise LockError(RC_TOKEN_EXISTS, f"capability file {path} already exists - "
                                         f"a capability is never reused")
    except OSError as e:
        raise LockError(RC_INVALID, f"cannot create the capability file {path}: {e}")
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
        f.flush()
        os.fsync(f.fileno())


def acquire(lock_dir, run_id, owner, token_file=None, in_memory=False):
    """Atomically create the window lock and return (doc, capability token).

    The content is written to a temp file first and published with os.link, which
    fails with EEXIST if the lock already exists - so a reader can never observe a
    half-written lock, and an existing lock is never replaced. Publication happens
    under the window gate, so it cannot interleave with a release (#356). The
    token is minted here, its SHA-256 goes into the lock, and the plaintext is
    returned to this caller only (#355).

    A capability must have somewhere to go (#356): either `token_file` or the
    caller's own memory (`in_memory=True`, used by `run`). Without a channel the
    lock would be created and the only token discarded, so the call is refused
    with 35 BEFORE anything is created.
    """
    if not token_file and not in_memory:
        raise LockError(RC_NO_CHANNEL,
                        "acquire refuses to create a lock without a capability channel: pass "
                        "--token-file to store the token (0600, never reused), or use `run`, which "
                        "keeps it in memory; otherwise the window would be locked and the only "
                        "copy of the token lost")
    if not isinstance(run_id, str) or not run_id.strip():
        raise LockError(RC_INVALID, "run_id must be a non-empty string")
    if not isinstance(owner, str) or not owner.strip():
        raise LockError(RC_INVALID, "owner must be a non-empty string")
    os.makedirs(lock_dir, exist_ok=True)
    token = secrets.token_hex(32)
    instance = secrets.token_hex(16)
    doc = {
        "schema": SCHEMA,
        "run_id": run_id,
        "owner": owner,
        "utc_acquired": utc_now(),
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "instance": instance,
        "token_sha256": token_hash(instance, token),
    }
    path = lock_path(lock_dir)
    with gate(lock_dir):
        fd, tmp = tempfile.mkstemp(prefix=".window-lock-", dir=lock_dir)
        published = False
        token_created = False
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(doc, f, indent=2, sort_keys=True)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            if token_file:
                _write_token_file(token_file, token)
                token_created = True
            try:
                os.link(tmp, path)
                published = True
            except FileExistsError:
                existing = read(lock_dir)  # report WHOSE lock it is, never take it over
                raise LockError(RC_BUSY, f"window lock is held by run {existing['run_id']!r} "
                                         f"owner {existing['owner']!r} since {existing['utc_acquired']}")
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            # only a capability THIS call created is removed; a pre-existing one belongs
            # to whoever acquired before us and must never be deleted (#355)
            if token_created and not published:
                try:
                    os.unlink(token_file)
                except FileNotFoundError:
                    pass
    return doc, token


def verify(lock_dir, run_id, token=None):
    """Fail-closed check used by preflight/rollback: THIS process must hold the
    lock, and it must present the capability minted at acquire, not just the
    run ID that any transcript quotes (#355)."""
    d = read(lock_dir)
    if d["run_id"] != run_id:
        raise LockError(RC_BUSY, f"window lock is held by run {d['run_id']!r}, not this run {run_id!r}")
    if not token:
        raise LockError(RC_NOT_OWNER, f"run {run_id!r} matches the lock, but no capability token was "
                                      f"presented: a run ID is evidence, not ownership (#355)")
    if not secrets.compare_digest(token_hash(d["instance"], token), d["token_sha256"]):
        raise LockError(RC_NOT_OWNER, f"run {run_id!r} matches the lock, but the capability does not: "
                                      f"lock instance {d['instance'][:8]} was acquired by another "
                                      f"process (#355)")
    return d


def release(lock_dir, run_id, token):
    """Remove the lock, but only the instance this process acquired.

    Compare-and-delete under the window gate (#356): the file must still carry the
    same `instance`, the same capability digest and the same inode that was read.
    Because the re-read, the inode check and the `unlink` all happen inside one
    gate hold, no successor can publish a new lock between the check and the
    delete - so a release can never delete a successor's lock, not even when the
    wrapper and its child both hold the release right.
    """
    path = lock_path(lock_dir)
    with gate(lock_dir):
        d = verify(lock_dir, run_id, token)
        try:
            st = os.stat(path)
            with open(path) as f:
                current = json.load(f)
        except FileNotFoundError:
            raise LockError(RC_BUSY, f"window lock {path} disappeared before release")
        except (OSError, ValueError) as e:
            raise LockError(RC_INVALID, f"window lock {path} became unreadable before release: {e}")
        if not isinstance(current, dict) or current.get("instance") != d["instance"] \
                or current.get("token_sha256") != d["token_sha256"]:
            raise LockError(RC_NOT_OWNER, f"refusing to release run {run_id!r}: the lock instance "
                                          f"changed during the run")
        st2 = os.stat(path)
        if (st2.st_ino, st2.st_dev) != (st.st_ino, st.st_dev):
            raise LockError(RC_NOT_OWNER, f"refusing to release run {run_id!r}: the lock file was "
                                          f"replaced during release")
        os.unlink(path)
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
    # `run` is the in-memory capability channel: the token goes to the child via
    # P8C_LOCK_TOKEN and is never written to a file or printed (#356).
    doc, token = acquire(lock_dir, run_id, owner, in_memory=True)
    try:
        out = unique_out(out_root, run_id)
    except LockError:
        release(lock_dir, run_id, token)
        raise
    env = dict(os.environ)
    env.update({"P8C_RUN_ID": run_id, "P8C_LOCK_DIR": os.path.abspath(lock_dir),
                "P8C_OUT": os.path.abspath(out), TOKEN_ENV: token})
    print(f"LOCK=ACQUIRED run_id={run_id} owner={owner} instance={doc['instance']} "
          f"out={os.path.abspath(out)}", flush=True)
    try:
        r = subprocess.run(cmd, env=env)
        rc = r.returncode
    except FileNotFoundError as e:
        print(f"LOCK=RELEASED run_id={run_id} (command not found: {e})", flush=True)
        release(lock_dir, run_id, token)
        return 127
    finally:
        if os.path.exists(lock_path(lock_dir)):
            try:
                release(lock_dir, run_id, token)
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
    p.add_argument("--token-file",
                   help="REQUIRED: write the ownership capability here (created 0600, never "
                        "reused). A direct acquire without a channel is refused with rc 35 before "
                        "the lock is created; `run` is the in-memory channel instead")

    p = sub.add_parser("release")
    p.add_argument("--lock-dir", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--token-file", help=f"capability file (default: ${TOKEN_ENV})")

    p = sub.add_parser("verify")
    p.add_argument("--lock-dir", required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--token-file", help=f"capability file (default: ${TOKEN_ENV})")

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
            d, _token = acquire(a.lock_dir, a.run_id, a.owner, a.token_file)
            print(f"LOCK=ACQUIRED run_id={d['run_id']} owner={d['owner']} instance={d['instance']} "
                  f"utc={d['utc_acquired']}"
                  + (f" token_file={os.path.abspath(a.token_file)}" if a.token_file else ""))
            return 0
        if a.cmd == "release":
            d = release(a.lock_dir, a.run_id, resolve_token(a.token_file))
            print(f"LOCK=RELEASED run_id={d['run_id']} instance={d['instance']}")
            return 0
        if a.cmd == "verify":
            d = verify(a.lock_dir, a.run_id, resolve_token(a.token_file))
            print(f"LOCK=HELD run_id={d['run_id']} owner={d['owner']} instance={d['instance']} "
                  f"utc={d['utc_acquired']}")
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
