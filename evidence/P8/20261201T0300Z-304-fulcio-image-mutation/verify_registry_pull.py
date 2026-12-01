#!/usr/bin/env python3
"""Read-only registry pull verification for aiopslab/fulcio from a cluster node.

Purpose: prove, from an existing cluster node and with the read-only registry
credential, that the published image referenced by manifest digest
sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168
is pullable and that the manifest, config and every layer blob match their
digests and sizes.

Deliberate constraints (task #299):
  * no workload / Certificate-Transparency config / Portal mutation;
  * nothing is written to the containerd content store or to the kubelet image
    cache -- blobs are streamed, hashed and discarded (read-only pull);
  * the image is never executed;
  * the credential is read from a file (0600), never from argv, and is never
    printed or written to the report.

Exit codes: 0 = all checks PASS, 2 = digest/size mismatch, 3 = transport/auth
problem, 4 = usage problem.
"""
import base64
import hashlib
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HOST = "git.aiopslab.online"
REPO = "aiopslab/fulcio"
TAG = "v1.10.2"
MANIFEST_DIGEST = "sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168"
REGISTRY_USER = "gitaiopslab"
TOKEN_FILE = "/root/299-mut/pull.token"
ACCEPT = ", ".join([
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
])

CHECKS = []


def say(line=""):
    print(line, flush=True)


