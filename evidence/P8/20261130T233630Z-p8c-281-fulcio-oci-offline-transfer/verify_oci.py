#!/usr/bin/env python3
"""P8C #281: offline verification of the exact Fulcio OCI candidate.

Verifies, using ONLY local files (no network / no registry):
  1. OCI layout version.
  2. index.json -> manifest descriptor (digest + size).
  3. The manifest blob's OWN sha256 == candidate digest
     sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
     and its size matches the descriptor (4130).
  4. The config blob closure (manifest.config digest + size).
  5. The layer closure (manifest.layers[i] digest + size for every layer).
  6. config.rootfs.diff_ids == sha256 of each UNcompressed layer (strong closure).

Exit 0 iff every check passes. Prints a labelled per-check transcript.
"""
import hashlib
import json
import sys
import tarfile
import gzip
import io
import os

CANDIDATE_MANIFEST_DIGEST = "sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168"

LAYOUT_DIR = sys.argv[1] if len(sys.argv) > 1 else "b1"

def h(b):
    return "sha256:" + hashlib.sha256(b).hexdigest()

def read(path):
    with open(path, "rb") as f:
        return f.read()

def size(path):
    return os.path.getsize(path)

checks = []
def check(name, ok, detail):
    checks.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

blobs = os.path.join(LAYOUT_DIR, "blobs", "sha256")

# 1. layout version
lay = json.loads(read(os.path.join(LAYOUT_DIR, "oci-layout")))
check("oci-layout version", lay.get("imageLayoutVersion") == "1.0.0",
      f"imageLayoutVersion={lay.get('imageLayoutVersion')!r}")

# 2. index.json
idx = json.loads(read(os.path.join(LAYOUT_DIR, "index.json")))
manifests = idx.get("manifests", [])
check("index schemaVersion", idx.get("schemaVersion") == 2, f"schemaVersion={idx.get('schemaVersion')}")
check("index mediaType", idx.get("mediaType") == "application/vnd.oci.image.index.v1+json",
      f"mediaType={idx.get('mediaType')}")
check("index manifests count", len(manifests) == 1, f"manifests={len(manifests)}")
desc = manifests[0]
check("index descriptor digest", desc.get("digest") == CANDIDATE_MANIFEST_DIGEST,
      f"digest={desc.get('digest')}")
check("index descriptor size", desc.get("size") == 4130, f"size={desc.get('size')}")
check("index platform", desc.get("platform", {}).get("architecture") == "amd64"
      and desc.get("platform", {}).get("os") == "linux",
      f"platform={desc.get('platform')}")

# 3. manifest blob itself
mblob = read(os.path.join(blobs, CANDIDATE_MANIFEST_DIGEST.split(':', 1)[1]))
mblob_digest = h(mblob)
mblob_size = len(mblob)
check("manifest blob sha256 == candidate",
      mblob_digest == CANDIDATE_MANIFEST_DIGEST,
      f"computed={mblob_digest}")
check("manifest blob size == descriptor",
      mblob_size == desc.get("size") and mblob_size == 4130,
      f"size={mblob_size} (descriptor={desc.get('size')})")

manifest = json.loads(mblob)
check("manifest schemaVersion", manifest.get("schemaVersion") == 2,
      f"schemaVersion={manifest.get('schemaVersion')}")
check("manifest mediaType", manifest.get("mediaType") == "application/vnd.oci.image.manifest.v1+json",
      f"mediaType={manifest.get('mediaType')}")

# 4. config closure
cfg_desc = manifest.get("config", {})
cfg_digest = cfg_desc.get("digest")
cfg_size = cfg_desc.get("size")
cblob = read(os.path.join(blobs, cfg_digest.split(':', 1)[1]))
check("config blob sha256 == manifest.config.digest",
      h(cblob) == cfg_digest, f"declared={cfg_digest} computed={h(cblob)}")
check("config blob size == manifest.config.size",
      len(cblob) == cfg_size, f"declared={cfg_size} computed={len(cblob)}")
check("config mediaType", cfg_desc.get("mediaType") == "application/vnd.oci.image.config.v1+json",
      f"mediaType={cfg_desc.get('mediaType')}")

cfg = json.loads(cblob)
check("config architecture", cfg.get("architecture") == "amd64", f"arch={cfg.get('architecture')}")
check("config os", cfg.get("os") == "linux", f"os={cfg.get('os')}")
check("config entrypoint", cfg.get("config", {}).get("Entrypoint") == ["/usr/local/bin/fulcio-server"],
      f"Entrypoint={cfg.get('config', {}).get('Entrypoint')}")

# 5. layer closure
layers = manifest.get("layers", [])
check("layers count", len(layers) == 14, f"layers={len(layers)}")
layer_ok = True
for i, l in enumerate(layers):
    ld = l.get("digest")
    ls = l.get("size")
    lblob = read(os.path.join(blobs, ld.split(':', 1)[1]))
    dh_ok = h(lblob) == ld
    ds_ok = len(lblob) == ls
    if not (dh_ok and ds_ok):
        layer_ok = False
    check(f"layer[{i}] digest+size", dh_ok and ds_ok,
          f"digest={'OK' if dh_ok else 'MISMATCH'} size={'OK' if ds_ok else 'MISMATCH'} "
          f"declared={ld[:18]}…,{ls} computed={h(lblob)[:18]}…,{len(lblob)}")

# 6. diff_ids == uncompressed layer digests (strong closure)
diff_ids = cfg.get("rootfs", {}).get("diff_ids", [])
check("diff_ids count", len(diff_ids) == len(layers),
      f"diff_ids={len(diff_ids)} layers={len(layers)}")
diff_ok = True
for i, (l, did) in enumerate(zip(layers, diff_ids)):
    ld = l.get("digest")
    raw = read(os.path.join(blobs, ld.split(':', 1)[1]))
    # layers are gzip tar; diff_id is sha256 of the UNcompressed tar stream
    if l.get("mediaType", "").endswith("tar+gzip"):
        uncomp = gzip.decompress(raw)
    else:
        uncomp = raw
    uh = h(uncomp)
    if uh != did:
        diff_ok = False
    check(f"diff_id[{i}] == uncompressed layer sha256", uh == did,
          f"declared={did[:18]}… computed={uh[:18]}…")

n_fail = sum(1 for _, ok, _ in checks if not ok)
print("-" * 70)
print(f"TOTAL_CHECKS={len(checks)}  FAILED={n_fail}  ALL_PASS={n_fail == 0}")
print(f"MANIFEST_DIGEST_VERIFIED={mblob_digest == CANDIDATE_MANIFEST_DIGEST}")
print(f"CONFIG_CLOSURE_VERIFIED={h(cblob) == cfg_digest and len(cblob) == cfg_size}")
print(f"LAYER_CLOSURE_VERIFIED={layer_ok}")
print(f"DIFF_ID_CLOSURE_VERIFIED={diff_ok}")
sys.exit(0 if n_fail == 0 else 1)
