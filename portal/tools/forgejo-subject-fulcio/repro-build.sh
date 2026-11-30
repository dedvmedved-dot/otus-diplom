#!/usr/bin/env bash
# Two clean reproducible builds of the Fulcio OCI candidate (P8C #257 rework).
# Each build runs --no-cache (no shared cache between the two), pins
# platform=linux/amd64 and SOURCE_DATE_EPOCH=1795372193, and exports with
# rewrite-timestamp=true so config.created + history[].created are pinned.
# The two manifest digests MUST match for the recipe to be reproducible.
set -euo pipefail

REPO=/root/otus-254
SRC=/root/fulcio-v1.10.2
TOOL=$REPO/portal/tools/forgejo-subject-fulcio
EVID=$REPO/evidence/P8/20261130T105721Z-p8c-257-fulcio-reproducible/build
OUTBASE=/tmp/fulcio-257
mkdir -p "$EVID" "$OUTBASE"

echo "== provenance check (pre-build) =="
( cd "$SRC" && git rev-parse HEAD && git diff --cached | sha256sum ) | tee "$EVID/provenance.txt"

build_one() {
  local n="$1"
  local dest="$OUTBASE/build-$n.tar"
  local meta="$EVID/build-$n-meta.json"
  echo "======== build $n (no-cache) ========"
  buildctl build \
    --frontend dockerfile.v0 \
    --local context="$SRC" \
    --local dockerfile="$TOOL" \
    --opt filename=Containerfile \
    --opt target=deploy \
    --opt platform=linux/amd64 \
    --opt build-arg:SOURCE_DATE_EPOCH=1795372193 \
    --output "type=oci,dest=$dest,rewrite-timestamp=true" \
    --metadata-file="$meta" \
    --progress=plain \
    --no-cache 2>&1 | tail -8
  echo "metadata ($n):"
  cat "$meta"
}

build_one 1
build_one 2

echo "== extract manifest + config + index from each tarball =="
for n in 1 2; do
  t="$OUTBASE/build-$n.tar"
  tar -xOf "$t" index.json > "$EVID/build-$n-index.json"
  M=$(python3 -c "import json;print(json.load(open('$EVID/build-$n-index.json'))['manifests'][0]['digest'])")
  tar -xOf "$t" "blobs/${M//:/\/}" > "$EVID/build-$n-manifest.json"
  C=$(python3 -c "import json;print(json.load(open('$EVID/build-$n-manifest.json'))['config']['digest'])")
  tar -xOf "$t" "blobs/${C//:/\/}" > "$EVID/build-$n-config.json"
  echo "build-$n manifest digest: $M"
  echo "build-$n config digest:   $C"
  python3 -c "import json;c=json.load(open('$EVID/build-$n-config.json'));print('build-$n config.created:',c.get('created'));print('build-$n history created set:',sorted(set(h.get('created') for h in c.get('history',[]))))"
done

echo "== digest comparison =="
D1=$(python3 -c "import json;print(json.load(open('$EVID/build-1-index.json'))['manifests'][0]['digest'])")
D2=$(python3 -c "import json;print(json.load(open('$EVID/build-2-index.json'))['manifests'][0]['digest'])")
{
  echo "build-1 manifest digest: $D1"
  echo "build-2 manifest digest: $D2"
  if [ "$D1" = "$D2" ]; then
    echo "DIGESTS MATCH: reproducible"
  else
    echo "DIGESTS DIFFER: NOT reproducible"
  fi
} | tee "$EVID/digest-comparison.txt"
