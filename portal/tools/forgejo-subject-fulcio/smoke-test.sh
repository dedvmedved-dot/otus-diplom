#!/usr/bin/env bash
# smoke-test.sh — smoke-test the fulcio-server binary EXTRACTED FROM the OCI
# candidate image against the forgejo-subject config with one-time keys.
#
# This drives the REAL Fulcio issuance path using hack/forgejo-stand (the
# isolated local stand): positive issuance, 9 negative refusals, and the
# "request body must not override claims" case. It performs no dispatch, no
# deploy/apply, no push, and touches no production keys/issuers.
#
# Usage:
#   ./smoke-test.sh <oci-tar> <fulcio-src> [out-dir]
#     oci-tar    : the `buildctl build --output type=oci,dest=...` tarball
#     fulcio-src : the patched Fulcio source tree (e742ea2c + accepted patch)
#     out-dir    : where to drop the evidence (default ./smoke-evidence)
#
# Example:
#   ./smoke-test.sh /tmp/fulcio-candidate-oci.tar /root/fulcio-v1.10.2 ./evidence
set -euo pipefail

OCI_TAR="${1:?usage: smoke-test.sh <oci-tar> <fulcio-src> [out-dir]}"
FULCIO_SRC="${2:?usage: smoke-test.sh <oci-tar> <fulcio-src> [out-dir]}"
OUT_DIR="${3:-./smoke-evidence}"
HERE="$(cd "$(dirname "$0")" && pwd)"

mkdir -p "$OUT_DIR"
EXTRACT_DIR="$(mktemp -d)"

echo "== 1) extract fulcio-server from the OCI image =="
python3 "$HERE/extract-fulcio-binary.py" "$OCI_TAR" "$EXTRACT_DIR" | tee "$OUT_DIR/extract.json"

BIN="$(python3 -c "import json,sys; print(json.load(open('$OUT_DIR/extract.json'))['binary_path'])")"
echo "== binary: $BIN =="
file "$BIN" | tee "$OUT_DIR/binary-file.txt"
sha256sum "$BIN" | tee "$OUT_DIR/binary-sha256.txt"
echo "== binary version =="
"$BIN" version | tee "$OUT_DIR/binary-version.txt"

echo "== 2) build forgejo-stand from the patched source =="
( cd "$FULCIO_SRC" && go build -o "$EXTRACT_DIR/forgejo-stand" ./hack/forgejo-stand )
file "$EXTRACT_DIR/forgejo-stand" | tee "$OUT_DIR/stand-file.txt"

echo "== 3) run forgejo-stand against the image binary (one-time keys) =="
FULCIO_BIN="$BIN" STAND_OUT="$OUT_DIR" "$EXTRACT_DIR/forgejo-stand" 2>&1 | tee "$OUT_DIR/stand-stdout.txt"
echo "exit=${PIPESTATUS[0]}" | tee "$OUT_DIR/stand-exit.txt"

echo "== 4) confirm no private keys leaked into evidence =="
if grep -rq 'PRIVATE KEY' "$OUT_DIR"; then
  echo "FAIL: private key material found in evidence" >&2
  exit 1
fi
echo "OK: no private keys in evidence"
rm -rf "$EXTRACT_DIR"
echo "SMOKE TEST COMPLETE"
