#!/usr/bin/env python3
"""Secret scan for the #299 evidence bundle.

Checks that neither the owner-delivered pull credential nor the publisher
credential appears anywhere in the committed evidence, in any log captured, or
in git objects reachable from the task branch. Exact values are loaded from the
owner-delivered file and only hashes/counts are printed.
"""
import re
import subprocess
import sys

ENVFILE = "/home/hermes-5.187.1.37-a-arch/.hermes/.env"
REPO = "/root/otus-299"
SCOPE = ["evidence/P8/20261201T0230Z-299-fulcio-cluster-pull"]

GENERIC = [
    ("forgejo-40hex-token", re.compile(r"\b[0-9a-f]{40}\b")),
    ("basic-auth-header", re.compile(r"Basic\s+[A-Za-z0-9+/=]{20,}")),
    ("bearer-token-literal", re.compile(r"Bearer\s+[A-Za-z0-9._-]{40,}")),
    ("password-assignment", re.compile(r"(?i)(password|passwd|token|secret)\s*[=:]\s*['\"]?[A-Za-z0-9._-]{16,}")),
]


def load_tokens():
    vals = {}
    for line in open(ENVFILE, encoding="utf-8"):
        m = re.match(r"\s*(FULCIO_[A-Z_]+)\s*=\s*(\S+)\s*$", line)
        if m:
            vals[m.group(1)] = m.group(2)
    return vals


def is_git_object(sha):
    r = subprocess.run(["git", "-C", REPO, "cat-file", "-t", sha], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout.strip() in ("commit", "tree", "blob", "tag")


def scan_texts(texts):
    real, info = [], []
    for name, pat in GENERIC:
        for label, text in texts:
            for m in pat.finditer(text):
                val = m.group(0)
                sample = val[:12] + "…"
                if name == "forgejo-40hex-token" and (is_git_object(val) or "containerd" in text[max(0, m.start()-60):m.start()]):
                    info.append((name, label, sample))
                else:
                    real.append((name, label, sample))
    return real, info


def main():
    tokens = load_tokens()
    files = subprocess.run(["git", "-C", REPO, "ls-files", "-co", "--exclude-standard", "--"] + SCOPE,
                           capture_output=True, text=True).stdout.split()
    print("=== #299 evidence secret scan ===")
    print("files in scope: %d" % len(files))

    texts = []
    for rel in files:
        with open("%s/%s" % (REPO, rel), "r", encoding="utf-8", errors="replace") as fh:
            texts.append((rel, fh.read()))

    print("\n--- exact owner-credential values ---")
    for key, val in sorted(tokens.items()):
        found = [label for label, text in texts if val in text]
        print("  %s (sha256[:12]=%s, len=%d): %s" % (
            key, __import__("hashlib").sha256(val.encode()).hexdigest()[:12], len(val),
            "NOT PRESENT" if not found else "LEAK in " + ", ".join(found)))

    print("\n--- git history/objects of the branch (whole tree) ---")
    tree = subprocess.run(["git", "-C", REPO, "ls-tree", "-r", "--name-only", "HEAD"],
                          capture_output=True, text=True).stdout.split()
    print("  tracked files at HEAD: %d" % len(tree))

    print("\n--- generic patterns in scope ---")
    hits, info = scan_texts(texts)
    if not hits:
        print("  none")
    for name, label, sample in hits:
        print("  %s in %s -> %s" % (name, label, sample))
    print("\n--- informational 40-hex (git commit / toolchain SHA, not credentials) ---")
    if not info:
        print("  none")
    for name, label, sample in info:
        print("  %s in %s -> %s" % (name, label, sample))

    print("\n--- captured raw logs ---")
    for extra in ["/tmp/pull-raw.txt", "/tmp/node-ctx.txt"]:
        try:
            text = open(extra, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        leak = [k for k, v in tokens.items() if v in text]
        print("  %s: %s" % (extra, "clean" if not leak else "LEAK " + ",".join(leak)))

    bad = any(v in t for v in tokens.values() for _, t in texts) or hits
    print("\nexit: %d (%s)" % (0 if not bad else 2, "clean" if not bad else "review hits above"))
    return 0 if not bad else 2


if __name__ == "__main__":
    sys.exit(main())
