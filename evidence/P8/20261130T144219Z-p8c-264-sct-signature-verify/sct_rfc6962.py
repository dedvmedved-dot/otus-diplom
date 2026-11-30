#!/usr/bin/env python3
"""RFC 6962 Certificate Transparency SCT — pure construction/parsing/verification.

P8C #264 — verify the SCT (Signed Certificate Timestamp) signature against an
independently supplied public key of a test CT log, fully offline, on one-time
keys. This module is the SINGLE implementation shared by the CLI (``sct_tool.py``)
and the test harness (``test_sct_verify.py``): no parallel copies.

Byte layouts follow RFC 6962 (June 2013), section 3.2 (SCT + DigitallySigned) and
section 3.3 (TLS / X.509 ``SignedCertificateTimestampList``). Constants are the
RFC 5246 / RFC 6962 registry values.

    SCT (serialized, what is stored / embedded):
        u8    version                       = 0 (v1)
        u8[32] log_id                      = SHA-256(DER SubjectPublicKeyInfo)
        u64   timestamp                    (network byte order)
        u16   extensions_len ; u8[extensions_len] extensions
        u8    hash_algorithm               = 4 (sha256)
        u8    signature_algorithm          = 3 (ecdsa)
        u16   signature_len  ; u8[signature_len] signature   (DER ECDSA-Sig-Value)

    Digitally-signed struct (the exact bytes that are ECDSA-SHA256 signed):
        u8    version                       = 0
        u8    signature_type                = 0 (certificate_timestamp)
        u64   timestamp
        u16   entry_type                    = 0 (x509_entry) | 1 (precert_entry)
        select(entry_type):
            x509_entry  : u24 len + cert_der                 (the whole cert)
            precert_entry: u8[32] issuer_key_hash + u24 len + tbs_der
                           issuer_key_hash = SHA-256(issuer SPKI DER)
                           tbs_der = DER TBSCertificate WITHOUT the poison ext
        u16   extensions_len ; u8[extensions_len] extensions

    Both the ASN.1Cert and the TBSCertificate are TLS vectors
    (``opaque ...<1..2^24-1>``) and therefore carry a 3-byte (uint24) length
    prefix before their bytes; the ASN.1 DER length fields inside the cert do
    NOT replace that prefix. The precert's tbs_der is poison-free (RFC 6962
    §3.2).

The verifier therefore does BOTH (a) log_id == SHA-256(supplied SPKI) and (b) a
real ECDSA-SHA256 signature check over the reconstructed digitally-signed
struct. A log-id-only comparison is NOT sufficient and is explicitly exercised
as a negative case by the test harness.
"""

from __future__ import annotations

import struct

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

# --- RFC 6962 / RFC 5246 registry constants ---------------------------------

SCT_VERSION_V1 = 0

SIGNATURE_TYPE_CERTIFICATE_TIMESTAMP = 0
SIGNATURE_TYPE_TREE_HASH = 1

LOG_ENTRY_TYPE_X509 = 0
LOG_ENTRY_TYPE_PRECERT = 1

HASH_ALGO_SHA256 = 4

SIG_ALGO_ECDSA = 3
SIG_ALGO_RSA = 1
SIG_ALGO_ED25519 = 8

# X.509 extension OIDs (RFC 6962 section 3.3).
OID_SCT_LIST = "1.3.6.1.4.1.11129.2.4.2"      # SCT list embedded in a cert
OID_PRECERT_POISON = "1.3.6.1.4.1.11129.2.4.3"  # poison extension in a precert

# Verification status vocabulary (CLI maps these to exit codes).
STATUS_VALID = "VALID"
STATUS_NO_SCT = "NO_SCT"
STATUS_LOGID_MISMATCH = "LOGID_MISMATCH"
STATUS_SIGNATURE_INVALID = "SIGNATURE_INVALID"
STATUS_UNSUPPORTED = "UNSUPPORTED"
STATUS_MALFORMED = "MALFORMED"


def sha256(data: bytes) -> bytes:
    digest = hashes.Hash(hashes.SHA256())
    digest.update(data)
    return digest.finalize()


