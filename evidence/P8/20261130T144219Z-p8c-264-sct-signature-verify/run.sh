#!/usr/bin/env bash
# P8C #264/#267 — reproducible offline SCT signature verification (one-time keys).
#
# RFC 6962 fix (#266/#267): uint24 TLS-vector lengths for the DER payloads,
# poison-free TBSCertificate in the precert signed entry, independent offline
# vectors for both entry types, millisecond timestamps, and hard failure on
# any per-case exit-code deviation.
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

# negative fixtures
python3 - "$W" "$TS" <<'PY'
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

say ""
say "=== independent openssl cross-check (public key only) ==="
python3 "$HERE/crosscheck_openssl.py" --pub "$W/ctlog_pub.pem" --cert "$W/leaf.pem" \
    --sct "$W/leaf.sct" --timestamp "$TS" --entry-type x509
python3 "$HERE/crosscheck_openssl.py" --pub "$W/ctlog_pub.pem" --cert "$W/precert.pem" \
    --issuer-cert "$W/ca.pem" --sct "$W/precert.sct" --timestamp "$TS" --entry-type precert

say ""
say "=== unittest harness (SCT verify + per-case exit codes) ==="
python3 "$HERE/test_sct_verify.py"

say ""
say "=== independent RFC 6962 offline vectors (x509 + precert) ==="
python3 "$HERE/test_sct_vectors.py"

say ""
say "=== SHA-256 of committed files ==="
cd "$HERE" || exit 1
sha256sum sct_rfc6962.py sct_tool.py test_sct_verify.py test_sct_vectors.py crosscheck_openssl.py run.sh
