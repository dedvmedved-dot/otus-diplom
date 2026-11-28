#!/usr/bin/env python3
"""Shared OFFLINE fixtures for the private Sigstore keyless trust chain.

These fixtures are used by the gate's ``verify_keyless_trust_config`` (via
``test_owner_gate_barrier.py``) and by the offline loader-acceptance test
(``test_cosign_cli_flags.py``) that drives the REAL cosign v3.1.3 binary with
actual parameters (not ``--help``).

The trusted root and signing config are structurally valid Sigstore artifacts
(the exact protobuf-JSON shapes ``root.NewTrustedRootFromPath`` /
``root.NewSigningConfigFromPath`` accept) bound to the PRIVATE approved origins.
The crypto material (tlog public key + CA certificate) is a locally-generated
EC P-256 key and self-signed certificate — real DER bytes, because cosign
v3.1.3's trusted-root loader actually parses the tlog public key (a fake byte
string is rejected with ``failed to parse public key for tlog``).

No network access; everything is generated locally and embedded.
"""
from __future__ import annotations

import base64

# Approved PRIVATE origins. These are Owner-supplied P0 values; the OIDC issuer
# is the source-confirmed Forgejo Actions issuer (never guessed). The gate
# requires the signed config/root to point at EXACTLY these, so a foreign HTTPS
# origin is refused even when the material digest matches the pin.
APPROVED_FULCIO_URL = "https://fulcio.private.example"
APPROVED_REKOR_URL = "https://rekor.private.example"
APPROVED_OIDC_ISSUER = "https://git.aiopslab.online/api/actions"

SIGNING_CONFIG_MEDIA_TYPE = "application/vnd.dev.sigstore.signingconfig.v0.2+json"
TRUSTED_ROOT_MEDIA_TYPE = "application/vnd.dev.sigstore.trustedroot+json;version=0.1"

# Locally-generated EC P-256 material (offline). The tlog public key is a PKIX
# SubjectPublicKeyInfo DER; the CA certificate is a self-signed X.509 DER.
_TLOG_PUBKEY_B64 = (
    "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEm6yftyAJfkUAsFWD2LlehnVL8ndo"
    "Iv62Zke2jsR9aTX5X/t/PxYi7+tMgpOpM1Ag0qigCX6gzqUQ5Han7Ie2zA=="
)
_CA_CERT_B64 = (
    "MIIBvTCCAWOgAwIBAgIUA4mu9P0Dyf9AyFiEgrAvmTe889kwCgYIKoZIzj0EAwIw"
    "NDEYMBYGA1UEAwwPcHJpdmF0ZS5leGFtcGxlMRgwFgYDVQQKDA9wcml2YXRlLmV4"
    "YW1wbGUwHhcNMjYxMTI4MTUyMDUxWhcNMzYxMTI1MTUyMDUxWjA0MRgwFgYDVQQD"
    "DA9wcml2YXRlLmV4YW1wbGUxGDAWBgNVBAoMD3ByaXZhdGUuZXhhbXBsZTBZMBMG"
    "ByqGSM49AgEGCCqGSM49AwEHA0IABJusn7cgCX5FALBVg9i5XoZ1S/J3aCL+tmZH"
    "to7EfWk1+V/7fz8WIu/rTIKTqTNQINKooAl+oM6lEOR2p+yHtsyjUzBRMB0GA1Ud"
    "DgQWBBTOabdZNUsAJ8O29oW7OnqwYp6o3zAfBgNVHSMEGDAWgBTOabdZNUsAJ8O2"
    "9oW7OnqwYp6o3zAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0gAMEUCIACk"
    "7dJhzJYlDPOy/sItvlhbAsao3cK6suCcbHmjsbpuAiEAzR4hW3N67qSZE4A6p13H"
    "AYOti+DaQQR2/1f/ZJKN3yI="
)
_LOG_ID_B64 = base64.b64encode(b"01234567890123456789012345678901").decode()


