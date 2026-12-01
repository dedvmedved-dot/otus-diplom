#!/usr/bin/env python3
"""Local driver: deliver the read-only pull credential to a cluster node without
putting it in argv or logs, run the verification script, clean up, and return
the node's raw report.

Credential source: the owner-delivered file from issue #290
(/home/hermes-5.187.1.37-a-arch/.hermes/.env, key FULCIO_PULL_TOKEN).
Only that key is used; the publisher key is never read.
"""
import os
import re
import subprocess
import sys

NODE = "root@192.168.194.38"
ENVFILE = "/home/hermes-5.187.1.37-a-arch/.hermes/.env"
SCRIPT = "/root/otus-299/evidence/P8/20261201T0230Z-299-fulcio-cluster-pull/verify_registry_pull.py"
REMOTE_DIR = "/run/f299"


def ssh(cmd, stdin=None, timeout=600):
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", NODE, cmd],
        input=stdin, capture_output=True, timeout=timeout)


def token():
    with open(ENVFILE, "r", encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"\s*FULCIO_PULL_TOKEN\s*=\s*(\S+)\s*$", line)
            if m:
                return m.group(1)
    raise SystemExit("FULCIO_PULL_TOKEN not found in %s" % ENVFILE)


def main():
    tok = token()
    print("credential: FULCIO_PULL_TOKEN from %s (len=%d, value not printed)" % (ENVFILE, len(tok)))

    r = ssh("umask 077; rm -rf %s; mkdir -p %s && chmod 700 %s && echo OK" % (REMOTE_DIR, REMOTE_DIR, REMOTE_DIR))
    print("prepare remote dir:", r.stdout.decode().strip() or r.stderr.decode().strip())

    with open(SCRIPT, "rb") as fh:
        r = ssh("umask 077; cat > %s/verify_registry_pull.py && chmod 600 %s/verify_registry_pull.py && wc -c < %s/verify_registry_pull.py"
                % (REMOTE_DIR, REMOTE_DIR, REMOTE_DIR), stdin=fh.read())
    print("deliver script:", r.stdout.decode().strip(), r.stderr.decode().strip()[:200])

    r = ssh("umask 077; cat > %s/pull.token && chmod 600 %s/pull.token && stat -c 'mode=%%a size=%%s' %s/pull.token"
            % (REMOTE_DIR, REMOTE_DIR, REMOTE_DIR), stdin=tok.encode())
    print("deliver credential:", r.stdout.decode().strip(), r.stderr.decode().strip()[:200])

    r = ssh("python3 %s/verify_registry_pull.py; echo \"EXIT=$?\"" % REMOTE_DIR, timeout=900)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    print(out)
    if err.strip():
        print("--- stderr ---")
        print(err[:2000])

    ok = "EXIT=0" in out
    r2 = ssh("rm -rf %s; test ! -e %s && echo CLEANED" % (REMOTE_DIR, REMOTE_DIR))
    print("cleanup:", r2.stdout.decode().strip())
    print("driver: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
