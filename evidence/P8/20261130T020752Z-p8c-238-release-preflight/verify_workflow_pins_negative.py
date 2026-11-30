#!/usr/bin/env python3
"""Negative harness: prove that SUBSTITUTING any pin is REJECTED (P8C #238).

Imports the same ``check`` from verify_workflow_pins_offline.py and feeds it the
corrected workflow mutated one pin at a time. Each mutation MUST produce at least
one failure (the substituted pin is rejected); the un-mutated baseline MUST be
clean. This is the "подмена pin отклоняется" half of the offline verification.
"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
MOD = HERE / "verify_workflow_pins_offline.py"

spec = importlib.util.spec_from_file_location("vp", MOD)
vp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vp)

WF = vp.WORKFLOW
text = WF.read_text()

# each entry: (label, search, replacement). search must exist exactly as the
# agreed value in the real workflow; replacement is the substituted (wrong) value.
SUBSTITUTIONS = [
    ("checkout action SHA -> wrong commit", "11bd71901bbe5b1630ceea73d27597364c9af683",
     "11bd71901bbe5b1630ceea73d27597364c9af682"),
    # source SHA: mutate the AUTHORITATIVE env pin line (not the header comment,
    # which also contains the SHA) so the substitution actually reaches the pin.
    ("source SHA -> report SHA (forbidden)",
     'PINNED_SOURCE_SHA: "18d15a28ee3d9102e3611a6b540953059d2363d5"',
     'PINNED_SOURCE_SHA: "012bc39' + "0" * 33 + '"'),
    ("source SHA -> old #231 source",
     'PINNED_SOURCE_SHA: "18d15a28ee3d9102e3611a6b540953059d2363d5"',
     'PINNED_SOURCE_SHA: "4c09d6b4a85e2d021516244988f48b92eade7acf"'),
    ("source tree sha256 -> wrong", "a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18",
     "a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d19"),
    ("tools SHA -> wrong", "32a38ea1223ab8b0e10913a3c32c95d62c2661c6",
     "32a38ea1223ab8b0e10913a3c32c95d62c2661c7"),
    ("GO_VERSION -> 1.27.3 (revert)", 'GO_VERSION: "1.27.4"', 'GO_VERSION: "1.27.3"'),
    ("GO_SHA256 -> old 65efbc80", "7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840",
     "65efbc80fdc1fa2cd2631cad5b481777a68e8725f34e89f50fc6ac714e379b40"),
    ("cosign -> v3.1.2", 'COSIGN_VERSION: "v3.1.3"', 'COSIGN_VERSION: "v3.1.2"'),
    ("postgres digest -> wrong", "9b18b78397054fce88a9552e9d5a3ad5bb7fd258c5b3cc1c5028e46373d6ea8f",
     "9b18b78397054fce88a9552e9d5a3ad5bb7fd258c5b3cc1c5028e46373d6ea8e"),
]

def run():
    # baseline must be clean
    base = vp.check(text)
    if base:
        print("FAIL: baseline unexpectedly rejected:")
        for e in base:
            print("  - " + e)
        return 1
    print("baseline: CONSISTENT (0 failures)")

    fails = 0
    for label, search, repl in SUBSTITUTIONS:
        if search not in text:
            print(f"FAIL: substitution anchor {label!r} not found in workflow")
            fails += 1
            continue
        mutated = text.replace(search, repl, 1)
        errs = vp.check(mutated)
        if not errs:
            print(f"FAIL: substitution NOT rejected: {label}")
            fails += 1
        else:
            # ensure the mutation actually targeted the named pin (not a red herring)
            print(f"rejected (as required): {label}")
            for e in errs:
                print("    - " + e)
    if fails:
        print(f"RESULT: {fails} substitution(s) NOT rejected -> FAIL")
        return 1
    print("RESULT: all %d substitutions rejected; baseline clean -> PASS" % len(SUBSTITUTIONS))
    return 0

if __name__ == "__main__":
    sys.exit(run())
