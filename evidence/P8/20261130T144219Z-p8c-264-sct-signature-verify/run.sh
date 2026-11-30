#!/usr/bin/env bash
# P8C #264/#267/#270 — reproducible offline SCT verification (one-time keys).
#
# RFC 6962 fix (#266/#267): uint24 TLS-vector lengths for the DER payloads,
# poison-free TBSCertificate in the precert signed entry, independent offline
# vectors for both entry types, millisecond timestamps, and hard failure on
# any per-case exit-code deviation.
#
# #270 adds the embedded form: a final certificate carries a
# SignedCertificateTimestampList extension (OID 1.3.6.1.4.1.11129.2.4.2) whose
# SCT is verified as a precert entry (issuer_key_hash + SCT-list-free TBS).
#
# Run from anywhere:  bash run.sh
# Exits NON-ZERO if any per-case exit code deviates from its expected value,
# if the openssl cross-check fails, or if any unittest fails.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$HERE/sct_tool.py"
TS=1732900000   # fixed timestamp for deterministic SCTs
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT

say() { printf '%s\n' "$*"; }

say "=== versions ==="
python3 --version
python3 -c 'import cryptography; print("cryptography", cryptography.__version__)'
openssl version

say ""
say "=== one-time fixtures (workdir $W) ==="
python3 "$TOOL" keygen --priv "$W/ctlog.pem" --pub "$W/ctlog_pub.pem"
python3 "$TOOL" keygen --priv "$W/ctlog2.pem" --pub "$W/ctlog2_pub.pem"
python3 "$TOOL" gen-ca --cert "$W/ca.pem" --key "$W/ca_key.pem"
python3 "$TOOL" gen-leaf --ca "$W/ca.pem" --ca-key "$W/ca_key.pem" \
    --out "$W/leaf.pem" --key "$W/leaf_key.pem"
python3 "$TOOL" gen-precert --ca "$W/ca.pem" --ca-key "$W/ca_key.pem" \
    --out "$W/precert.pem" --key "$W/precert_key.pem"
python3 "$TOOL" sign --log-key "$W/ctlog.pem" --entry-type x509 \
    --cert "$W/leaf.pem" --out "$W/leaf.sct" --timestamp "$TS"
python3 "$TOOL" sign --log-key "$W/ctlog.pem" --entry-type precert \
    --cert "$W/precert.pem" --issuer-cert "$W/ca.pem" \
    --out "$W/precert.sct" --timestamp "$TS"
python3 "$TOOL" gen-embedded --ca "$W/ca.pem" --ca-key "$W/ca_key.pem" \
    --log-key "$W/ctlog.pem" --serial 424242 --timestamp "$TS" \
    --cert "$W/final.pem" --key "$W/leaf_key_embedded.pem" --sct "$W/embedded.sct"

# negative fixtures
PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}" python3 - "$W" "$TS" <<'PY'
import sys, pathlib
w = pathlib.Path(sys.argv[1])
# tampered signature (flip one signature byte; log_id unchanged)
d = bytearray((w/"leaf.sct").read_bytes()); d[-1] ^= 0xFF
(w/"leaf_tampered.sct").write_bytes(bytes(d))
# malformed SCT
(w/"leaf_malformed.sct").write_bytes(b"\x00"*10)
# unsupported hash algorithm (byte 43 = hash algorithm)
d = bytearray((w/"leaf.sct").read_bytes()); d[43] = 0x05
(w/"leaf_unsupported.sct").write_bytes(bytes(d))
# forged: attacker key signs, honest log_id copied
import sct_rfc6962 as sct
from cryptography.hazmat.primitives import serialization
from cryptography import x509
honest = sct.parse_sct((w/"leaf.sct").read_bytes())
att = serialization.load_pem_private_key((w/"ctlog2.pem").read_bytes(), password=None)
leaf_der = x509.load_pem_x509_certificate((w/"leaf.pem").read_bytes()).public_bytes(serialization.Encoding.DER)
(w/"leaf_forged.sct").write_bytes(sct.build_sct(att, honest.log_id, int(sys.argv[2]), sct.LOG_ENTRY_TYPE_X509, leaf_der))

# embedded negatives: rebuild the final cert with a tampered / unsupported SCT
import datetime as _dt
from cryptography.hazmat.primitives import hashes as _h
from cryptography.x509.oid import NameOID
ca = x509.load_pem_x509_certificate((w/"ca.pem").read_bytes())
ca_key = serialization.load_pem_private_key((w/"ca_key.pem").read_bytes(), password=None)
leaf_key = serialization.load_pem_private_key((w/"leaf_key_embedded.pem").read_bytes(), password=None)
def _final_with_sct(raw, out):
    _now = _dt.datetime.now(_dt.timezone.utc)
    _name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "embedded.example.test")])
    _lst = sct.encode_sct_list([raw])
    _wrapped = b"\x04" + sct._der_len_enc(len(_lst)) + _lst
    b = (x509.CertificateBuilder().subject_name(_name).issuer_name(ca.subject)
         .public_key(leaf_key.public_key()).serial_number(424242)
         .not_valid_before(_now - _dt.timedelta(days=1))
         .not_valid_after(_now + _dt.timedelta(days=365))
         .add_extension(x509.UnrecognizedExtension(
             x509.ObjectIdentifier(sct.OID_SCT_LIST), _wrapped), critical=False))
    (w/out).write_bytes(b.sign(ca_key, _h.SHA256()).public_bytes(serialization.Encoding.PEM))
