#!/usr/bin/env python3
"""P8C #264 — CLI for building and verifying RFC 6962 SCTs, fully offline.

Wraps the single implementation in ``sct_rfc6962.py``. All keys are one-time,
generated locally. ``verify`` takes the CT log PUBLIC key from a separate PEM
file (never the private key) — the public key is set independently of signing.

Exit codes (``verify``):
    0  VALID             log_id matches AND ECDSA-SHA256 signature verified
    1  NO_SCT            cert carries no SCT extension and no --sct supplied
    2  LOGID_MISMATCH    SCT.log_id != SHA256(supplied public key SPKI)
    3  SIGNATURE_INVALID log_id matches but signature over the reconstructed
                         digitally-signed struct does not verify
    4  MALFORMED         SCT bytes unparseable
    5  UNSUPPORTED       unsupported hash/signature algorithm or entry type
    6  usage / I/O error
"""

from __future__ import annotations

import argparse
import datetime
import sys
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

import sct_rfc6962 as sct

# exit codes for verify
EXIT = {
    sct.STATUS_VALID: 0,
    sct.STATUS_NO_SCT: 1,
    sct.STATUS_LOGID_MISMATCH: 2,
    sct.STATUS_SIGNATURE_INVALID: 3,
    sct.STATUS_MALFORMED: 4,
    sct.STATUS_UNSUPPORTED: 5,
}


# --- key + cert helpers ------------------------------------------------------

def _load_private_key(path: str):
    return serialization.load_pem_private_key(open(path, "rb").read(),
                                              password=None)


def _load_public_key(path: str):
    data = open(path, "rb").read()
    try:
        return serialization.load_pem_public_key(data)
    except Exception:
        # fall back to a certificate (extract its public key)
        return x509.load_pem_x509_certificate(data).public_key()


def _load_cert(path: str) -> x509.Certificate:
    return x509.load_pem_x509_certificate(open(path, "rb").read())


def _write_pem(path: str, data: bytes) -> None:
    with open(path, "wb") as fh:
        fh.write(data)


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def cmd_keygen(args) -> int:
    key = ec.generate_private_key(ec.SECP256R1())
    _write_pem(args.priv, key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    _write_pem(args.pub, key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo))
    log_id = sct.compute_log_id(key.public_key())
    print("log_id=%s" % log_id.hex())
    return 0


