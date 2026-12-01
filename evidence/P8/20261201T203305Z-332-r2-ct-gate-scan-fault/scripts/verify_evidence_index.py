#!/usr/bin/env python3
"""P8C #327 - mechanical completeness check of an evidence INDEX.md.

The #324 architecture review found the index promising 37 files while one of them
(`11-stand-issued-leaf.pem`) was never committed, so the package could not be
reproduced from a clean clone. Re-issuing the certificate to recreate that file is
forbidden; the fix is to commit the exact bytes that were issued at the stand and
to make the index self-checking.

This script parses the `| file | bytes | sha256 |` table of an INDEX.md and
verifies every listed entry against the file on disk: presence, exact size and
exact sha256. Files on disk that are NOT listed are reported too (unlisted), so an
index cannot quietly drift out of date.

Usage: verify_evidence_index.py evidence/P8/<dir>/INDEX.md [--allow-unlisted scripts/*]
Exit code 0 == every listed entry is present and byte-exact.
"""
import argparse
import hashlib
import fnmatch
import os
import re
import sys

ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*(\d+)\s*\|\s*`([0-9a-f]{64})`\s*\|\s*$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("index")
    ap.add_argument("--allow-unlisted", action="append", default=[],
                    help="glob (relative to the index dir) allowed to exist without being listed")
    ap.add_argument("--allow-unlisted-defaults", action="store_true",
                    help="allow INDEX.md and the scripts/ helpers that the index references by name")
    a = ap.parse_args()

    index = os.path.abspath(a.index)
    base = os.path.dirname(index)
    rows = []
    for line in open(index):
        m = ROW.match(line.rstrip("\n"))
        if m:
            rows.append((m.group(1), int(m.group(2)), m.group(3)))

    print(f"# index under test: {os.path.relpath(index)}")
    print(f"# listed entries  : {len(rows)}")
    ok = fail = 0
    listed = set()
    for name, size, digest in rows:
        listed.add(name)
        p = os.path.join(base, name)
        if not os.path.exists(p):
            print(f"MISSING  {name}")
            fail += 1
            continue
        got_size = os.path.getsize(p)
        got_sha = hashlib.sha256(open(p, "rb").read()).hexdigest()
        if got_size != size or got_sha != digest:
            print(f"MISMATCH {name}: listed {size}/{digest[:16]} on disk {got_size}/{got_sha[:16]}")
            fail += 1
            continue
        ok += 1
    print(f"PRESENT  {ok}/{len(rows)} entries byte-exact (size + sha256)")

    allowed = list(a.allow_unlisted)
    if a.allow_unlisted_defaults:
        allowed += ["INDEX.md", "scripts/*", "scripts/**"]
    unlisted = []
    for root, _dirs, files in os.walk(base):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), base)
            if rel in listed:
                continue
            if any(fnmatch.fnmatch(rel, pat) for pat in allowed):
                continue
            unlisted.append(rel)
    if unlisted:
        print(f"UNLISTED {len(unlisted)} file(s) not covered by the index:")
        for u in sorted(unlisted):
            print(f"  - {u}")
    else:
        print("UNLISTED none")

    failed = fail + len(unlisted)
    print(f"RESULT={'PASS' if not failed else 'FAIL'} listed={len(rows)} present={ok} missing_or_mismatch={fail} unlisted={len(unlisted)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())