#!/usr/bin/env python3
"""Extract the fulcio-server binary from a buildctl type=oci output tarball.

Verification contract (P8C #254 rework, per architect review #256). The
extractor no longer trusts any digest read from JSON — it RECOMPUTES every
hash and verifies the platform and the exact entrypoint file in the FINAL
COPY layer:

  1. index.json -> manifest descriptor: verify platform == linux/amd64.
  2. manifest blob: recompute sha256, MUST equal the index descriptor digest.
  3. config blob:  recompute sha256, MUST equal manifest.config.digest.
  4. every layer blob: recompute sha256, MUST equal its manifest digest.
  5. config.architecture == amd64, config.os == linux.
  6. config.config.Entrypoint -> the exact binary path. That path MUST be a
     REGULAR file (not symlink/dir) present in EXACTLY ONE layer, and that
     layer MUST be the LAST (final COPY) layer of the deploy stage.
  7. ambiguous (entrypoint in >1 layer), absent, or non-final entrypoint
     => non-zero exit.

Prints a JSON object with the verified digests, platform, entrypoint and the
sha256 of the extracted binary.

Usage: extract-fulcio-binary.py <oci-tar> <out-dir>
"""
import hashlib
import io
import json
import os
import sys
import tarfile


def sha256_bytes(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def fail(msg):
    print("EXTRACT ERROR: " + msg, file=sys.stderr)
    return 1


def read_blob(tf, digest):
    """Return the raw bytes of a stored blob, or None if absent."""
    if not digest or not digest.startswith("sha256:"):
        return None
    path = "blobs/" + digest.replace(":", "/")
    try:
        member = tf.getmember(path)
    except KeyError:
        return None
    f = tf.extractfile(member)
    return f.read() if f is not None else None


def load_json_bytes(data, what):
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError("%s malformed: %s" % (what, e))


def layer_open(blob, media_type):
    """Open an OCI layer blob as a tarfile, gzip or uncompressed."""
    if "gzip" in (media_type or ""):
        return tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz")
    return tarfile.open(fileobj=io.BytesIO(blob), mode="r:")


def main():
    if len(sys.argv) != 3:
        print("usage: extract-fulcio-binary.py <oci-tar> <out-dir>", file=sys.stderr)
        return 2
    oci_tar, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)

    with tarfile.open(oci_tar, "r") as tf:
        # ---- 1) index.json -------------------------------------------------
        try:
            f = tf.extractfile("index.json")
        except KeyError:
            return fail("index.json missing")
        if f is None:
            return fail("index.json unreadable")
        raw = f.read()
        try:
            idx = load_json_bytes(raw, "index.json")
        except ValueError as e:
            return fail(str(e))

        manifests = idx.get("manifests") or []
        if not manifests:
            return fail("no manifests in index.json")
        if len(manifests) != 1:
            return fail("expected exactly 1 manifest in index.json, got %d" % len(manifests))
        mdesc = manifests[0]

        plat = mdesc.get("platform") or {}
        if plat.get("architecture") != "amd64" or plat.get("os") != "linux":
            return fail("unexpected platform in index.json: %s" % json.dumps(plat))

        manifest_digest = mdesc.get("digest")
        if not manifest_digest:
            return fail("index.json manifest descriptor has no digest")

        # ---- 2) manifest blob: verify digest -------------------------------
        manifest_bytes = read_blob(tf, manifest_digest)
        if manifest_bytes is None:
            return fail("manifest blob not found for %s" % manifest_digest)
        if sha256_bytes(manifest_bytes) != manifest_digest:
            return fail("manifest digest mismatch: stored %s != declared %s"
                        % (sha256_bytes(manifest_bytes), manifest_digest))

        try:
            manifest = load_json_bytes(manifest_bytes, "manifest")
        except ValueError as e:
            return fail(str(e))

        config_digest = (manifest.get("config") or {}).get("digest")
        if not config_digest:
            return fail("manifest has no config digest")
        layers = manifest.get("layers") or []
        layer_digests = [l.get("digest") for l in layers]
        if not layer_digests or any(not d for d in layer_digests):
            return fail("manifest has no/incomplete layer list")

        # ---- 3) config blob: verify digest --------------------------------
        config_bytes = read_blob(tf, config_digest)
        if config_bytes is None:
            return fail("config blob not found for %s" % config_digest)
        if sha256_bytes(config_bytes) != config_digest:
            return fail("config digest mismatch: stored %s != declared %s"
                        % (sha256_bytes(config_bytes), config_digest))

        try:
            config = load_json_bytes(config_bytes, "config")
        except ValueError as e:
            return fail(str(e))

        # ---- 5) platform ---------------------------------------------------
        if config.get("architecture") != "amd64" or config.get("os") != "linux":
            return fail("unexpected config platform: arch=%s os=%s"
                        % (config.get("architecture"), config.get("os")))

        entrypoint = (config.get("config") or {}).get("Entrypoint") or []
        if not entrypoint or not isinstance(entrypoint, list):
            return fail("image config has no Entrypoint")
        target = entrypoint[0].lstrip("/")
        if not target:
            return fail("empty entrypoint path")

        # ---- 4) every layer: verify digest + locate the exact binary -------
        found_in = []   # layer indexes containing `target` as a regular file
        for i, ld in enumerate(layer_digests):
            blob = read_blob(tf, ld)
            if blob is None:
                return fail("layer blob not found for %s" % ld)
            if sha256_bytes(blob) != ld:
                return fail("layer %d digest mismatch: stored %s != declared %s"
                            % (i, sha256_bytes(blob), ld))
            media_type = layers[i].get("mediaType", "") if i < len(layers) else ""
            try:
                lt = layer_open(blob, media_type)
            except tarfile.ReadError as e:
                return fail("layer %d unreadable: %s" % (i, e))
            with lt:
                for m in lt.getmembers():
                    if m.name.lstrip("/") == target and m.isfile():
                        found_in.append(i)
                        break

        # ---- 6) final COPY layer constraints -------------------------------
        if not found_in:
            return fail("entrypoint %s not found as a regular file in any layer" % target)
        if len(found_in) > 1:
            return fail("ambiguous entrypoint %s present in layers %s"
                        % (target, found_in))
        final_idx = found_in[0]
        if final_idx != len(layer_digests) - 1:
            return fail("entrypoint %s is in layer %d, not the final COPY layer %d"
                        % (target, final_idx, len(layer_digests) - 1))

        # ---- 7) extract the bytes from the final COPY layer ----------------
        blob = read_blob(tf, layer_digests[final_idx])
        media_type = layers[final_idx].get("mediaType", "")
        extracted = None
        try:
            lt = layer_open(blob, media_type)
        except tarfile.ReadError as e:
            return fail("final layer unreadable: %s" % e)
        with lt:
            for m in lt.getmembers():
                if m.name.lstrip("/") == target and m.isfile():
                    f = lt.extractfile(m)
                    if f is None:
                        return fail("cannot read %s from final layer" % m.name)
                    extracted = f.read()
                    break
        if extracted is None:
            return fail("entrypoint %s present in final layer but unreadable" % target)

        # ---- 8) write the binary and report -------------------------------
        binary_path = os.path.join(out_dir, "fulcio-server")
        with open(binary_path, "wb") as out:
            out.write(extracted)
        os.chmod(binary_path, 0o755)
        binary_sha = hashlib.sha256(extracted).hexdigest()

        result = {
            "image_digest": manifest_digest,
            "config_digest": config_digest,
            "layers": layer_digests,
            "platform": plat,
            "entrypoint": entrypoint,
            "binary_layer_index": final_idx,
            "binary_path": binary_path,
            "binary_sha256": binary_sha,
            "digests_verified": True,
        }
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
