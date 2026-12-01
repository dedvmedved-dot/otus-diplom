#!/bin/bash
# P8C #320 — run the offline verification of the PREPARED sigstore diffs.
# Usage: bash manifests/sigstore/ct-enable/verify_ct_enable.sh [chart-dir]
# Without a chart-dir the pinned chart sigstore/scaffold 0.6.125 is downloaded
# into a temp dir (network to sigstore.github.io required, no other access).
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
python3 "$HERE/verify_ct_enable.py" \
  --baseline "$HERE/values-baseline.yaml" \
  --patch-dir "$HERE" \
  ${1:+--chart "$1"}