def make_signing_config(fulcio_url=APPROVED_FULCIO_URL, rekor_url=APPROVED_REKOR_URL,
                        oidc_issuer=APPROVED_OIDC_ISSUER):
    """A coherent signing_config.v0.2 bound to the given (default: private) origins.

    No ADDITIONAL service (review #172 item 1): ``tsaUrls`` is absent and
    ``tsaConfig`` is the empty selector ``{}`` (the canonical "no TSA" shape),
    because the private chain approves ONLY Fulcio / OIDC / Rekor."""
    return {
        "mediaType": SIGNING_CONFIG_MEDIA_TYPE,
        "caUrls": [{"url": fulcio_url, "majorApiVersion": 1,
                    "validFor": {"start": "2026-01-01T00:00:00.000Z"}}],
        "oidcUrls": [{"url": oidc_issuer, "majorApiVersion": 1,
                      "validFor": {"start": "2026-01-01T00:00:00.000Z"}}],
        "rekorTlogUrls": [{"url": rekor_url, "majorApiVersion": 1,
                           "validFor": {"start": "2026-01-01T00:00:00.000Z"}}],
        "rekorTlogConfig": {"selector": "ANY"},
        "tsaConfig": {},
    }


def make_trusted_root(fulcio_url=APPROVED_FULCIO_URL, rekor_url=APPROVED_REKOR_URL):
    """A structurally-valid, USABLE Sigstore trusted root (one tlog + one CA with
    a real cert chain) bound to the given (default: private) origins."""
    return {
        "mediaType": TRUSTED_ROOT_MEDIA_TYPE,
        "tlogs": [{
            "baseUrl": rekor_url,
            "hashAlgorithm": "SHA2_256",
            "publicKey": {"rawBytes": _TLOG_PUBKEY_B64,
                          "keyDetails": "PKIX_ECDSA_P256_SHA_256",
                          "validFor": {"start": "2026-01-01T00:00:00Z"}},
            "logId": {"keyId": _LOG_ID_B64},
        }],
        "certificateAuthorities": [{
            "subject": {"organization": "private.example", "commonName": "private.example"},
            "uri": fulcio_url,
            "certChain": {"certificates": [{"rawBytes": _CA_CERT_B64}]},
            "validFor": {"start": "2026-01-01T00:00:00Z",
                         "end": "2036-01-01T00:00:00Z"},
        }],
        "ctlogs": [],
        "timestampAuthorities": [],
    }


# ---------------------------------------------------------------------------
# review #174: partially-readable DER negatives (the OLD skeleton/tag-only check
# accepted all three; the FULL parse in forgejo_lock_gate.py must refuse them).
# ---------------------------------------------------------------------------
# 1. A certificate-shaped DER whose outer SEQUENCE wraps ONLY a tbsCertificate
#    skeleton (version + serial + five empty SEQUENCEs) — the outer
#    signatureAlgorithm and signatureValue are MISSING. Go x509 rejects it
#    ("x509: malformed certificate"); the old tag check returned True.
_PARTIAL_CERT_B64 = "MBQwEqADAgECAgEBMAAwADAAMAAwAA=="
# 2. An SPKI whose AlgorithmIdentifier carries the id-ecPublicKey OID but NO
#    named-curve parameters — the algorithm is only half-decoded. Go
#    x509.ParsePKIXPublicKey rejects it; the old tag check returned True.
_PARTIAL_KEY_NO_CURVE_B64 = (
    "ME8wCQYHKoZIzj0CAQNCAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
)
# 3. An SPKI with a full EC P-256 algorithm + curve but an OFF-CURVE point
#    (0x04 + 64 × 0xff) — the key CONTENT does not decode to a valid point.
#    Go elliptic.Unmarshal rejects it ("invalid elliptic curve point"); the old
#    tag check (BIT STRING non-empty) returned True.
_PARTIAL_KEY_OFF_CURVE_B64 = (
    "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE//////////////////////////////////"
    "///////////////////////////////////////////////////w=="
)


