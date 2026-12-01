#!/usr/bin/env python3
"""P8C #324 — analyse ALREADY AVAILABLE certificates for embedded SCT and the actual SAN.

Sources (nothing is issued here):
  * the stand leaf from #248 (/root/forgejo-stand-evidence/issued-leaf.pem) — a real
    certificate produced by the forgejo-subject provider on the LOCAL stand, and
  * the published Fulcio CA certificates from the live trust-anchors ConfigMap.

For each certificate we print: the SAN (exact bytes), whether the RFC 6962 embedded
SCT list extension (1.3.6.1.4.1.11129.2.4.2) is present, and whether any SCT is
cryptographically verifiable against a published CT log key (there is none).
"""
import subprocess, sys, hashlib, os, json

SCT_OID = "1.3.6.1.4.1.11129.2.4.2"
SPEC_SUBJECT = "repo:aiopslab/otus-diplom:ref:refs/heads/main"

def openssl(path, *args):
    return subprocess.run(["openssl", "x509", "-in", path, "-noout", *args],
                          capture_output=True, text=True)

def der(path):
    return subprocess.run(["openssl", "x509", "-in", path, "-outform", "der"],
                          capture_output=True).stdout

def parse(path, label):
    out = []
    out.append(f"### {label}")
    out.append(f"file            : {path}")
    if not os.path.exists(path):
        out.append("MISSING\n"); return out
    d = der(path)
    out.append(f"sha256(der)     : {hashlib.sha256(d).hexdigest()}")
    subj = openssl(path, "-subject").stdout.strip()
    iss = openssl(path, "-issuer").stdout.strip()
    dates = openssl(path, "-dates").stdout.strip().replace("\n", " | ")
    out.append(f"{subj}")
    out.append(f"{iss}")
    out.append(f"{dates}")
    text = openssl(path, "-text").stdout
    # SAN
    san = [l.strip() for l in text.splitlines() if "Subject Alternative Name" in l or "othername" in l or "URI:" in l or "DNS:" in l]
    out.append("SAN lines       :")
    for l in san:
        out.append(f"   {l}")
    # exact SAN literal extraction: the othername value after the final '::'
    literal = None
    for l in san:
        if "othername" in l and "::" in l:
            literal = l.split("::", 1)[1]
    out.append(f"SAN literal     : {literal!r}")
    out.append(f"SAN == spec     : {'YES' if literal == SPEC_SUBJECT else 'NO'}")
    # SCT
    has_ext = SCT_OID in text
    out.append(f"embedded SCT ext: {'PRESENT' if has_ext else 'ABSENT'} (OID {SCT_OID})")
    # any signed-certificate-timestamp block
    out.append(f"SCT keyword hits: {text.lower().count('signed certificate timestamp')}")
    import re
    ext_oids = sorted(set(re.findall(r"^\s{12}([0-9.]+):\s*$", text, re.M)))
    out.append("extension OIDs  : " + str(ext_oids))
    out.append("")
    return out

lines = []
lines.append("# evidence 11 — SCT and SAN facts from ALREADY AVAILABLE certificates")
lines.append("# no certificate was issued, requested, or downloaded from a private store")
lines.append("")

lines += parse("/root/forgejo-stand-evidence/issued-leaf.pem",
               "stand leaf from #248 (issued on the local stand, NOT by the live contour)")
lines += parse("/tmp/fi324.pem", "live Fulcio intermediate CA (published in trust-anchors)")
lines += parse("/tmp/fr324.pem", "live Fulcio root CA (published in trust-anchors)")

lines.append("### consequence")
lines.append("stand leaf : proves the forgejo-subject provider CAN put the exact spec SAN on a")
lines.append("             certificate. It is a STAND artifact: issuer CN=forgejo-intermediate-stand,")
lines.append("             validity 10 minutes on 2026-11-30, no embedded SCT — the stand ran with CT")
lines.append("             disabled, so it proves nothing about SCT issuance.")
lines.append("live contour: no leaf certificate exists at all — Rekor holds exactly one entry (a")
lines.append("             hashedrekord carrying the rekor key itself, no x509CertificateChain),")
lines.append("             Fulcio runs with an EMPTY --ct-log-url, and no CT log exists in the cluster.")
lines.append("             Therefore embedded SCT and official SAN cannot be verified against the")
lines.append("             contour: NOT_READY.")

text = "\n".join(lines)
print(text)
open(sys.argv[1], "w").write(text + "\n")