def spki_der(public_key) -> bytes:
    """DER SubjectPublicKeyInfo of a public key (the canonical CT key encoding)."""
    return public_key.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def compute_log_id(public_key) -> bytes:
    """SHA-256 of the DER SubjectPublicKeyInfo — the CT ``LogID``."""
    return sha256(spki_der(public_key))


# --- digitally-signed struct (signature input) -------------------------------

def _u24(n: int) -> bytes:
    """Encode ``n`` as a 3-byte (uint24) TLS vector length, big-endian.

    RFC 6962 declares the signed-entry payloads as ``opaque ...<1..2^24-1>``
    vectors (ASN.1Cert / TBSCertificate). A TLS vector carries its own
    3-byte length prefix; ASN.1's internal DER length fields do NOT replace it.
    """
    if not (0 <= n <= 0xFFFFFF):
        raise ValueError("value %d out of uint24 range" % n)
    return n.to_bytes(3, "big")


def signature_input_x509(version: int, timestamp: int, cert_der: bytes,
                         extensions: bytes = b"") -> bytes:
    """Reconstruct the RFC 6962 digitally-signed struct for an x509 entry.

    ``cert_der`` is wrapped in the TLS ``ASN.1Cert<1..2^24-1>`` vector, i.e.
    prefixed with its uint24 length (RFC 6962 §3.2 + RFC 5246 vector encoding).
    """
    cert_len = len(cert_der)
    if not (1 <= cert_len <= 0xFFFFFF):
        raise ValueError("cert_der length %d out of ASN.1Cert<1..2^24-1> "
                         "range" % cert_len)
    return (
        struct.pack(">B", version)
        + struct.pack(">B", SIGNATURE_TYPE_CERTIFICATE_TIMESTAMP)
        + struct.pack(">Q", timestamp)
        + struct.pack(">H", LOG_ENTRY_TYPE_X509)
        + _u24(cert_len)
        + cert_der
        + struct.pack(">H", len(extensions))
        + extensions
    )


def signature_input_precert(version: int, timestamp: int, issuer_key_hash: bytes,
                            tbs_der: bytes, extensions: bytes = b"") -> bytes:
    """Reconstruct the RFC 6962 digitally-signed struct for a precert entry.

    ``tbs_der`` is the poison-free DER TBSCertificate and is wrapped in the
    TLS ``TBSCertificate<1..2^24-1>`` vector (uint24 length prefix). The
    caller MUST strip the poison extension from ``tbs_der`` beforehand
    (see :func:`strip_poison_from_tbs`).
    """
    if len(issuer_key_hash) != 32:
        raise ValueError("issuer_key_hash must be 32 bytes")
    tbs_len = len(tbs_der)
    if not (1 <= tbs_len <= 0xFFFFFF):
        raise ValueError("tbs_der length %d out of TBSCertificate<1..2^24-1> "
                         "range" % tbs_len)
    return (
        struct.pack(">B", version)
        + struct.pack(">B", SIGNATURE_TYPE_CERTIFICATE_TIMESTAMP)
        + struct.pack(">Q", timestamp)
        + struct.pack(">H", LOG_ENTRY_TYPE_PRECERT)
        + issuer_key_hash
        + _u24(tbs_len)
        + tbs_der
        + struct.pack(">H", len(extensions))
        + extensions
    )


# --- SCT serialization -------------------------------------------------------

def serialize_sct(log_id: bytes, timestamp: int, extensions: bytes,
                  signature_der: bytes) -> bytes:
    """Serialize a v1 SCT with SHA-256 + ECDSA signature (RFC 6962 3.2)."""
    if len(log_id) != 32:
        raise ValueError("log_id must be 32 bytes")
    if timestamp < 0 or timestamp >= 2 ** 64:
        raise ValueError("timestamp out of uint64 range")
    return (
        struct.pack(">B", SCT_VERSION_V1)
        + log_id
        + struct.pack(">Q", timestamp)
        + struct.pack(">H", len(extensions))
        + extensions
        + struct.pack(">B", HASH_ALGO_SHA256)
        + struct.pack(">B", SIG_ALGO_ECDSA)
        + struct.pack(">H", len(signature_der))
        + signature_der
    )


class ParsedSCT:
    def __init__(self, version: int, log_id: bytes, timestamp: int,
                 extensions: bytes, hash_algo: int, sig_algo: int,
                 signature: bytes):
        self.version = version
        self.log_id = log_id
        self.timestamp = timestamp
        self.extensions = extensions
        self.hash_algo = hash_algo
        self.sig_algo = sig_algo
        self.signature = signature