# ---------------------------------------------------------------------------
# review #176 blocker 1: the offline decoder must agree with the Go x509 loader
# (cosign root.NewTrustedRootFromPath -> crypto/x509) on REFUSALS. Each fixture
# below is derived from the VALID P-256 material above with exactly ONE
# loader-visible defect, and the REAL cosign v3.1.3 loader rejects each with the
# quoted error (verified with the pinned binary — see test_cosign_cli_flags.py).
# ---------------------------------------------------------------------------
# 1. A cert whose OUTER signatureAlgorithm OID (ecdsa-with-SHA384) differs from
#    the INNER (ecdsa-with-SHA256) — Go requires the two AlgorithmIdentifiers to
#    be byte-identical: "inner and outer signature algorithm identifiers don't
#    match". The OLD parser decoded each separately and never compared them.
_MISMATCH_AI_CERT_B64 = (
    "MIIBvTCCAWOgAwIBAgIUA4mu9P0Dyf9AyFiEgrAvmTe889kwCgYIKoZIzj0EAwIw"
    "NDEYMBYGA1UEAwwPcHJpdmF0ZS5leGFtcGxlMRgwFgYDVQQKDA9wcml2YXRlLmV4"
    "YW1wbGUwHhcNMjYxMTI4MTUyMDUxWhcNMzYxMTI1MTUyMDUxWjA0MRgwFgYDVQQD"
    "DA9wcml2YXRlLmV4YW1wbGUxGDAWBgNVBAoMD3ByaXZhdGUuZXhhbXBsZTBZMBMG"
    "ByqGSM49AgEGCCqGSM49AwEHA0IABJusn7cgCX5FALBVg9i5XoZ1S/J3aCL+tmZH"
    "to7EfWk1+V/7fz8WIu/rTIKTqTNQINKooAl+oM6lEOR2p+yHtsyjUzBRMB0GA1Ud"
    "DgQWBBTOabdZNUsAJ8O29oW7OnqwYp6o3zAfBgNVHSMEGDAWgBTOabdZNUsAJ8O2"
    "9oW7OnqwYp6o3zAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMDA0gAMEUCIACk"
    "7dJhzJYlDPOy/sItvlhbAsao3cK6suCcbHmjsbpuAiEAzR4hW3N67qSZE4A6p13H"
    "AYOti+DaQQR2/1f/ZJKN3yI="
)
# 2. A cert whose notBefore UTCTime is month 13 ("261328152051Z") — an invalid
#    calendar value. The OLD parser only checked the tag + non-emptiness; Go
#    DECODES the time and rejects it: "x509: malformed UTCTime".
_BAD_VALIDITY_CERT_B64 = (
    "MIIBvTCCAWOgAwIBAgIUA4mu9P0Dyf9AyFiEgrAvmTe889kwCgYIKoZIzj0EAwIw"
    "NDEYMBYGA1UEAwwPcHJpdmF0ZS5leGFtcGxlMRgwFgYDVQQKDA9wcml2YXRlLmV4"
    "YW1wbGUwHhcNMjYxMzI4MTUyMDUxWhcNMzYxMTI1MTUyMDUxWjA0MRgwFgYDVQQD"
    "DA9wcml2YXRlLmV4YW1wbGUxGDAWBgNVBAoMD3ByaXZhdGUuZXhhbXBsZTBZMBMG"
    "ByqGSM49AgEGCCqGSM49AwEHA0IABJusn7cgCX5FALBVg9i5XoZ1S/J3aCL+tmZH"
    "to7EfWk1+V/7fz8WIu/rTIKTqTNQINKooAl+oM6lEOR2p+yHtsyjUzBRMB0GA1Ud"
    "DgQWBBTOabdZNUsAJ8O29oW7OnqwYp6o3zAfBgNVHSMEGDAWgBTOabdZNUsAJ8O2"
    "9oW7OnqwYp6o3zAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0gAMEUCIACk"
    "7dJhzJYlDPOy/sItvlhbAsao3cK6suCcbHmjsbpuAiEAzR4hW3N67qSZE4A6p13H"
    "AYOti+DaQQR2/1f/ZJKN3yI="
)
# 3. RSA SPKI whose rsaEncryption AlgorithmIdentifier carries NO parameters
#    (the NULL is absent). RFC 3279 §2.3.1 requires the NULL; Go rejects it:
#    "x509: RSA key missing NULL parameters".
_RSA_NO_NULL_B64 = "MB4wCwYJKoZIhvcNAQEBAw8AMAwCBQEjRWeJAgMBAAE="
# 4. RSA SPKI with a valid NULL but a ZERO modulus — Go rejects the modulus as
#    not strictly positive: "x509: RSA modulus is not a positive number".
_RSA_ZERO_MOD_B64 = "MBwwDQYJKoZIhvcNAQEBBQADCwAwCAIBAAIDAQAB"
# 5. RSA SPKI with a valid NULL but a ZERO public exponent — Go rejects the
#    exponent as not strictly positive: "x509: RSA public exponent is not a
#    positive number".
_RSA_ZERO_EXP_B64 = "MB4wDQYJKoZIhvcNAQEBBQADDQAwCgIFASNFZ4kCAQA="
# 6. A VALID RSA SPKI (NULL present, strictly-positive modulus + exponent) — the
#    decoder must ACCEPT it (the loader accepts it too). Proves the RSA
#    strictness is a real parse, not a blanket RSA refusal.
_RSA_VALID_B64 = "MCMwDQYJKoZIhvcNAQEBBQADEgAwDwIIEjRWeJq83vACAwEAAQ=="


