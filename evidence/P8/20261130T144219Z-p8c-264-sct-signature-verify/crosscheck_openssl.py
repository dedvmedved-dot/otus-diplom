#!/usr/bin/env python3
"""P8C #264 — independent cross-check of the SCT signature via the ``openssl``
CLI (NOT the ``cryptography`` library), over the SAME reconstructed
digitally-signed struct.

Two checks, both using only the PUBLIC key (``--pub``), so the verification is
genuinely independent of the signing path:

  1. log_id  == SHA-256(DER SPKI)  — ``openssl pkey -pubout -outform DER | sha256sum``
  2. ECDSA-SHA256 signature over the reconstructed struct — ``openssl dgst -sha256
     -verify <pub> -signature sig.der siginput.bin``

Exit 0 iff both openssl checks pass.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

import sct_rfc6962 as sct


def _openssl_spki_der(pub_pem: Path) -> bytes:
    out = subprocess.run(
        ["openssl", "pkey", "-pubin", "-in", str(pub_pem), "-outform", "DER"],
        capture_output=True, check=True)
    return out.stdout


def check_log_id(pub_pem: Path, sct_path: Path) -> tuple[bool, str]:
    spki = _openssl_spki_der(pub_pem)
    h = subprocess.run(["sha256sum"], input=spki, capture_output=True, check=True)
    openssl_log_id = h.stdout.decode().split()[0]
    ours = sct.parse_sct(sct_path.read_bytes()).log_id.hex()
    ok = openssl_log_id == ours
    return ok, "openssl log_id=%s  sct.log_id=%s  match=%s" % (
        openssl_log_id, ours, ok)


def check_signature(pub_pem: Path, cert_path: Path, sct_path: Path,
                    timestamp: int, entry_type: str,
                    issuer_cert: Path | None) -> tuple[bool, str]:
    s = sct.parse_sct(sct_path.read_bytes())
    if entry_type == "x509":
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        signed_entry = cert.public_bytes(serialization.Encoding.DER)
        msg = sct.signature_input_x509(s.version, s.timestamp, signed_entry,
                                       s.extensions)
    elif entry_type == "precert":
        if issuer_cert is None:
            raise ValueError("precert cross-check requires --issuer-cert")
        precert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        ca = x509.load_pem_x509_certificate(issuer_cert.read_bytes())
        # RFC 6962 §3.2: poison-free TBSCertificate in the signed entry.
        tbs = sct.strip_poison_from_tbs(precert.tbs_certificate_bytes)
        signed_entry = (sct.issuer_key_hash(ca.public_key()) + tbs)
        msg = sct.signature_input_precert(s.version, s.timestamp,
                                          signed_entry[:32], signed_entry[32:],
                                          s.extensions)
    elif entry_type == "embedded":
        if issuer_cert is None:
            raise ValueError("embedded cross-check requires --issuer-cert")
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        ca = x509.load_pem_x509_certificate(issuer_cert.read_bytes())
        # RFC 6962 §3.2: an embedded SCT is a precert entry over the final
        # cert's TBSCertificate with the SCT-list extension removed.
        tbs = sct.strip_sct_list_from_tbs(cert.tbs_certificate_bytes)
        signed_entry = (sct.issuer_key_hash(ca.public_key()) + tbs)
        msg = sct.signature_input_precert(s.version, s.timestamp,
                                          signed_entry[:32], signed_entry[32:],
                                          s.extensions)
    else:
        raise ValueError("bad entry_type")

    sig = s.signature
    # write msg + sig to temp files and verify with openssl
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "siginput.bin").write_bytes(msg)
        (td / "sig.der").write_bytes(sig)
        out = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(pub_pem),
             "-signature", str(td / "sig.der"), str(td / "siginput.bin")],
            capture_output=True, text=True)
    ok = "Verified OK" in out.stdout or "Verified OK" in out.stderr
    return ok, ("openssl dgst -verify: %s (rc=%d)" %
                ((out.stdout + out.stderr).strip(), out.returncode))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--pub", required=True)
    p.add_argument("--cert", required=True)
    p.add_argument("--sct", required=True)
    p.add_argument("--timestamp", type=int, required=True)
    p.add_argument("--entry-type", choices=["x509", "precert", "embedded"],
                   required=True)
    p.add_argument("--issuer-cert")
    a = p.parse_args()

    ok1, d1 = check_log_id(Path(a.pub), Path(a.sct))
    ok2, d2 = check_signature(Path(a.pub), Path(a.cert), Path(a.sct),
                              a.timestamp, a.entry_type,
                              Path(a.issuer_cert) if a.issuer_cert else None)
    print("[openssl] log_id  : %s" % d1)
    print("[openssl] signature: %s" % d2)
    print("OPENSSL_CROSSCHECK=%s" % ("PASS" if (ok1 and ok2) else "FAIL"))
    return 0 if (ok1 and ok2) else 1


if __name__ == "__main__":
    sys.exit(main())