def parse_sct(data: bytes) -> ParsedSCT:
    """Parse a serialized SCT. Raises ValueError on malformed input."""
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("SCT must be bytes")
    data = bytes(data)
    if len(data) < 1 + 32 + 8 + 2 + 1 + 1 + 2:
        raise ValueError("SCT too short (%d bytes)" % len(data))
    off = 0
    version = data[off]; off += 1
    if version != SCT_VERSION_V1:
        raise ValueError("unsupported SCT version %d" % version)
    log_id = data[off:off + 32]; off += 32
    (timestamp,) = struct.unpack_from(">Q", data, off); off += 8
    (ext_len,) = struct.unpack_from(">H", data, off); off += 2
    if off + ext_len + 1 + 1 + 2 > len(data):
        raise ValueError("extensions length overruns SCT")
    extensions = data[off:off + ext_len]; off += ext_len
    hash_algo = data[off]; off += 1
    sig_algo = data[off]; off += 1
    (sig_len,) = struct.unpack_from(">H", data, off); off += 2
    if off + sig_len != len(data):
        raise ValueError("signature length does not match SCT length")
    signature = data[off:off + sig_len]
    return ParsedSCT(version, log_id, timestamp, extensions, hash_algo,
                     sig_algo, signature)


# --- signing / verification --------------------------------------------------

def sign_ecdsa_sha256(private_key, data: bytes) -> bytes:
    return private_key.sign(data, ec.ECDSA(hashes.SHA256()))


def build_sct(private_key, log_id: bytes, timestamp: int, entry_type: int,
              signed_entry: bytes, extensions: bytes = b"") -> bytes:
    """Build + sign a v1 SCT. ``signed_entry`` is the cert DER (x509) or the
    concatenation issuer_key_hash(32) + tbs_der (precert)."""
    if entry_type == LOG_ENTRY_TYPE_X509:
        msg = signature_input_x509(SCT_VERSION_V1, timestamp, signed_entry,
                                   extensions)
    elif entry_type == LOG_ENTRY_TYPE_PRECERT:
        if len(signed_entry) < 33:
            raise ValueError("precert signed_entry must be issuer_key_hash+tbs")
        msg = signature_input_precert(SCT_VERSION_V1, timestamp,
                                      signed_entry[:32], signed_entry[32:],
                                      extensions)
    else:
        raise ValueError("unsupported entry_type %d" % entry_type)
    sig = sign_ecdsa_sha256(private_key, msg)
    return serialize_sct(log_id, timestamp, extensions, sig)


def verify_sct(public_key, sct_bytes: bytes, entry_type: int,
               signed_entry: bytes) -> tuple[str, str]:
    """Verify an SCT against a public key + the signed entry.

    Returns ``(status, detail)``. ``signed_entry`` is the cert DER (x509) or
    issuer_key_hash(32)+tbs_der (precert). Performs BOTH the log-id check and a
    real ECDSA-SHA256 signature verification over the reconstructed
    digitally-signed struct.
    """
    try:
        sct = parse_sct(sct_bytes)
    except ValueError as exc:
        return STATUS_MALFORMED, str(exc)

    if sct.hash_algo != HASH_ALGO_SHA256 or sct.sig_algo != SIG_ALGO_ECDSA:
        return STATUS_UNSUPPORTED, (
            "unsupported hash/sig algorithm (%d/%d)" % (sct.hash_algo,
                                                        sct.sig_algo))

    expected_log_id = compute_log_id(public_key)
    if sct.log_id != expected_log_id:
        return STATUS_LOGID_MISMATCH, (
            "SCT log_id %s != SHA256(supplied SPKI) %s" % (
                sct.log_id.hex(), expected_log_id.hex()))

    # Reconstruct the exact digitally-signed struct.
    if entry_type == LOG_ENTRY_TYPE_X509:
        msg = signature_input_x509(sct.version, sct.timestamp, signed_entry,
                                   sct.extensions)
    elif entry_type == LOG_ENTRY_TYPE_PRECERT:
        if len(signed_entry) < 33:
            return STATUS_MALFORMED, "precert signed_entry too short"
        msg = signature_input_precert(sct.version, sct.timestamp,
                                      signed_entry[:32], signed_entry[32:],
                                      sct.extensions)
    else:
        return STATUS_UNSUPPORTED, "unsupported entry_type %d" % entry_type

    try:
        public_key.verify(sct.signature, msg, ec.ECDSA(hashes.SHA256()))
    except Exception as exc:  # InvalidSignature and friends
        return STATUS_SIGNATURE_INVALID, (
            "ECDSA-SHA256 verification failed: %s" % type(exc).__name__)

    return STATUS_VALID, (
        "log_id matches and ECDSA-SHA256 signature verified "
        "(ts=%d)" % sct.timestamp)