_tam = bytearray((w/"embedded.sct").read_bytes()); _tam[-1] ^= 0xFF
_final_with_sct(bytes(_tam), "final_tampered.pem")
_unsup = bytearray((w/"embedded.sct").read_bytes()); _unsup[43] = 0x05
_final_with_sct(bytes(_unsup), "final_unsupported.pem")
PY

run_case() {  # $1=name ; $2=expected_rc ; rest = verify args
    local name="$1" want="$2"; shift 2
    local out rc
    set +e
    out=$(python3 "$TOOL" verify "$@" 2>&1)
    rc=$?
    set -e
    printf 'CASE %-30s rc=%d  %s\n' "$name" "$rc" "$out"
    if [ "$rc" -ne "$want" ]; then
        printf 'FAIL: %s expected rc=%d got rc=%d\n' "$name" "$want" "$rc" >&2
        return 1
    fi
}

say ""
say "=== per-case exit codes (expected vs actual) ==="
run_case "valid-x509"            0 --log-pub "$W/ctlog_pub.pem" --entry-type x509    --cert "$W/leaf.pem"     --sct "$W/leaf.sct"
run_case "valid-precert"         0 --log-pub "$W/ctlog_pub.pem" --entry-type precert --cert "$W/precert.pem"  --issuer-cert "$W/ca.pem" --sct "$W/precert.sct"
run_case "wrong-key"             2 --log-pub "$W/ctlog2_pub.pem" --entry-type x509   --cert "$W/leaf.pem"     --sct "$W/leaf.sct"
run_case "tampered-signature"    3 --log-pub "$W/ctlog_pub.pem" --entry-type x509    --cert "$W/leaf.pem"     --sct "$W/leaf_tampered.sct"
run_case "forged-logid-wrong-sig" 3 --log-pub "$W/ctlog_pub.pem" --entry-type x509   --cert "$W/leaf.pem"     --sct "$W/leaf_forged.sct"
run_case "no-sct"                1 --log-pub "$W/ctlog_pub.pem" --entry-type x509    --cert "$W/leaf.pem"
run_case "malformed-sct"         4 --log-pub "$W/ctlog_pub.pem" --entry-type x509    --cert "$W/leaf.pem"     --sct "$W/leaf_malformed.sct"
run_case "unsupported-algo"      5 --log-pub "$W/ctlog_pub.pem" --entry-type x509    --cert "$W/leaf.pem"     --sct "$W/leaf_unsupported.sct"
run_case "embedded-valid"        0 --log-pub "$W/ctlog_pub.pem"  --entry-type x509 --cert "$W/final.pem"            --issuer-cert "$W/ca.pem"
run_case "embedded-wrong-key"    2 --log-pub "$W/ctlog2_pub.pem" --entry-type x509 --cert "$W/final.pem"            --issuer-cert "$W/ca.pem"
run_case "embedded-tampered-sig" 3 --log-pub "$W/ctlog_pub.pem"  --entry-type x509 --cert "$W/final_tampered.pem"   --issuer-cert "$W/ca.pem"
run_case "embedded-unsupported"  5 --log-pub "$W/ctlog_pub.pem"  --entry-type x509 --cert "$W/final_unsupported.pem" --issuer-cert "$W/ca.pem"
run_case "embedded-no-sct"       1 --log-pub "$W/ctlog_pub.pem"  --entry-type x509 --cert "$W/leaf.pem"

say ""
say "=== independent openssl cross-check (public key only) ==="
python3 "$HERE/crosscheck_openssl.py" --pub "$W/ctlog_pub.pem" --cert "$W/leaf.pem" \
    --sct "$W/leaf.sct" --timestamp "$TS" --entry-type x509
python3 "$HERE/crosscheck_openssl.py" --pub "$W/ctlog_pub.pem" --cert "$W/precert.pem" \
    --issuer-cert "$W/ca.pem" --sct "$W/precert.sct" --timestamp "$TS" --entry-type precert
python3 "$HERE/crosscheck_openssl.py" --pub "$W/ctlog_pub.pem" --cert "$W/final.pem" \
    --issuer-cert "$W/ca.pem" --sct "$W/embedded.sct" --timestamp "$TS" --entry-type embedded

say ""
say "=== unittest harness (SCT verify + per-case exit codes) ==="
python3 "$HERE/test_sct_verify.py"

say ""
say "=== unittest harness (embedded SCT in final cert) ==="
python3 "$HERE/test_sct_embedded.py"

say ""
say "=== independent RFC 6962 offline vectors (x509 + precert) ==="
python3 "$HERE/test_sct_vectors.py"

say ""
say "=== SHA-256 of committed files ==="
cd "$HERE" || exit 1
sha256sum sct_rfc6962.py sct_tool.py test_sct_verify.py test_sct_embedded.py test_sct_vectors.py crosscheck_openssl.py run.sh
