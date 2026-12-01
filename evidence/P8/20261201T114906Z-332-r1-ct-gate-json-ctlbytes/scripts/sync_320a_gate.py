#!/usr/bin/env python3
"""Rewrite the gate script embedded in 320a-ct-enable.patch from
ctlog-get-roots-gate.sh and prove the rewritten patch still applies.

The script sits in the added values block as a YAML literal block (`- |`), and git
represents each line as `+` followed by the 12-space YAML indent plus the line
itself; an empty script line is a bare `+`. Because the script is part of the added
hunk, its line count is part of the hunk header: the header is recomputed from the
hunk body after the rewrite (a stale `+394` makes `git apply` reject the patch),
and the post-image blob hash in the `index` line is recomputed from the applied
result. The tool then applies the patch to a copy of the baseline in a temp git
repo and checks that the embedded script equals ctlog-get-roots-gate.sh byte for
byte, which is the same invariant build_limited_package.py enforces.

Usage:
  sync_320a_gate.py --patch 320a-ct-enable.patch --gate ctlog-get-roots-gate.sh \
      [--baseline values-baseline.yaml] [--check]
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

INDENT = " " * 12
MARK = "+" + INDENT
HUNK = re.compile(r"^@@ -(\d+),(\d+) \+(\d+),(\d+) @@(.*)$")
INDEX = re.compile(r"^index ([0-9a-f]+)\.\.([0-9a-f]+)( \d+)$")


def block_span(lines):
    """(start, end) of the embedded script lines: after `- |`, while prefixed."""
    start = None
    for i, l in enumerate(lines):
        if l.rstrip("\n") == "+          - |":
            start = i + 1
            break
    if start is None:
        raise SystemExit("the `- |` literal block marker was not found")
    end = start
    while end < len(lines) and (lines[end].startswith(MARK) or lines[end].rstrip("\n") == "+"):
        end += 1
    return start, end


def extract(lines):
    s, e = block_span(lines)
    out = []
    for l in lines[s:e]:
        l = l.rstrip("\n")
        out.append(l[1 + len(INDENT):] if l.startswith(MARK) else "")
    return "".join(x + "\n" for x in out)


def embed(gate):
    """The patch lines carrying `gate` (a trailing newline in the file is stripped)."""
    body = gate.split("\n")
    if body and body[-1] == "":
        body = body[:-1]
    return [("+" + INDENT + l if l else "+") + "\n" for l in body]


def fix_hunks(lines):
    """Recompute every `@@ -a,b +c,d @@` count from the hunk body itself."""
    fixed, i = list(lines), 0
    while i < len(fixed):
        m = HUNK.match(fixed[i].rstrip("\n"))
        if not m:
            i += 1
            continue
        old_n = new_n = 0
        j = i + 1
        while j < len(fixed):
            l = fixed[j]
            if l.startswith("@@") or l.startswith("diff --git"):
                break
            if l.startswith("+"):
                new_n += 1
            elif l.startswith("-"):
                old_n += 1
            elif l.startswith(" ") or l.rstrip("\n") == "":
                old_n += 1
                new_n += 1
            else:
                break
            j += 1
        if (int(m.group(2)), int(m.group(4))) != (old_n, new_n):
            fixed[i] = f"@@ -{m.group(1)},{old_n} +{m.group(3)},{new_n} @@{m.group(5)}\n"
            print(f"hunk header {m.group(0).split(' @@')[0]} -> -{old_n} +{new_n}")
        i = j
    return fixed


def apply_and_read(patch, baseline, work):
    """Apply the patch to the baseline in a temp git repo; return the values text."""
    repo = os.path.join(work, "repo")
    os.makedirs(os.path.join(repo, "manifests", "sigstore"))
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    tgt = os.path.join(repo, "manifests", "sigstore", "values.yaml")
    shutil.copyfile(baseline, tgt)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    r = subprocess.run(["git", "apply", os.path.abspath(patch)], cwd=repo,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"git apply failed:\n{r.stderr}")
    return open(tgt, encoding="utf-8").read(), tgt


def blob_hash(path):
    r = subprocess.run(["git", "hash-object", "--path=manifests/sigstore/values.yaml", path],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--patch", required=True)
    ap.add_argument("--gate", required=True)
    ap.add_argument("--baseline", help="default: values-baseline.yaml next to the patch")
    ap.add_argument("--check", action="store_true", help="only report whether the patch is in sync")
    a = ap.parse_args()
    baseline = a.baseline or os.path.join(os.path.dirname(os.path.abspath(a.patch)),
                                          "values-baseline.yaml")

    lines = open(a.patch, encoding="utf-8").readlines()
    gate = open(a.gate, encoding="utf-8").read()
    cur = extract(lines)
    same = cur == gate
    print(f"embedded {len(cur)} bytes / {len(cur.splitlines())} lines, "
          f"gate {len(gate)} bytes / {len(gate.splitlines())} lines, in sync: {same}")
    if a.check:
        return 0 if same else 1

    if not same:
        s, e = block_span(lines)
        new = lines[:s] + embed(gate) + lines[e:]
        print(f"rewrote the embedded block: {e - s} -> {len(embed(gate))} lines")
        lines = new
    # the header counts are recomputed even when the block already matches: an
    # earlier edit could have left them stale, and git apply rejects that
    lines = fix_hunks(lines)
    open(a.patch, "w", encoding="utf-8").writelines(lines)

    work = tempfile.mkdtemp(prefix="sync320a-")
    try:
        text, tgt = apply_and_read(a.patch, baseline, work)
        post = blob_hash(tgt)
        lines = open(a.patch, encoding="utf-8").readlines()
        for i, l in enumerate(lines):
            m = INDEX.match(l.rstrip("\n"))
            if m and m.group(2) != post[:len(m.group(2))]:
                lines[i] = f"index {m.group(1)}..{post[:len(m.group(2))]}{m.group(3)}\n"
                print(f"index line {m.group(1)}..{m.group(2)} -> ..{post[:len(m.group(2))]}")
        open(a.patch, "w", encoding="utf-8").writelines(lines)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    # prove the committed patch applies AND carries the gate byte for byte
    work = tempfile.mkdtemp(prefix="sync320a-verify-")
    try:
        text, _tgt = apply_and_read(a.patch, baseline, work)
        sys.path.insert(0, os.path.dirname(os.path.abspath(a.patch)))
        import yaml
        kit = yaml.safe_load(text)["fulcio"]["init"]["extraInitContainers"][0]
        ok = kit["command"][2] == gate and kit["name"] == "verify-ctlog-get-roots"
        print(f"git apply --check: OK; embedded script == gate: {ok} "
              f"({len(kit['command'][2])} bytes, sha256 "
              f"{hashlib.sha256(kit['command'][2].encode()).hexdigest()[:16]}...)")
        return 0 if ok else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())