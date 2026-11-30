#!/usr/bin/env python3
"""P8C #264 — independent RFC 6962 offline vectors for both entry types.

This is a second, INDEPENDENT oracle for the digitally-signed struct. The
expected bytes below are NOT produced by ``sct_rfc6962.signature_input_*``.
They were derived once, out-of-band, as follows:

  * deterministic P-256 keys (private scalars derived from fixed seeds);
  * fixed certificates (fixed serial numbers and validity windows), so the
    DER below is byte-stable;
  * the digitally-signed struct assembled BY HAND from the RFC 6962 §3.2
    layout (``struct.pack``: version u8, signature_type u8, timestamp u64,
    entry_type u16, then the ASN.1Cert / PreCert TLS vectors with their
    uint24 length prefixes, then the u16 extensions length);
  * the poison-free TBSCertificate taken from a separately built certificate
    that simply never had the poison extension (an independent reference for
    :func:`sct_rfc6962.strip_poison_from_tbs`);
  * the ECDSA-SHA256 signatures computed by the ``openssl dgst -sha256 -sign``
    CLI (not by ``cryptography``'s sign path).

A defect in the serialization/poison-stripping code therefore cannot hide
behind these vectors: the test asserts our functions reproduce the hand-built
bytes, that openssl verifies the signatures over those bytes, and that a
signature over the OLD (pre-fix: no uint24 length, poison present) format is
rejected.

No private keys are embedded here — verification uses the public key only.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

import sct_rfc6962 as sct

# --- fixed vector material (independent derivation, see module docstring) ----

TS = 1732900000

LOG_PUB_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEWhaX+xLhC2qVIIEctA5qviiBXjUi\n"
    "XkfgFKWzqKo87uH9w03mADVEizeiHpGmxq2YP3GZ3KEfAzlNmiLNAS9eqA==\n"
    "-----END PUBLIC KEY-----\n"
)

LOG_ID_HEX = "2558efc7c3f4dc4c5d89ec6388206772a0d09b3722d68e47b38db5ce29405e1e"

ISSUER_KEY_HASH_HEX = ("2a5762841e2a88a3ffdcfdb5e4b00b45"
                       "11a37f6a9ad166df11c6ba2e00aaec0b")

LEAF_DER_HEX = (
    "3082017a30820121a003020102020102300a06082a8648ce3d0403023019311730150603"
    "5504030c0e566563746f722054657374204341301e170d3234303130313030303030305a"
    "170d3333313232393030303030305a301e311c301a06035504030c13766563746f722e65"
    "78616d706c652e746573743059301306072a8648ce3d020106082a8648ce3d0301070342"
    "0004847d05dd1f8461157a054e3f578a38611b0645ac5bde987be7a9430b703fb3719631"
    "b2c6558ba606231332c5e846f081b2aea3c0968164112bf5d41faf33eb31a3553053300c"
    "0603551d130101ff04023000300e0603551d0f0101ff04040302078030130603551d2504"
    "0c300a06082b06010505070301301e0603551d11041730158213766563746f722e657861"
    "6d706c652e74657374300a06082a8648ce3d0403020347003044022066f77799795bc608"
    "9532c15d32747090634fb1afaec90c04d33b4911f89ca0f402204371e98111f6ea5291db"
    "ce64bf5f1e0ea73be673d6de1cbf1bc19b3b7e7a941b"
)

PRECERT_DER_HEX = (
    "3082018f30820136a003020102020103300a06082a8648ce3d0403023019311730150603"
    "5504030c0e566563746f722054657374204341301e170d3234303130313030303030305a"
    "170d3333313232393030303030305a301e311c301a06035504030c13766563746f722e65"
    "78616d706c652e746573743059301306072a8648ce3d020106082a8648ce3d0301070342"
    "00042b1ed3c900426d027d7650d1af3b600f1e9a804b758c5129e2bef4e3abb2a16ecaa3"
    "95ca1b471ed0ae5f0cf1bb766488dc5d703d53717bd76e68fabb778bfbd0a36a3068300c"
    "0603551d130101ff04023000300e0603551d0f0101ff04040302078030130603551d2504"
    "0c300a06082b06010505070301301e0603551d11041730158213766563746f722e657861"
    "6d706c652e746573743013060a2b06010401d6790204030101ff04020500300a06082a86"
    "48ce3d040302034700304402201f65a80adc9c260592b4875b140e9f253117c2f16102f3"
    "10ddd0e1022c8fe35e02203c3156f8c1eab7ca872534a1c2f72890fcbf711d99b30212b2"
    "98bfee84079891"
)

# The poison-free TBSCertificate reference: TBS of the SAME certificate
# (serial 3) built WITHOUT the poison extension.
TBS_NOPOISON_REF_HEX = (
    "30820121a003020102020103300a06082a8648ce3d04030230193117301506035504030c0e"
    "566563746f722054657374204341301e170d3234303130313030303030305a170d333331"
    "3232393030303030305a301e311c301a06035504030c13766563746f722e6578616d706c"
    "652e746573743059301306072a8648ce3d020106082a8648ce3d030107034200042b1ed3"
    "c900426d027d7650d1af3b600f1e9a804b758c5129e2bef4e3abb2a16ecaa395ca1b471e"
    "d0ae5f0cf1bb766488dc5d703d53717bd76e68fabb778bfbd0a3553053300c0603551d13"
    "0101ff04023000300e0603551d0f0101ff04040302078030130603551d25040c300a0608"
    "2b06010505070301301e0603551d11041730158213766563746f722e6578616d706c652e"
    "74657374"
)

X509_SIG_INPUT_HEX = (
    "0000000000006749f4a0000000017e3082017a30820121a003020102020102300a06082a"
    "8648ce3d04030230193117301506035504030c0e566563746f722054657374204341301e"
    "170d3234303130313030303030305a170d3333313232393030303030305a301e311c301a"
    "06035504030c13766563746f722e6578616d706c652e746573743059301306072a8648ce"
    "3d020106082a8648ce3d03010703420004847d05dd1f8461157a054e3f578a38611b0645"
    "ac5bde987be7a9430b703fb3719631b2c6558ba606231332c5e846f081b2aea3c0968164"
    "112bf5d41faf33eb31a3553053300c0603551d130101ff04023000300e0603551d0f0101"
    "ff04040302078030130603551d25040c300a06082b06010505070301301e0603551d1104"
    "1730158213766563746f722e6578616d706c652e74657374300a06082a8648ce3d040302"
    "0347003044022066f77799795bc6089532c15d32747090634fb1afaec90c04d33b4911f89"
    "ca0f402204371e98111f6ea5291dbce64bf5f1e0ea73be673d6de1cbf1bc19b3b7e7a941b"
    "0000"
)

PRECERT_SIG_INPUT_HEX = (
    "0000000000006749f4a000012a5762841e2a88a3ffdcfdb5e4b00b4511a37f6a9ad166df"
    "11c6ba2e00aaec0b00012530820121a003020102020103300a06082a8648ce3d04030230"
    "193117301506035504030c0e566563746f722054657374204341301e170d323430313031"
    "3030303030305a170d3333313232393030303030305a301e311c301a06035504030c1376"
    "6563746f722e6578616d706c652e746573743059301306072a8648ce3d020106082a8648"
    "ce3d030107034200042b1ed3c900426d027d7650d1af3b600f1e9a804b758c5129e2bef4"
    "e3abb2a16ecaa395ca1b471ed0ae5f0cf1bb766488dc5d703d53717bd76e68fabb778bfb"
    "d0a3553053300c0603551d130101ff04023000300e0603551d0f0101ff04040302078030"
    "130603551d25040c300a06082b06010505070301301e0603551d11041730158213766563"
    "746f722e6578616d706c652e746573740000"
)

X509_SIGNATURE_HEX = (
    "3045022100bf2d7d1d0cb12014f9caf046ba866e6c2aca5e26d895e72daecd7755039907"
    "4102205b163429628cb29e167b6f9d23a26c9afa6460ddcd8feeee699e3194bba07b68"
)

PRECERT_SIGNATURE_HEX = (
    "3045022100ede437c45e339ecc5ac61e5db8a856e9100ecde918ae0ea1356f65e6733e1ba"
    "002203ad88cf024c63a9b4347c6b6ad291fc6a711767ab50dc0af3f19f79949b14d00"
)

# Signatures over the OLD (pre-fix) formats: x509 without the uint24 length,
# precert without the uint24 length AND with the poison extension still present.
X509_OLD_SIGNATURE_HEX = (
    "3046022100d8c15d37ad364bce73de4eb479d3bf0b7669b7c8d222f773cb16370e79f434"
    "77022100e0168a4872d25875666075d53c065203ae15e5a62b2d00e38d807a6c36667cfa"
)

PRECERT_OLD_SIGNATURE_HEX = (
    "3046022100c6cf67a5f95f6d019d3a462bd3dd7e424493fcc515c82868b8605bae43baf9"
    "3c022100a89d352716a372f5904a122927f2b41491fff471eca0939f752f96c42f2ded65"
)

X509_SCT_HEX = (
    "002558efc7c3f4dc4c5d89ec6388206772a0d09b3722d68e47b38db5ce29405e1e000000"
    "006749f4a00000040300473045022100bf2d7d1d0cb12014f9caf046ba866e6c2aca5e26"
    "d895e72daecd77550399074102205b163429628cb29e167b6f9d23a26c9afa6460ddcd8f"
    "eeee699e3194bba07b68"
)

PRECERT_SCT_HEX = (
    "002558efc7c3f4dc4c5d89ec6388206772a0d09b3722d68e47b38db5ce29405e1e000000"
    "006749f4a00000040300473045022100ede437c45e339ecc5ac61e5db8a856e9100ecde9"
    "18ae0ea1356f65e6733e1ba002203ad88cf024c63a9b4347c6b6ad291fc6a711767ab50d"
    "c0af3f19f79949b14d00"
)


def _load_pub():
    return serialization.load_pem_public_key(LOG_PUB_PEM.encode())


class SctVectorHarness(unittest.TestCase):
    def setUp(self):
        self.log_id = bytes.fromhex(LOG_ID_HEX)
        self.ikh = bytes.fromhex(ISSUER_KEY_HASH_HEX)
        self.leaf_der = bytes.fromhex(LEAF_DER_HEX)
        self.precert_der = bytes.fromhex(PRECERT_DER_HEX)
        self.tbs_ref = bytes.fromhex(TBS_NOPOISON_REF_HEX)
        self.precert = x509.load_der_x509_certificate(self.precert_der)
        self.tbs_stripped = sct.strip_poison_from_tbs(
            self.precert.tbs_certificate_bytes)
        self.pub = _load_pub()

    # --- byte-level: our serialization == independent vectors --------------

    def test_x509_signature_input_matches_vector(self):
        msg = sct.signature_input_x509(0, TS, self.leaf_der, b"")
        self.assertEqual(msg, bytes.fromhex(X509_SIG_INPUT_HEX))

    def test_precert_signature_input_matches_vector(self):
        msg = sct.signature_input_precert(0, TS, self.ikh, self.tbs_stripped,
                                          b"")
        self.assertEqual(msg, bytes.fromhex(PRECERT_SIG_INPUT_HEX))

    def test_strip_poison_matches_reference(self):
        # the poison-free TBS reference was built WITHOUT poison, independently
        self.assertEqual(self.tbs_stripped, self.tbs_ref)

    def test_serialize_sct_matches_vector_bytes(self):
        self.assertEqual(
            sct.serialize_sct(self.log_id, TS, b"",
                              bytes.fromhex(X509_SIGNATURE_HEX)),
            bytes.fromhex(X509_SCT_HEX))
        self.assertEqual(
            sct.serialize_sct(self.log_id, TS, b"",
                              bytes.fromhex(PRECERT_SIGNATURE_HEX)),
            bytes.fromhex(PRECERT_SCT_HEX))

    # --- signature-level: openssl verifies over the independent bytes ------

    def _openssl_verify(self, msg_hex: str, sig_hex: str) -> bool:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "pub.pem").write_bytes(LOG_PUB_PEM.encode())
            (td / "m.bin").write_bytes(bytes.fromhex(msg_hex))
            (td / "s.der").write_bytes(bytes.fromhex(sig_hex))
            r = subprocess.run(
                ["openssl", "dgst", "-sha256", "-verify", str(td / "pub.pem"),
                 "-signature", str(td / "s.der"), str(td / "m.bin")],
                capture_output=True, text=True)
        return "Verified OK" in (r.stdout + r.stderr)

    def test_x509_signature_verifies_via_openssl(self):
        self.assertTrue(
            self._openssl_verify(X509_SIG_INPUT_HEX, X509_SIGNATURE_HEX))

    def test_precert_signature_verifies_via_openssl(self):
        self.assertTrue(
            self._openssl_verify(PRECERT_SIG_INPUT_HEX, PRECERT_SIGNATURE_HEX))

    # --- end-to-end: our verifier accepts the vectors ----------------------

    def test_verify_sct_accepts_x509_vector(self):
        status, detail = sct.verify_sct(self.pub, bytes.fromhex(X509_SCT_HEX),
                                        sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        self.assertEqual(status, sct.STATUS_VALID, detail)

    def test_verify_sct_accepts_precert_vector(self):
        status, detail = sct.verify_sct(self.pub, bytes.fromhex(PRECERT_SCT_HEX),
                                        sct.LOG_ENTRY_TYPE_PRECERT,
                                        self.ikh + self.tbs_stripped)
        self.assertEqual(status, sct.STATUS_VALID, detail)

    # --- negative: the OLD format must be rejected -------------------------

    def test_old_x509_format_rejected(self):
        sct_bytes = sct.serialize_sct(self.log_id, TS, b"",
                                      bytes.fromhex(X509_OLD_SIGNATURE_HEX))
        status, detail = sct.verify_sct(self.pub, sct_bytes,
                                        sct.LOG_ENTRY_TYPE_X509, self.leaf_der)
        self.assertEqual(status, sct.STATUS_SIGNATURE_INVALID, detail)

    def test_old_precert_format_rejected(self):
        sct_bytes = sct.serialize_sct(self.log_id, TS, b"",
                                      bytes.fromhex(PRECERT_OLD_SIGNATURE_HEX))
        status, detail = sct.verify_sct(self.pub, sct_bytes,
                                        sct.LOG_ENTRY_TYPE_PRECERT,
                                        self.ikh + self.tbs_stripped)
        self.assertEqual(status, sct.STATUS_SIGNATURE_INVALID, detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