# --- SCT list extension (RFC 6962 3.3) --------------------------------------

def encode_sct_list(scts: list[bytes]) -> bytes:
    """Encode a SignedCertificateTimestampList (u16 total + per-SCT u16 len)."""
    body = b"".join(struct.pack(">H", len(s)) + s for s in scts)
    return struct.pack(">H", len(body)) + body


def decode_sct_list(raw: bytes) -> list[bytes]:
    """Decode a SignedCertificateTimestampList into a list of SCT byte strings."""
    if len(raw) < 2:
        raise ValueError("SCT list too short")
    (total,) = struct.unpack_from(">H", raw, 0)
    if total != len(raw) - 2:
        raise ValueError("SCT list length mismatch")
    scts = []
    off = 2
    while off < len(raw):
        if off + 2 > len(raw):
            raise ValueError("truncated SCT length")
        (n,) = struct.unpack_from(">H", raw, off); off += 2
        if off + n > len(raw):
            raise ValueError("truncated SCT body")
        scts.append(raw[off:off + n]); off += n
    if off != len(raw):
        raise ValueError("trailing bytes in SCT list")
    return scts


def issuer_key_hash(issuer_public_key) -> bytes:
    """SHA-256 of the issuer's DER SubjectPublicKeyInfo (precert signed-entry)."""
    return sha256(spki_der(issuer_public_key))


# --- minimal DER reader for the embedded SCT-list extension (RFC 5280) ------

def encode_oid_der_content(oid_str: str) -> bytes:
    """DER content bytes (no tag/length) of a dotted OID string."""
    parts = [int(x) for x in oid_str.split(".")]
    if parts[0] > 2 or parts[1] > 39:
        raise ValueError("invalid first OID arc")
    out = bytearray()

    def _emit(n: int) -> None:
        stack = [n & 0x7F]
        n >>= 7
        while n:
            stack.append(n & 0x7F)
            n >>= 7
        # stack[0] = least-significant 7-bit group, stack[-1] = most-significant.
        # Emit most-significant first; all but the last group carry the
        # continuation bit (0x80).
        for b in reversed(stack[1:]):
            out.append(b | 0x80)
        out.append(stack[0])

    _emit(parts[0] * 40 + parts[1])
    for p in parts[2:]:
        _emit(p)
    return bytes(out)


def _der_tlv(data: bytes, off: int) -> tuple[int, bytes, int]:
    """Read one DER TLV at ``off`` -> (tag, value_bytes, next_offset)."""
    if off >= len(data):
        raise ValueError("DER: EOF at tag")
    tag = data[off]
    off += 1
    if off >= len(data):
        raise ValueError("DER: EOF at length")
    length = data[off]
    off += 1
    if length & 0x80:
        n = length & 0x7F
        if n == 0:
            raise ValueError("DER: indefinite length unsupported")
        if off + n > len(data):
            raise ValueError("DER: length overrun")
        length = int.from_bytes(data[off:off + n], "big")
        off += n
    if off + length > len(data):
        raise ValueError("DER: value overrun")
    return tag, data[off:off + length], off + length


def _der_len_enc(n: int) -> bytes:
    """DER definite-length encoding of ``n`` (short or long form)."""
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _der_seq(children: bytes) -> bytes:
    """Wrap ``children`` in a DER SEQUENCE (tag 0x30)."""
    return b"\x30" + _der_len_enc(len(children)) + children