def cmd_gen_ca(args) -> int:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, args.cn)])
    now = _now()
    builder = (x509.CertificateBuilder()
               .subject_name(name).issuer_name(name)
               .public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(days=1))
               .not_valid_after(now + datetime.timedelta(days=3650)))
    builder = builder.add_extension(
        x509.BasicConstraints(ca=True, path_length=1), critical=True)
    builder = builder.add_extension(
        x509.KeyUsage(key_cert_sign=True, crl_sign=True,
                      digital_signature=False, content_commitment=False,
                      key_encipherment=False, data_encipherment=False,
                      key_agreement=False, encipher_only=False,
                      decipher_only=False), critical=True)
    cert = builder.sign(key, hashes.SHA256())
    _write_pem(args.cert, cert.public_bytes(serialization.Encoding.PEM))
    _write_pem(args.key, key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return 0


def _build_leaf(ca_cert, ca_key, leaf_key, cn, san, poison=False,
                serial=None, special=None, now=None):
    if now is None:
        now = _now()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    builder = (x509.CertificateBuilder()
               .subject_name(subject)
               .issuer_name(ca_cert.subject)
               .public_key(leaf_key.public_key())
               .serial_number(serial if serial is not None
                              else x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(days=1))
               .not_valid_after(now + datetime.timedelta(days=365)))
    builder = builder.add_extension(
        x509.BasicConstraints(ca=False, path_length=None), critical=True)
    builder = builder.add_extension(
        x509.KeyUsage(digital_signature=True, content_commitment=False,
                      key_encipherment=False, data_encipherment=False,
                      key_agreement=False, key_cert_sign=False, crl_sign=False,
                      encipher_only=False, decipher_only=False), critical=True)
    builder = builder.add_extension(
        x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
        critical=False)
    builder = builder.add_extension(
        x509.SubjectAlternativeName([x509.DNSName(san)]), critical=False)
    if poison:
        # poison extnValue is ASN.1 NULL (DER 05 00), critical per RFC 6962 3.1
        builder = builder.add_extension(
            x509.UnrecognizedExtension(
                x509.ObjectIdentifier(sct.OID_PRECERT_POISON), b"\x05\x00"),
            critical=True)
    if special is not None:
        oid, value, critical = special
        builder = builder.add_extension(
            x509.UnrecognizedExtension(x509.ObjectIdentifier(oid), value),
            critical=critical)
    return builder.sign(ca_key, hashes.SHA256())


def cmd_gen_leaf(args) -> int:
    ca = _load_cert(args.ca)
    ca_key = _load_private_key(args.ca_key)
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    cert = _build_leaf(ca, ca_key, leaf_key, args.cn, args.san)
    _write_pem(args.out, cert.public_bytes(serialization.Encoding.PEM))
    _write_pem(args.key, leaf_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return 0


def cmd_gen_precert(args) -> int:
    ca = _load_cert(args.ca)
    ca_key = _load_private_key(args.ca_key)
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    cert = _build_leaf(ca, ca_key, leaf_key, args.cn, args.san, poison=True)
    _write_pem(args.out, cert.public_bytes(serialization.Encoding.PEM))
    _write_pem(args.key, leaf_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    return 0


def cmd_gen_embedded(args) -> int:
    """Build a precert + its SCT + the matching final cert with the SCT embedded.

    Deterministic fixture for the embedded-SCT verification path: the precert
    (poison) and the final cert (SCT-list) share ONE leaf key, serial number and
    validity window, so ``strip_sct_list_from_tbs(final.tbs)`` equals
    ``strip_poison_from_tbs(precert.tbs)`` — the exact RFC 6962 precert signed
    entry the log actually signed.
    """
    ca = _load_cert(args.ca)
    ca_key = _load_private_key(args.ca_key)
    log_key = _load_private_key(args.log_key)
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    serial = (args.serial if args.serial is not None
              else x509.random_serial_number())
    now = _now()

    # 1) precert: poison extension in place of the SCT list.
    precert = _build_leaf(ca, ca_key, leaf_key, args.cn, args.san,
                          special=(sct.OID_PRECERT_POISON, b"\x05\x00", True),
                          serial=serial, now=now)
    # 2) sign the SCT over the poison-free precert entry.
    log_id = sct.compute_log_id(log_key.public_key())
    ts = (args.timestamp if args.timestamp is not None
          else int(time.time() * 1000))
    ikh = sct.issuer_key_hash(ca.public_key())
    core_tbs = sct.strip_poison_from_tbs(precert.tbs_certificate_bytes)
    sct_bytes = sct.build_sct(log_key, log_id, ts, sct.LOG_ENTRY_TYPE_PRECERT,
                              ikh + core_tbs)
    # 3) final cert: SCT-list extension in place of the poison extension
    #    (SignedCertificateTimestampList ::= OCTET STRING wrapping the TLS list).
    sct_list = sct.encode_sct_list([sct_bytes])
    wrapped = b"\x04" + sct._der_len_enc(len(sct_list)) + sct_list
    final = _build_leaf(ca, ca_key, leaf_key, args.cn, args.san,
                        special=(sct.OID_SCT_LIST, wrapped, False),
                        serial=serial, now=now)

    _write_pem(args.cert, final.public_bytes(serialization.Encoding.PEM))
    _write_pem(args.key, leaf_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    open(args.sct, "wb").write(sct_bytes)
    print("log_id=%s ts=%d sct_bytes=%d serial=%d" %
          (log_id.hex(), ts, len(sct_bytes), serial))
    return 0


def cmd_sign(args) -> int:
    log_key = _load_private_key(args.log_key)
    log_id = sct.compute_log_id(log_key.public_key())
    # RFC 6962 timestamps are milliseconds since the epoch (§3.2).
    ts = args.timestamp if args.timestamp is not None else int(time.time() * 1000)
    if args.entry_type == "x509":
        cert = _load_cert(args.cert)
        signed_entry = cert.public_bytes(serialization.Encoding.DER)
    elif args.entry_type == "precert":
        precert = _load_cert(args.cert)
        ca = _load_cert(args.issuer_cert)
        ikh = sct.issuer_key_hash(ca.public_key())
        # RFC 6962 §3.2: the signed tbs_certificate has NO poison extension.
        tbs = sct.strip_poison_from_tbs(precert.tbs_certificate_bytes)
        signed_entry = ikh + tbs
    else:
        print("unknown entry_type", file=sys.stderr)
        return 6
    raw = sct.build_sct(log_key, log_id, ts,
                        sct.LOG_ENTRY_TYPE_X509 if args.entry_type == "x509"
                        else sct.LOG_ENTRY_TYPE_PRECERT,
                        signed_entry)
    open(args.out, "wb").write(raw)
    print("log_id=%s ts=%d sct_bytes=%d" % (log_id.hex(), ts, len(raw)))
    return 0


def _report(status: str, detail: str) -> int:
    print("STATUS=%s DETAIL=%s" % (status, detail))
    return EXIT[status]


def cmd_verify(args) -> int:
    pub = _load_public_key(args.log_pub)
    entry_type = (sct.LOG_ENTRY_TYPE_X509 if args.entry_type == "x509"
                  else sct.LOG_ENTRY_TYPE_PRECERT)

    if args.entry_type == "x509":
        cert = _load_cert(args.cert)
        signed_entry = cert.public_bytes(serialization.Encoding.DER)
        if args.sct:
            status, detail = sct.verify_sct(pub, open(args.sct, "rb").read(),
                                            entry_type, signed_entry)
            return _report(status, detail)
        # no --sct: verify the cert's embedded SCT-list extension (RFC 6962 3.3).
        # An embedded SCT is a precert entry: issuer_key_hash(issuer SPKI) +
        # tbs_certificate with the SCT-list extension removed.
        try:
            scts = sct.extract_sct_list_from_cert_der(signed_entry)
        except ValueError as exc:
            return _report(sct.STATUS_MALFORMED,
                           "embedded SCT-list extraction failed: %s" % exc)
        if not scts:
            return _report(sct.STATUS_NO_SCT,
                           "cert embedded SCT-list extension absent")
        if args.issuer_cert:
            issuer_pub = _load_cert(args.issuer_cert).public_key()
        elif cert.issuer == cert.subject:
            issuer_pub = cert.public_key()  # self-issued: direct issuer == leaf
        else:
            print("embedded SCT verify requires --issuer-cert for a "
                  "non-self-issued cert", file=sys.stderr)
            return 6
        status, detail = sct.verify_embedded_sct_list(pub, signed_entry,
                                                      issuer_pub)
        return _report(status, detail)
    elif args.entry_type == "precert":
        if not args.sct or not args.issuer_cert:
            print("precert verify requires --sct and --issuer-cert", file=sys.stderr)
            return 6
        precert = _load_cert(args.cert)
        ca = _load_cert(args.issuer_cert)
        ikh = sct.issuer_key_hash(ca.public_key())
        # RFC 6962 §3.2: reconstruct the poison-free TBSCertificate.
        tbs = sct.strip_poison_from_tbs(precert.tbs_certificate_bytes)
        signed_entry = ikh + tbs
        raw = open(args.sct, "rb").read()
        status, detail = sct.verify_sct(pub, raw, entry_type, signed_entry)
        return _report(status, detail)
    else:
        print("unknown entry_type", file=sys.stderr)
        return 6


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="RFC 6962 SCT build/verify (offline)")
    sub = p.add_subparsers(dest="cmd", required=True)

    k = sub.add_parser("keygen", help="generate a one-time CT log keypair")
    k.add_argument("--priv", required=True)
    k.add_argument("--pub", required=True)
    k.set_defaults(func=cmd_keygen)

    c = sub.add_parser("gen-ca", help="generate a test CA")
    c.add_argument("--cert", required=True)
    c.add_argument("--key", required=True)
    c.add_argument("--cn", default="Test CT CA")
    c.set_defaults(func=cmd_gen_ca)

    g = sub.add_parser("gen-leaf", help="generate a leaf cert (no SCT)")
    g.add_argument("--ca", required=True)
    g.add_argument("--ca-key", required=True)
    g.add_argument("--cn", default="leaf.example.test")
    g.add_argument("--san", default="leaf.example.test")
    g.add_argument("--out", required=True)
    g.add_argument("--key", required=True)
    g.set_defaults(func=cmd_gen_leaf)

    pc = sub.add_parser("gen-precert", help="generate a precert (poison ext)")
    pc.add_argument("--ca", required=True)
    pc.add_argument("--ca-key", required=True)
    pc.add_argument("--cn", default="leaf.example.test")
    pc.add_argument("--san", default="leaf.example.test")
    pc.add_argument("--out", required=True)
    pc.add_argument("--key", required=True)
    pc.set_defaults(func=cmd_gen_precert)

    e = sub.add_parser("gen-embedded",
                       help="generate precert + its SCT + final cert with the "
                            "SCT embedded")
    e.add_argument("--ca", required=True)
    e.add_argument("--ca-key", required=True)
    e.add_argument("--log-key", required=True)
    e.add_argument("--cn", default="embedded.example.test")
    e.add_argument("--san", default="embedded.example.test")
    e.add_argument("--serial", type=int)
    e.add_argument("--timestamp", type=int)
    e.add_argument("--cert", required=True, help="output final cert (with SCT)")
    e.add_argument("--key", required=True, help="output leaf private key")
    e.add_argument("--sct", required=True, help="output detached SCT (cross-check)")
    e.set_defaults(func=cmd_gen_embedded)

    s = sub.add_parser("sign", help="build + sign an SCT")
    s.add_argument("--log-key", required=True)
    s.add_argument("--entry-type", choices=["x509", "precert"], required=True)
    s.add_argument("--cert", required=True)
    s.add_argument("--issuer-cert", help="required for precert")
    s.add_argument("--timestamp", type=int)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_sign)

    v = sub.add_parser("verify", help="verify an SCT against a public key")
    v.add_argument("--log-pub", required=True)
    v.add_argument("--entry-type", choices=["x509", "precert"], required=True)
    v.add_argument("--cert", required=True)
    v.add_argument("--sct", help="SCT file (else read from cert extension)")
    v.add_argument("--issuer-cert",
                   help="required for precert; optional for embedded x509 "
                        "(self-issued certs fall back to their own key)")
    v.set_defaults(func=cmd_verify)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001 - report any failure as usage/I/O
        print("ERROR: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 6


if __name__ == "__main__":
    sys.exit(main())
