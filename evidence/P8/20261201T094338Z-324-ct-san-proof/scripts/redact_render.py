#!/usr/bin/env python3
"""Redact chart-generated Secret payloads from a rendered manifest before it is committed.

`helm template` fills Secret data with freshly generated RANDOM values (trillian-mysql
passwords). They are not live credentials, but no password-shaped material belongs in git.
The render stays reviewable: only Secret payload bytes are replaced.
The verifier's own comparison already redacts Secrets (see verify_ct_enable.py), so the
redacted copy is equivalent evidence for every assertion made here.
"""
import sys, json, yaml, hashlib

path = sys.argv[1]
raw = open(path, "rb").read()
before = hashlib.sha256(raw).hexdigest()
docs = [d for d in yaml.safe_load_all(raw.decode()) if d]
n = 0
for d in docs:
    if d.get("kind") == "Secret":
        for k in ("data", "stringData"):
            if d.get(k):
                d[k] = {kk: "<redacted>" for kk in d[k]}
                n += 1
text = "# RENDER — Secret payloads redacted (chart generates random values); structure untouched.\n"
text += "# raw render sha256 = %s\n" % before
text += yaml.safe_dump_all(docs, sort_keys=False, width=200)
open(path, "w").write(text)
after = hashlib.sha256(open(path, "rb").read()).hexdigest()
print(f"{path}: raw sha256={before} redacted sha256={after} secret-blocks={n}")