def strip_poison_from_tbs(tbs_der: bytes) -> bytes:
    """Return the DER TBSCertificate with the RFC 6962 poison extension removed.

    RFC 6962 §3.2: the precert signed entry carries the TBSCertificate of the
    Precertificate *without* the signature and *without* the poison extension.
    ``cryptography``'s ``tbs_certificate_bytes`` still contains the poison
    extension, so the caller must pass it through this helper before feeding
    it to :func:`signature_input_precert`.

    If no poison extension is present, ``tbs_der`` is returned unchanged.
    """
    poison_oid = encode_oid_der_content(OID_PRECERT_POISON)
    tag, tbs_val, _ = _der_tlv(tbs_der, 0)
    if tag != 0x30:
        raise ValueError("TBS is not a DER SEQUENCE")

    # split the TBS value into its top-level TLV fields (keep raw bytes)
    fields: list[bytes] = []
    off = 0
    while off < len(tbs_val):
        _, _, nxt = _der_tlv(tbs_val, off)
        fields.append(tbs_val[off:nxt])
        off = nxt

    # locate the extensions [3] EXPLICIT field (tag 0xA3)
    ext_index = next((i for i, f in enumerate(fields) if f[0] == 0xA3), None)
    if ext_index is None:
        return tbs_der  # no extensions field -> nothing to strip

    # the [3] field's value is the DER of the Extensions SEQUENCE
    _, ext_value, _ = _der_tlv(fields[ext_index], 0)
    etag, ext_children, _ = _der_tlv(ext_value, 0)
    if etag != 0x30:
        raise ValueError("extensions [3] value is not a SEQUENCE")

    # split into individual Extension elements and drop the poison one
    kept: list[bytes] = []
    eo = 0
    while eo < len(ext_children):
        _, _, nxt = _der_tlv(ext_children, eo)
        ext = ext_children[eo:nxt]
        eo = nxt
        _, ext_inner, _ = _der_tlv(ext, 0)
        io = 0
        otag, oid_val, io = _der_tlv(ext_inner, io)
        if otag == 0x06 and oid_val == poison_oid:
            continue  # drop the poison extension
        kept.append(ext)

    if not kept:
        # extensions became empty -> drop the whole [3] field
        fields.pop(ext_index)
    else:
        new_ext_seq = _der_seq(b"".join(kept))
        fields[ext_index] = b"\xa3" + _der_len_enc(len(new_ext_seq)) + new_ext_seq

    return _der_seq(b"".join(fields))


def extract_sct_list_from_cert_der(cert_der: bytes) -> list[bytes]:
    """Return the list of raw SCT bytes embedded in a cert (RFC 6962 3.3), or
    an empty list when the cert carries no SCT-list extension.

    Walks Certificate -> tbsCertificate -> extensions [3] -> Extension(s) and
    matches the SCT-list OID, without relying on cryptography's native CT
    decoder (which rejects hand-encoded SCT-list extensions).
    """
    sct_oid = encode_oid_der_content(OID_SCT_LIST)
    # Certificate ::= SEQUENCE { tbsCertificate, signatureAlgorithm, signatureValue }
    tag, cert_val, _ = _der_tlv(cert_der, 0)
    if tag != 0x30:
        raise ValueError("not a DER certificate SEQUENCE")
    tag, tbs_val, _ = _der_tlv(cert_val, 0)
    if tag != 0x30:
        raise ValueError("bad tbsCertificate")
    off = 0
    while off < len(tbs_val):
        tag, val, off = _der_tlv(tbs_val, off)
        if tag != 0xA3:  # extensions [3] EXPLICIT
            continue
        # val is the DER of the Extensions SEQUENCE
        etag, ext_val, _ = _der_tlv(val, 0)
        if etag != 0x30:
            return []
        scts: list[bytes] = []
        o = 0
        while o < len(ext_val):
            _, e_val, o = _der_tlv(ext_val, o)  # Extension ::= SEQUENCE
            eo = 0
            otag, oid_val, eo = _der_tlv(e_val, eo)
            if otag != 0x06:
                continue
            if eo < len(e_val) and e_val[eo] == 0x01:  # optional critical BOOLEAN
                _, _, eo = _der_tlv(e_val, eo)
            vtag, vval, eo = _der_tlv(e_val, eo)  # extnValue OCTET STRING
            if oid_val == sct_oid and vtag == 0x04:
                scts.extend(decode_sct_list(vval))
        return scts
    return []
