#!/usr/bin/env python3
"""Independent offline re-verification of the Fulcio OCI candidate archive.

Read-only, stdlib only, no network, no secrets. Recomputes the archive sha256,
extracts the OCI layout, and verifies closure: index.json -> manifest digest,
manifest -> config digest, and every layer by digest+size, plus the
uncompressed diff_ids count. Emits per-check PASS/FAIL and exits 0 only if all
pass.

Usage:
    python3 verify_fulcio_candidate.py <archive1.tar> [archive2.tar]

Expected values (source: work order #284 / decision #276 / list #261):
    archive sha256 = c43b543d7a7eb26ee02a60fda214f1c88a255f4a94c0bec7877dc3933da722c6
    manifest digest = sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
    config digest   = sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3
"""
import hashlib
import json
import sys
import tarfile

EXPECT_ARCH = "c43b543d7a7eb26ee02a60fda214f1c88a255f4a94c0bec7877dc3933da722c6"
EXPECT_MANIFEST = "f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168"
EXPECT_CONFIG = "2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3"

checks = []


def chk(name, ok, detail=""):
    checks.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" {detail}" if detail else ""))


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def read_members(path):
    mem = {}
    with tarfile.open(path, "r:") as t:
        for m in t.getmembers():
            if m.isfile():
                f = t.extractfile(m)
                mem[m.name] = f.read()
    return mem


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    paths = sys.argv[1:]

    # 1. archive sha256 for each provided file
    arch_hashes = [sha256_file(p) for p in paths]
    for p, a in zip(paths, arch_hashes):
        chk(f"archive sha256 == {EXPECT_ARCH[:12]}… ({p.split('/')[-1]})",
            a == EXPECT_ARCH, f"got {a}")
    if len(arch_hashes) > 1:
        chk("all archives byte-identical",
            len(set(arch_hashes)) == 1, "")

    # 2. parse primary archive
    mem = read_members(paths[0])
    chk("oci-layout version",
        mem.get("oci-layout", b"").strip() == b'{"imageLayoutVersion":"1.0.0"}', "")
    chk("index.json present", "index.json" in mem, "")

    index = json.loads(mem["index.json"])
    manifests = index.get("manifests", [])
    chk("index has 1 manifest", len(manifests) == 1, f"count={len(manifests)}")
    mdesc = manifests[0]
    chk("index manifest digest == f268bfac",
        mdesc.get("digest", "").replace("sha256:", "") == EXPECT_MANIFEST,
        f"got {mdesc.get('digest')}")
    chk("index manifest size == 4130", mdesc.get("size") == 4130,
        f"size={mdesc.get('size')}")
    chk("platform linux/amd64",
        mdesc.get("platform", {}).get("os") == "linux"
        and mdesc.get("platform", {}).get("architecture") == "amd64", "")

    # 3. manifest blob
    man_blob_path = f"blobs/sha256/{EXPECT_MANIFEST}"
    chk("manifest blob present", man_blob_path in mem, "")
    man_bytes = mem.get(man_blob_path, b"")
    chk("manifest blob size == 4130", len(man_bytes) == 4130,
        f"size={len(man_bytes)}")
    chk("manifest blob sha256 == f268bfac",
        hashlib.sha256(man_bytes).hexdigest() == EXPECT_MANIFEST, "")
    manifest = json.loads(man_bytes)
    cfg = manifest.get("config", {})
    cfg_digest = cfg.get("digest", "").replace("sha256:", "")
    chk("manifest config digest == 2db217da", cfg_digest == EXPECT_CONFIG,
        f"got {cfg_digest}")
    chk("manifest config size == 3023", cfg.get("size") == 3023,
        f"size={cfg.get('size')}")

    # 4. config blob
    cfg_blob_path = f"blobs/sha256/{EXPECT_CONFIG}"
    chk("config blob present", cfg_blob_path in mem, "")
    cfg_bytes = mem.get(cfg_blob_path, b"")
    chk("config blob sha256 == 2db217da",
        hashlib.sha256(cfg_bytes).hexdigest() == EXPECT_CONFIG, "")

    # 5. layer closure
    layers = manifest.get("layers", [])
    chk("manifest layers count == 14", len(layers) == 14, f"count={len(layers)}")
    for i, l in enumerate(layers):
        d = l.get("digest", "").replace("sha256:", "")
        s = l.get("size")
        bp = f"blobs/sha256/{d}"
        ok = bp in mem
        if ok:
            data = mem[bp]
            ok = len(data) == s and hashlib.sha256(data).hexdigest() == d
        chk(f"layer[{i}] digest+size closure", ok, f"digest={d[:12]}… size={s}")

    # 6. rootfs.diff_ids
    config = json.loads(cfg_bytes)
    rdiffs = config.get("rootfs", {}).get("diff_ids") or []
    chk("config.rootfs.diff_ids count == 14", len(rdiffs) == 14,
        f"count={len(rdiffs)}")

    total = len(checks)
    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\nTOTAL={total} PASS={passed} FAIL={total - passed}")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