# ---------------------------------------------------------------------------
# review #178: the RSA publicExponent is decoded by the Go loader into a Go
# ``int`` (int64 on linux/amd64), NOT a ``big.Int``; a value outside the
# positive Go int range (>= 2^63) is unreadable. The modulus, by contrast, is a
# ``big.Int`` with NO such bound. Both fixtures keep the same NULL-bearing
# rsaEncryption AlgorithmIdentifier and only change the subjectPublicKey.
# ---------------------------------------------------------------------------
# 7. RSA SPKI with a positive modulus but a publicExponent of 2^63 — its minimal
#    DER encoding is 9 octets (00 80 00 … 00), which Go's cryptobyte.asn1Signed
#    refuses (len > 8) when reading into an int: "x509: invalid RSA public
#    exponent". The gate's decoder must refuse it the same way.
_RSA_LARGE_EXP_B64 = "MCkwDQYJKoZIhvcNAQEBBQADGAAwFQIIEjRWeJq83vACCQCAAAAAAAAAAA=="
# 8. A REAL 2048-bit RSA public key (257-octet modulus — far beyond the Go int
#    range — plus publicExponent 65537). The decoder must ACCEPT it, proving the
#    int-range bound applies to the EXPONENT only and never to the modulus
#    (review #178: "не накладывать этот предел на модуль").
_RSA_LARGE_MOD_VALID_B64 = (
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA2+AjWsZpWleOoU0KDOHI"
    "aydzynkz8V1mHs7kxYzh4BmA8MU4Bb8fgXyzadtxEHyHJgm13OT3QDQs3teflZsC"
    "PYKNcWxGzpjaIFsbFpt2AZZ4oPU532LwpFlaWct9Sf6bvWBxtlgm6p6FskC0Vkyb"
    "l5F7MY+38VmvgYMdc7f8eYLd1e46lGtMUcyHPCvdz0TmNd5v59aYXvHtr/i9Hr32"
    "OYvOHo47Sag/G907OLj4csOz0K+KXRmZnwClG/93mE75l6jdw5fGp6cBx5J9JQxo"
    "fOc5u+xIX7uZOTEc0zNvGUaVY+8gpEmFvgWO84J9feqYRaPg2lTmC30JnwqRWuSs"
    "owIDAQAB"
)