def check(name, ok, detail=""):
    CHECKS.append({"check": name, "result": "PASS" if ok else "FAIL", "detail": detail})
    say("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" -- " + detail) if detail else ""))
    return ok


def http(url, headers=None, method="GET", bearer=None, stream_to=None):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    if bearer:
        req.add_header("Authorization", "Bearer " + bearer)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
        return resp.status, dict(resp.headers), resp
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def read_all(resp):
    return resp if isinstance(resp, (bytes, bytearray)) else resp.read()


def digest_of_stream(stream, sink=None):
    h = hashlib.sha256()
    n = 0
    while True:
        chunk = stream.read(1 << 20)
        if not chunk:
            break
        h.update(chunk)
        n += len(chunk)
        if sink is not None:
            sink.write(chunk)
    return "sha256:" + h.hexdigest(), n


def main():
    say("=== Fulcio v1.10.2 -- read-only registry pull verification (cluster node) ===")
    say("node:    %s" % socket.gethostname())
    say("utc:     %s" % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    say("python:  %s" % sys.version.split()[0])
    say("request: %s/%s:%s @ %s" % (HOST, REPO, TAG, MANIFEST_DIGEST))
    say("")

    if not os.path.exists(TOKEN_FILE):
        say("credential file %s missing" % TOKEN_FILE)
        return 4
    st = os.stat(TOKEN_FILE)
    say("credential file: %s mode=%o owner_uid=%d (value never printed)" %
        (TOKEN_FILE, st.st_mode & 0o777, st.st_uid))
    with open(TOKEN_FILE, "r", encoding="utf-8") as fh:
        token = fh.read().strip()
    if not token:
        say("credential file is empty")
        return 4

    say("")
    say("--- 1. anonymous /v2/ (expected 401) ---")
    code, hdrs, body = http("https://%s/v2/" % HOST)
    say("  HTTP %s" % code)
    www = hdrs.get("Www-Authenticate", "")
    realm = urllib.parse.urlparse(
        (www.split('realm="')[1].split('"')[0] if 'realm="' in www else ""))
    say("  realm host/path: %s%s" % (realm.netloc or "-", realm.path or "-"))
    check("anonymous /v2/ rejected (401)", code == 401, "HTTP %s" % code)

    say("")
    say("--- 2. bearer token for scope repository:%s:pull ---" % REPO)
    q = urllib.parse.urlencode({"service": "container_registry",
                                "scope": "repository:%s:pull" % REPO})
    basic = base64.b64encode(("%s:%s" % (REGISTRY_USER, token)).encode()).decode()
    code, hdrs, body = http("https://%s/v2/token?%s" % (HOST, q),
                            headers={"Authorization": "Basic " + basic})
    say("  HTTP %s" % code)
    if code != 200:
        say("  body: %s" % body[:200].decode("utf-8", "replace"))
        return 3
    body = read_all(body)
    tok = json.loads(body)
    rtoken = tok.get("token") or tok.get("access_token")
    payload = json.loads(base64.urlsafe_b64decode(rtoken.split(".")[1] + "=="))
    acc = payload.get("access") or []
    say("  token payload (values redacted): UserID=%s Scope=%s access=%s" %
        (payload.get("UserID"), payload.get("Scope"), json.dumps(acc)))
    scope_ok = not acc or any(
        a.get("name") == REPO and "pull" in (a.get("actions") or []) for a in acc)
    check("bearer token issued for pull scope", bool(rtoken) and scope_ok,
          "access entries: %d" % len(acc))
    write_ok = any(a.get("name") == REPO and "push" in (a.get("actions") or []) for a in acc)
    check("credential carries no push/publish action on the repository", not write_ok,
          "publisher capability absent" if not write_ok else "PUSH PRESENT")

    say("")
    say("--- 3. manifest by digest (%s) ---" % MANIFEST_DIGEST)
    url = "https://%s/v2/%s/manifests/%s" % (HOST, REPO, MANIFEST_DIGEST)
    code, hdrs, resp = http(url, headers={"Accept": ACCEPT}, bearer=rtoken)
    say("  HTTP %s" % code)
    say("  Content-Type: %s" % hdrs.get("Content-Type"))
    dcd = hdrs.get("Docker-Content-Digest")
    say("  Docker-Content-Digest: %s" % dcd)
    if code != 200:
        return 3
    mbytes = read_all(resp)
    mdigest = "sha256:" + hashlib.sha256(mbytes).hexdigest()
    say("  body sha256: %s (%d bytes)" % (mdigest, len(mbytes)))
    ok = check("manifest body digest == requested digest", mdigest == MANIFEST_DIGEST)
    ok &= check("Docker-Content-Digest == requested digest", dcd == MANIFEST_DIGEST)
    manifest = json.loads(mbytes)
    say("  mediaType: %s  schemaVersion: %s" % (manifest.get("mediaType"), manifest.get("schemaVersion")))
    if not ok:
        return 2
    check("manifest is a single image manifest (not an index)",
          "manifests" not in manifest, "layers key present" if "layers" in manifest else "no layers key")
    if "manifests" in manifest:
        say("  index children: %d -- STOP, digest points at an index" % len(manifest["manifests"]))
        return 2

    say("")
    say("--- 4. tag %s resolves to the same digest ---" % TAG)
    code, hdrs, resp = http("https://%s/v2/%s/manifests/%s" % (HOST, REPO, TAG),
                            headers={"Accept": ACCEPT}, bearer=rtoken)
    say("  HTTP %s  Docker-Content-Digest: %s" % (code, hdrs.get("Docker-Content-Digest")))
    tag_digest = hdrs.get("Docker-Content-Digest") or (
        "sha256:" + hashlib.sha256(read_all(resp)).hexdigest() if code == 200 else "")
    check("tag %s -> %s" % (TAG, MANIFEST_DIGEST), tag_digest == MANIFEST_DIGEST,
          "tag digest %s" % tag_digest)

    say("")
    say("--- 5. config + all layer blobs: availability, digest, size ---")
    items = [("config", manifest["config"])] + [
        ("layer[%02d]" % i, l) for i, l in enumerate(manifest.get("layers", []))]
    say("  entries: config=1 layers=%d total=%d" % (len(manifest.get("layers", [])), len(items)))
    check("layer count is 14 (as in #298 publication)", len(manifest.get("layers", [])) == 14,
          "%d layers" % len(manifest.get("layers", [])))

    all_ok = True
    total_bytes = 0
    for name, desc in items:
        dg = desc["digest"]
        sz = desc.get("size")
        burl = "https://%s/v2/%s/blobs/%s" % (HOST, REPO, dg)
        t0 = time.time()
        code, hdrs, resp = http(burl, bearer=rtoken)
        if code != 200:
            all_ok &= check("%s reachable" % name, False, "HTTP %s" % code)
            continue
        got, n = digest_of_stream(resp)
        dt = time.time() - t0
        total_bytes += n
        okd = got == dg
        oks = (sz is None) or (n == sz)
        all_ok &= check("%s %s" % (name, dg),
                        okd and oks,
                        "bytes=%d size_hdr=%s %.2fs%s" % (
                            n, sz, dt,
                            "" if okd else " GOT %s" % got) +
                        ("" if oks else " SIZE MISMATCH"))
        del resp

    say("")
    say("  transferred (streamed, discarded): %d bytes" % total_bytes)

    say("")
    say("--- 6. locally cached image state untouched (no pull into containerd) ---")
    say("  method: HTTP API v2 pull with per-blob sha256 verification;")
    say("  no blob written to /var/lib/containerd, no image record created.")

    failed = [c for c in CHECKS if c["result"] != "PASS"]
    say("")
    say("--- result ---")
    say("  checks: %d, passed: %d, failed: %d" % (len(CHECKS), len(CHECKS) - len(failed), len(failed)))
    say("  verifying node: %s" % socket.gethostname())
    say("  exit: %d" % (0 if not failed and all_ok else 2))
    print(json.dumps({"node": socket.gethostname(),
                      "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                      "digest": MANIFEST_DIGEST,
                      "checks_total": len(CHECKS),
                      "checks_failed": len(failed),
                      "layers": len(manifest.get("layers", [])),
                      "bytes_streamed": total_bytes}), flush=True)
    return 0 if (not failed and all_ok) else 2


if __name__ == "__main__":
    sys.exit(main())
