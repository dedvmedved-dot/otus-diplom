#!/usr/bin/env python3
"""Extract the fulcio-server binary from a buildctl type=oci output tarball.

Reads the OCI image layout produced by `buildctl build --output type=oci,dest=...`,
resolves the single-platform manifest, walks the layers bottom-up, and extracts
the first `usr/local/bin/fulcio-server` it finds (the deploy-stage COPY).

Prints, on stdout, a JSON object with the manifest digest (the image digest),
the config digest, the layer digests, and the sha256 of the extracted binary.

Usage: extract-fulcio-binary.py <oci-tar> <out-dir>
"""
import hashlib
import json
import os
import sys
import tarfile


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if len(sys.argv) != 3:
        print("usage: extract-fulcio-binary.py <oci-tar> <out-dir>", file=sys.stderr)
        return 2
    oci_tar, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)

    with tarfile.open(oci_tar, "r") as tf:
        names = tf.getnames()

        # index.json -> manifest digest
        idx = json.load(tf.extractfile("index.json"))
        manifests = idx.get("manifests", [])
        # pick the first manifest (single-platform build)
        if not manifests:
            print("no manifests in index.json", file=sys.stderr)
            return 3
        manifest_digest = manifests[0]["digest"]  # sha256:...
        manifest_blob = "blobs/" + manifest_digest.replace(":", "/")

        manifest = json.load(tf.extractfile(manifest_blob))
        config_digest = manifest.get("config", {}).get("digest", "")
        layer_digests = [l["digest"] for l in manifest.get("layers", [])]

        binary_sha = None
        binary_path = None
        # walk layers bottom-up (base first), later layers overwrite
        for i, ld in enumerate(layer_digests):
            blob = "blobs/" + ld.replace(":", "/")
            member = tf.getmember(blob)
            # extract this layer to a temp dir to scan for the binary
            with tarfile.open(fileobj=tf.extractfile(member), mode="r:gz") as lt:
                for m in lt.getmembers():
                    if m.name.rstrip("/").endswith("usr/local/bin/fulcio-server") or \
                       m.name == "usr/local/bin/fulcio-server":
                        f = lt.extractfile(m)
                        data = f.read()
                        binary_path = os.path.join(out_dir, "fulcio-server")
                        with open(binary_path, "wb") as out:
                            out.write(data)
                        binary_sha = hashlib.sha256(data).hexdigest()
                        os.chmod(binary_path, 0o755)
                        break
            if binary_sha is not None:
                break

        result = {
            "image_digest": manifest_digest,
            "config_digest": config_digest,
            "layers": layer_digests,
            "binary_path": binary_path,
            "binary_sha256": binary_sha,
        }
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
