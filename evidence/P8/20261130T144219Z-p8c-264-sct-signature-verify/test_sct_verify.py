#!/usr/bin/env python3
"""P8C #264 — SCT signature verification: positive + negative harness (offline).

Imports the SINGLE implementation in ``sct_rfc6962.py`` (the same module the CLI
``sct_tool.py`` uses — no parallel copies) and also drives the CLI as
subprocesses to assert the exact per-case exit codes.

Cases (exit code -> meaning):
    case 0  valid x509 SCT            -> 0 VALID
    case 1  valid precert SCT         -> 0 VALID
    case 2  different public key      -> 2 LOGID_MISMATCH
    case 3  tampered signature        -> 3 SIGNATURE_INVALID
    case 4  forged log_id + wrong sig -> 3 SIGNATURE_INVALID  (log-id-only would
                                                                wrongly accept)
    case 5  absence of SCT            -> 1 NO_SCT
    case 6  malformed SCT             -> 4 MALFORMED
    case 7  unsupported algorithm     -> 5 UNSUPPORTED

Every key/cert/SCT is one-time and generated locally; no network, no cluster,
no production trust material. The public key used for verification is a
separate PEM file — verification never sees the private key.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization

import sct_rfc6962 as sct

HERE = Path(__file__).resolve().parent
TOOL = str(HERE / "sct_tool.py")
TIMESTAMP = 1732900000  # fixed for determinism


def run(*argv, check=True):
    return subprocess.run([sys.executable, TOOL, *argv],
                          capture_output=True, text=True, check=check)


def parse_sct_file(path: Path) -> sct.ParsedSCT:
    return sct.parse_sct(path.read_bytes())


class SctVerifyHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = cls.dir = Path(tempfile.mkdtemp(prefix="sct-verify-"))
        # one-time CT log keypairs (log A = honest, log B = attacker/wrong key)
        run("keygen", "--priv", str(d / "ctlog.pem"), "--pub", str(d / "ctlog_pub.pem"))
        run("keygen", "--priv", str(d / "ctlog2.pem"), "--pub", str(d / "ctlog2_pub.pem"))
        # test CA + leaf + precert
        run("gen-ca", "--cert", str(d / "ca.pem"), "--key", str(d / "ca_key.pem"))
        run("gen-leaf", "--ca", str(d / "ca.pem"), "--ca-key", str(d / "ca_key.pem"),
            "--out", str(d / "leaf.pem"), "--key", str(d / "leaf_key.pem"))
        run("gen-precert", "--ca", str(d / "ca.pem"), "--ca-key", str(d / "ca_key.pem"),
            "--out", str(d / "precert.pem"), "--key", str(d / "precert_key.pem"))
        # sign SCTs (x509 + precert)
        run("sign", "--log-key", str(d / "ctlog.pem"), "--entry-type", "x509",
            "--cert", str(d / "leaf.pem"), "--out", str(d / "leaf.sct"),
            "--timestamp", str(TIMESTAMP))
        run("sign", "--log-key", str(d / "ctlog.pem"), "--entry-type", "precert",
            "--cert", str(d / "precert.pem"), "--issuer-cert", str(d / "ca.pem"),
            "--out", str(d / "precert.sct"), "--timestamp", str(TIMESTAMP))

        # shared DER values for library-level checks
        from cryptography import x509
        cls.leaf_der = x509.load_pem_x509_certificate(
            (d / "leaf.pem").read_bytes()).public_bytes(serialization.Encoding.DER)
        cls.precert = x509.load_pem_x509_certificate(
            (d / "precert.pem").read_bytes())
        cls.ca = x509.load_pem_x509_certificate((d / "ca.pem").read_bytes())
        cls.precert_entry = (sct.issuer_key_hash(cls.ca.public_key())
                             + sct.strip_poison_from_tbs(
                                 cls.precert.tbs_certificate_bytes))

    # --- helpers -----------------------------------------------------------

    def _cli_verify(self, *argv):
        return subprocess.run([sys.executable, TOOL, "verify", *argv],
                              capture_output=True, text=True)

    def _lib_verify(self, pub_path, sct_path, entry_type, signed_entry):
        pub = serialization.load_pem_public_key(
            Path(pub_path).read_bytes())
        return sct.verify_sct(pub, Path(sct_path).read_bytes(),
                              entry_type, signed_entry)

    # --- positive cases ----------------------------------------------------

    def test_case0_valid_x509(self):
        d = self.dir
        status, detail = self._lib_verify(
            d / "ctlog_pub.pem", d / "leaf.sct",
            sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        self.assertEqual(status, sct.STATUS_VALID, detail)
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"),
                             "--sct", str(d / "leaf.sct"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_case1_valid_precert(self):
        d = self.dir
        status, detail = self._lib_verify(
            d / "ctlog_pub.pem", d / "precert.sct",
            sct.LOG_ENTRY_TYPE_PRECERT, self.precert_entry)
        self.assertEqual(status, sct.STATUS_VALID, detail)
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "precert",
                             "--cert", str(d / "precert.pem"),
                             "--issuer-cert", str(d / "ca.pem"),
                             "--sct", str(d / "precert.sct"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    # --- negative cases ----------------------------------------------------

    def test_case2_different_key_rejected(self):
        d = self.dir
        status, _ = self._lib_verify(
            d / "ctlog2_pub.pem", d / "leaf.sct",
            sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        self.assertEqual(status, sct.STATUS_LOGID_MISMATCH)
        r = self._cli_verify("--log-pub", str(d / "ctlog2_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"),
                             "--sct", str(d / "leaf.sct"))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_case3_tampered_signature_rejected(self):
        d = self.dir
        tampered = bytearray((d / "leaf.sct").read_bytes())
        tampered[-1] ^= 0xFF  # flip one signature byte; log_id unchanged
        tampered_path = d / "leaf_tampered.sct"
        tampered_path.write_bytes(bytes(tampered))
        status, _ = self._lib_verify(
            d / "ctlog_pub.pem", tampered_path,
            sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        self.assertEqual(status, sct.STATUS_SIGNATURE_INVALID)
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"),
                             "--sct", str(tampered_path))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_case4_forged_logid_wrong_sig_rejected(self):
        # Attacker re-signs the SCT with THEIR key but copies the honest log's
        # log_id. A naive log-id-only check would accept it; full verification
        # must reject it (this is exactly why "one log-id comparison is not
        # enough").
        d = self.dir
        honest_leaf = parse_sct_file(d / "leaf.sct")
        attacker_key = serialization.load_pem_private_key(
            (d / "ctlog2.pem").read_bytes(), password=None)
        forged = sct.build_sct(attacker_key, honest_leaf.log_id, TIMESTAMP,
                               sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        forged_path = d / "leaf_forged.sct"
        forged_path.write_bytes(forged)

        # naive log-id-only check WRONGLY accepts the forgery
        pub = serialization.load_pem_public_key((d / "ctlog_pub.pem").read_bytes())
        naive = sct.parse_sct(forged).log_id == sct.compute_log_id(pub)
        self.assertTrue(naive, "log-id-only check must be fooled by the forgery")

        # full verification rejects it
        status, _ = self._lib_verify(
            d / "ctlog_pub.pem", forged_path,
            sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        self.assertEqual(status, sct.STATUS_SIGNATURE_INVALID)
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"),
                             "--sct", str(forged_path))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)

    def test_case5_absence_of_sct_rejected(self):
        d = self.dir
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"))  # no --sct, no ext
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(sct.STATUS_NO_SCT, r.stdout)
        self.assertIn("absent", r.stdout)

    def test_case6_malformed_sct_rejected(self):
        d = self.dir
        bad = d / "leaf_malformed.sct"
        bad.write_bytes(b"\x00" * 10)  # too short / bad lengths
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"),
                             "--sct", str(bad))
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)

    def test_case7_unsupported_algorithm_rejected(self):
        d = self.dir
        # rewrite the hash-algorithm byte to an unsupported value (position 43:
        # 1 + 32 + 8 + 2 = 43, then hash algo at 43, sig algo at 44)
        raw = bytearray((d / "leaf.sct").read_bytes())
        raw[43] = 0x05  # unsupported hash algorithm
        unsup = d / "leaf_unsupported.sct"
        unsup.write_bytes(bytes(raw))
        status, _ = self._lib_verify(
            d / "ctlog_pub.pem", unsup,
            sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        self.assertEqual(status, sct.STATUS_UNSUPPORTED)
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(d / "leaf.pem"),
                             "--sct", str(unsup))
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)

    # --- embedded SCT-list extension ---------------------------------------

    def _cert_with_embedded_sct(self, sct_bytes: bytes) -> Path:
        # build a leaf cert whose SCT-list extension embeds ``sct_bytes``
        import datetime
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes as _hashes
        from cryptography.hazmat.primitives.asymmetric import ec as _ec
        from cryptography.x509.oid import NameOID
        d = self.dir
        ca = x509.load_pem_x509_certificate((d / "ca.pem").read_bytes())
        ca_key = serialization.load_pem_private_key(
            (d / "ca_key.pem").read_bytes(), password=None)
        leaf_key = _ec.generate_private_key(_ec.SECP256R1())
        now = datetime.datetime.now(datetime.timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,
                                             "embedded.example.test")])
        builder = (x509.CertificateBuilder()
                   .subject_name(name).issuer_name(ca.subject)
                   .public_key(leaf_key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1))
                   .not_valid_after(now + datetime.timedelta(days=30))
                   .add_extension(x509.UnrecognizedExtension(
                       x509.ObjectIdentifier(sct.OID_SCT_LIST),
                       sct.encode_sct_list([sct_bytes])), critical=False))
        cert = builder.sign(ca_key, _hashes.SHA256())
        out = d / "leaf_embedded.pem"
        out.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        return out

    def test_case8_embedded_sct_present_but_unsupported(self):
        # A cert that CARRIES an embedded SCT-list extension whose single SCT
        # uses an unsupported algorithm must be reported UNSUPPORTED (rc 5),
        # never NO_SCT (rc 1): the SCT is present, just not verifiable.
        d = self.dir
        raw = bytearray((d / "leaf.sct").read_bytes())
        raw[43] = 0x05  # unsupported hash algorithm
        embedded = self._cert_with_embedded_sct(bytes(raw))
        r = self._cli_verify("--log-pub", str(d / "ctlog_pub.pem"),
                             "--entry-type", "x509",
                             "--cert", str(embedded))  # no --sct
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn(sct.STATUS_UNSUPPORTED, r.stdout)
        self.assertIn("embedded SCT-list", r.stdout)
        self.assertNotIn("absent", r.stdout)

    # --- structural guarantees ---------------------------------------------

    def test_log_id_is_sha256_of_spki(self):
        d = self.dir
        priv = serialization.load_pem_private_key(
            (d / "ctlog.pem").read_bytes(), password=None)
        parsed = parse_sct_file(d / "leaf.sct")
        self.assertEqual(parsed.log_id, sct.compute_log_id(priv.public_key()))

    def test_verify_reconstructs_signature_input(self):
        # Guard the core invariant: the signature is over the reconstructed
        # digitally-signed struct, not just a log-id comparison. A wrong
        # timestamp in the reconstruction must break verification.
        d = self.dir
        pub = serialization.load_pem_public_key(
            (d / "ctlog_pub.pem").read_bytes())
        sct_bytes = (d / "leaf.sct").read_bytes()
        parsed = sct.parse_sct(sct_bytes)
        # re-serialize with a DIFFERENT timestamp -> signature must fail
        bad = sct.serialize_sct(parsed.log_id, parsed.timestamp + 1,
                                parsed.extensions, parsed.signature)
        status, _ = sct.verify_sct(pub, bad, sct.LOG_ENTRY_TYPE_X509,
                                   self.leaf_der)
        self.assertEqual(status, sct.STATUS_SIGNATURE_INVALID)


if __name__ == "__main__":
    unittest.main(verbosity=2)
