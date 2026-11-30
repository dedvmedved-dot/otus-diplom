#!/usr/bin/env python3
"""P8C #270 — embedded SCT (final certificate) verification harness (offline).

Extends the RFC 6962 SCT verifier to the *embedded* form: a final certificate
carries a SignedCertificateTimestampList extension (OID 1.3.6.1.4.1.11129.2.4.2).
An embedded SCT is a precert entry — the log signed
``issuer_key_hash(issuer SPKI) + tbs_certificate`` where ``tbs_certificate`` is
the final certificate's TBSCertificate with the SCT-list extension removed (the
precert carried the poison extension in its place, RFC 6962 §3.2).

Imports the SINGLE implementation in ``sct_rfc6962.py`` (shared with the CLI
``sct_tool.py`` and the detached harness ``test_sct_verify.py`` — no parallel
copies) and also drives the CLI as subprocesses to assert the exact per-case
exit codes. All keys/certs are one-time and generated locally; the log public
key used for verification is a separate PEM file, set independently of signing.

Cases (exit code -> meaning):
    case 0  valid embedded precert SCT   -> 0 VALID
    case 1  different (replaced) key     -> 2 LOGID_MISMATCH
    case 2  tampered signature           -> 3 SIGNATURE_INVALID
    case 3  absence of SCT extension     -> 1 NO_SCT
    case 4  unsupported hash algorithm   -> 5 UNSUPPORTED (library-level)
    structural: the embedded SCT is verified over the precert entry
                (issuer_key_hash + SCT-list-free TBS), NOT the whole cert.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

import sct_rfc6962 as sct

HERE = Path(__file__).resolve().parent
TOOL = str(HERE / "sct_tool.py")
TIMESTAMP = 1732900000
SERIAL = 424242


def run(*argv, check=True):
    return subprocess.run([sys.executable, TOOL, *argv],
                          capture_output=True, text=True, check=check)


class SctEmbeddedHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = cls.dir = Path(tempfile.mkdtemp(prefix="sct-embedded-"))
        # one-time CT log keypairs (log A = honest, log B = wrong key)
        run("keygen", "--priv", str(d / "ctlog.pem"),
            "--pub", str(d / "ctlog_pub.pem"))
        run("keygen", "--priv", str(d / "ctlog2.pem"),
            "--pub", str(d / "ctlog2_pub.pem"))
        # direct issuer CA + final cert with the SCT embedded (precert-signed)
        run("gen-ca", "--cert", str(d / "ca.pem"), "--key", str(d / "ca_key.pem"))
        run("gen-embedded", "--ca", str(d / "ca.pem"),
            "--ca-key", str(d / "ca_key.pem"), "--log-key", str(d / "ctlog.pem"),
            "--serial", str(SERIAL), "--timestamp", str(TIMESTAMP),
            "--cert", str(d / "final.pem"), "--key", str(d / "leaf_key.pem"),
            "--sct", str(d / "embedded.sct"))
        # a plain leaf with NO SCT extension (absence-of-SCT negative)
        run("gen-leaf", "--ca", str(d / "ca.pem"),
            "--ca-key", str(d / "ca_key.pem"),
            "--out", str(d / "leaf.pem"), "--key", str(d / "leaf_key2.pem"))

        # shared values for library-level checks
        cls.ca = x509.load_pem_x509_certificate((d / "ca.pem").read_bytes())
        cls.final_cert = x509.load_pem_x509_certificate(
            (d / "final.pem").read_bytes())
        cls.final_der = cls.final_cert.public_bytes(serialization.Encoding.DER)
        cls.sct_bytes = (d / "embedded.sct").read_bytes()

    # --- helpers -----------------------------------------------------------

    def _cli_verify(self, *argv):
        return subprocess.run([sys.executable, TOOL, "verify", *argv],
                              capture_output=True, text=True)

    def _lib_verify_embedded(self, pub_path, cert_der):
        pub = serialization.load_pem_public_key(Path(pub_path).read_bytes())
        return sct.verify_embedded_sct_list(pub, cert_der, self.ca.public_key())

    def _final_cert_with_sct(self, sct_bytes: bytes) -> Path:
        """Rebuild the final cert embedding ``sct_bytes`` (same CA + serial).

        Only the embedded SCT bytes change; the SCT-list-free TBSCertificate is
        unchanged, so the precert signed entry is unaffected.
        """
        d = self.dir
        ca = x509.load_pem_x509_certificate((d / "ca.pem").read_bytes())
        ca_key = serialization.load_pem_private_key(
            (d / "ca_key.pem").read_bytes(), password=None)
        leaf_key = serialization.load_pem_private_key(
            (d / "leaf_key.pem").read_bytes(), password=None)
        import datetime
        from cryptography.hazmat.primitives import hashes as _hashes
        from cryptography.x509.oid import NameOID
        now = datetime.datetime.now(datetime.timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,
                                             "embedded.example.test")])
        sct_list = sct.encode_sct_list([sct_bytes])
        wrapped = b"\x04" + sct._der_len_enc(len(sct_list)) + sct_list
        b = (x509.CertificateBuilder()
             .subject_name(name).issuer_name(ca.subject)
             .public_key(leaf_key.public_key()).serial_number(SERIAL)
             .not_valid_before(now - datetime.timedelta(days=1))
             .not_valid_after(now + datetime.timedelta(days=365))
             .add_extension(x509.UnrecognizedExtension(
                 x509.ObjectIdentifier(sct.OID_SCT_LIST), wrapped),
                 critical=False))
        cert = b.sign(ca_key, _hashes.SHA256())
        out = d / "final_rebuilt.pem"
        out.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return out

    # --- positive ----------------------------------------------------------

    def test_case0_valid_embedded_sct(self):
        d = self.dir
        status, detail = self._lib_verify_embedded(
            d / "ctlog_pub.pem", self.final_der)
        self.assertEqual(status, sct.STATUS_VALID, detail)
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "final.pem"),
                             "--issuer-cert", str(d / "ca.pem"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # --- negatives ---------------------------------------------------------

    def test_case1_replaced_key_rejected(self):
        d = self.dir
        status, _ = self._lib_verify_embedded(
            d / "ctlog2_pub.pem", self.final_der)
        self.assertEqual(status, sct.STATUS_LOGID_MISMATCH)
        r = self._cli_verify("--log-pub", str(d / "ctlog2_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "final.pem"),
                             "--issuer-cert", str(d / "ca.pem"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_case2_tampered_signature_rejected(self):
        d = self.dir
        tampered = bytearray(self.sct_bytes)
        tampered[-1] ^= 0xFF  # flip one signature byte; log_id unchanged
        cert = self._final_cert_with_sct(bytes(tampered))
        # library-level (definitive, version-independent)
        der = x509.load_pem_x509_certificate(cert.read_bytes()).public_bytes(
            serialization.Encoding.DER)
        status, _ = self._lib_verify_embedded(d / "ctlog_pub.pem", der)
        self.assertEqual(status, sct.STATUS_SIGNATURE_INVALID)
        # CLI-level exit code
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509", "--cert", str(cert),
                             "--issuer-cert", str(d / "ca.pem"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_case3_absence_of_sct_rejected(self):
        d = self.dir
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"))  # no SCT ext
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(sct.STATUS_NO_SCT, r.stdout)
        # library-level on the plain leaf
        leaf_der = x509.load_pem_x509_certificate(
            (d / "leaf.pem").read_bytes()).public_bytes(
                serialization.Encoding.DER)
        status, _ = sct.verify_embedded_sct_list(
            serialization.load_pem_public_key((d / "ctlog_pub.pem").read_bytes()),
            leaf_der, self.ca.public_key())
        self.assertEqual(status, sct.STATUS_NO_SCT)

    def test_case4_unsupported_algorithm_rejected(self):
        # hash-algorithm byte 43 of the embedded SCT -> unsupported (0x05).
        # Library-level: exercised via the verifier's own DER parser, so it is
        # independent of any cryptography native CT decoding.
        d = self.dir
        tampered = bytearray(self.sct_bytes)
        tampered[43] = 0x05
        cert = self._final_cert_with_sct(bytes(tampered))
        der = x509.load_pem_x509_certificate(cert.read_bytes()).public_bytes(
            serialization.Encoding.DER)
        status, _ = self._lib_verify_embedded(d / "ctlog_pub.pem", der)
        self.assertEqual(status, sct.STATUS_UNSUPPORTED)

    # --- structural --------------------------------------------------------

    def test_embedded_sct_is_precert_not_x509_entry(self):
        # The embedded SCT verifies ONLY as a precert entry. Verifying the same
        # SCT bytes as an x509 entry over the whole final cert DER must fail —
        # this is what distinguishes embedded (precert) from a detached x509 SCT.
        d = self.dir
        pub = serialization.load_pem_public_key(
            (d / "ctlog_pub.pem").read_bytes())
        status, _ = sct.verify_sct(pub, self.sct_bytes,
                                   sct.LOG_ENTRY_TYPE_X509, self.final_der)
        self.assertEqual(status, sct.STATUS_SIGNATURE_INVALID)

    def test_reconstruction_strips_sct_list_to_match_precert(self):
        # The embedded verifier reconstructs the precert signed entry by
        # stripping the SCT-list extension from the final cert's TBS; that must
        # equal stripping the poison extension from the matching precert's TBS.
        import datetime
        from cryptography.hazmat.primitives import hashes as _hashes
        from cryptography.hazmat.primitives.asymmetric import ec as _ec
        from cryptography.x509.oid import NameOID
        ca = x509.load_pem_x509_certificate((self.dir / "ca.pem").read_bytes())
        ca_key = serialization.load_pem_private_key(
            (self.dir / "ca_key.pem").read_bytes(), password=None)
        leaf_key = _ec.generate_private_key(_ec.SECP256R1())
        now = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,
                                             "inv.example.test")])
        serial = 777

        def build(special):
            b = (x509.CertificateBuilder()
                 .subject_name(name).issuer_name(ca.subject)
                 .public_key(leaf_key.public_key()).serial_number(serial)
                 .not_valid_before(now - datetime.timedelta(days=1))
                 .not_valid_after(now + datetime.timedelta(days=365)))
            if special is not None:
                oid, value, critical = special
                b = b.add_extension(x509.UnrecognizedExtension(
                    x509.ObjectIdentifier(oid), value), critical=critical)
            return b.sign(ca_key, _hashes.SHA256())

        precert = build((sct.OID_PRECERT_POISON, b"\x05\x00", True))
        filler = sct.serialize_sct(bytes(32), TIMESTAMP, b"", b"\x00" * 70)
        sct_list = sct.encode_sct_list([filler])
        wrapped = b"\x04" + sct._der_len_enc(len(sct_list)) + sct_list
        final = build((sct.OID_SCT_LIST, wrapped, False))

        self.assertEqual(
            sct.strip_sct_list_from_tbs(final.tbs_certificate_bytes),
            sct.strip_poison_from_tbs(precert.tbs_certificate_bytes))


if __name__ == "__main__":
    unittest.main(verbosity=2)
