#!/usr/bin/env python3
"""P8C #327 - derive the LIMITED Fulcio/CT package from the render, and prove the
derivation is machine-checkable instead of hand-typed.

Input: the historical baseline fixture (values-baseline.yaml), the kit patches
(320a/320b) and the pinned scaffold chart. Output: the three artifacts a future
admission window would apply, each produced by projection from ONE render:

  1. limited-fulcio-patch.json      - JSON-patch: Fulcio args + initContainers only
  2. limited-fulcio-config-merge.json - merge-patch for ConfigMap/fulcio-config
  3. limited-ct-objects.yaml        - the CT workload/RBAC/ConfigMap objects

Nothing here talks to a cluster, reads a Secret, issues a certificate, signs,
publishes or deploys. The point of the script is that the applied gate and the
source gate cannot silently diverge: the strict gate script is read from
ctlog-get-roots-gate.sh, injected into the values patch, rendered by Helm, and
extracted again from the render; every hop is compared byte for byte.

Usage:
  build_limited_package.py --baseline manifests/sigstore/ct-enable/values-baseline.yaml \
      --patch-dir manifests/sigstore/ct-enable --chart /path/to/scaffold-0.6.125 \
      --out-dir evidence/P8/<ts>-327-ct-gate-rollback [--check]
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

CT_URL = "http://ctlog.sigstore.svc/sigstorescaffolding"
CT_ROOTS_PATH = "/ct/v1/get-roots"
GATE_NAME = "verify-ctlog-get-roots"
WAIT_NAME = "check-ctlog-health"
CHART_VERSION = "0.6.125"
APPLET_FILE = "pinned-image-applets.txt"

# The command set the gate is allowed to use. Pinned so that a change to the
# contract shows up as a deliberate edit here and not as a silent new dependency.
EXPECTED_GATE_COMMANDS = {"awk", "base64", "cat", "curl", "head", "od", "rm", "sed", "tr", "wc"}

KEYWORDS = {
    "if", "then", "else", "elif", "fi", "while", "do", "done", "for", "in", "case",
    "esac", "return", "exit", "set", "trap", "eval", "unset", "shift", "break",
    "continue", "local", "export", "readonly", ":",
}
BUILTINS = {
    "[", "test", "echo", "printf", "read", "cd", "true", "false", "umask", "wait",
    "exec", "pwd", "getopts", "ulimit", "command", "type", "hash", "alias", "unalias",
    "let", "source", ".",
}
WRAPPERS = {"exec", "command", "eval", "time", "nohup", "env"}


def _quoted_end(text, i):
    n, depth, j = len(text), 0, i + 1
    while j < n:
        if text[j] == "\\":
            j += 2
            continue
        if text.startswith("$(", j):
            depth += 1
            j += 2
            continue
        if text[j] == ")" and depth:
            depth -= 1
            j += 1
            continue
        if text[j] == '"' and depth == 0:
            return j + 1
        j += 1
    return n


def _sub_end(text, i):
    n, depth, j, q = len(text), 1, i + 2, ""
    while j < n and depth:
        ch = text[j]
        if q:
            if ch == "\\":
                j += 2
                continue
            if ch == q:
                q = ""
        elif ch in "'\"":
            q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        j += 1
    return j


def _walk_shell(text, out, seen, funcs):
    """Unquoted shell text goes to `out`; every construct that still runs - a $()
    body or the inside of a double-quoted string - is descended into."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if text.startswith("$(", i):
            j = _sub_end(text, i)
            inner = text[i + 2:j - 1]
            if not inner.lstrip().startswith("("):        # $(( )) is arithmetic
                _commands_in(inner, seen, funcs)
            i = j
            continue
        if c == "'":
            j = text.find("'", i + 1)
            i = n if j < 0 else j + 1
            continue
        if c == '"':
            j = _quoted_end(text, i)
            _walk_shell(text[i + 1:j - 1], [], seen, funcs)
            i = j
            continue
        out.append(c)
        i += 1
    return out


def _commands_in(text, seen, funcs):
    flat = "".join(_walk_shell(text, [], seen, funcs))
    for op in ("&&", "||", "`", ";", "|", "(", ")", "\n"):
        flat = flat.replace(op, "\n")
    for frag in flat.split("\n"):
        words = frag.split()
        idx = 0
        while idx < len(words):
            w = words[idx]
            if (w in KEYWORDS or w == "!" or w.startswith("-")
                    or w[:1] in "<>$#" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w)):
                idx += 1
                continue
            break
        if idx >= len(words):
            continue
        w = words[idx]
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_.-]*$", w):
            continue
        if w in WRAPPERS:
            idx += 1
            while idx < len(words) and (words[idx].startswith("-") or words[idx].startswith("$")):
                idx += 1
            if idx < len(words) and re.match(r"^[A-Za-z_][A-Za-z0-9_.-]*$", words[idx]):
                seen.add(words[idx])
            continue
        if w in BUILTINS or w in funcs:
            continue
        seen.add(w)
    return seen


def shell_command_words(script):
    """The external command words the shell part of a script invokes.

    The quoted awk heredoc is dropped (its lines are awk, not shell) and comments
    are dropped. Command substitutions and double-quoted strings are descended
    into, because the shell runs what is inside them; single-quoted text is not.
    Comparing the result with the applet list of the pinned image catches the
    failure mode a hand-written "no jq/sed/base64" allow-list cannot: a new tool
    that the image does not have.
    """
    body, skip = [], False
    for line in script.split("\n"):
        if skip:
            if line.strip() == "CT_GATE_AWK":
                skip = False
            continue
        body.append(line)
        if "<<'CT_GATE_AWK'" in line:
            skip = True
    body = "\n".join(l for l in body if l.strip() and not l.strip().startswith("#"))
    funcs = set(re.findall(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(\)\s*\{", body, re.M))
    return _commands_in(body, set(), funcs)


def applet_inventory(path):
    """(image reference from the header, set of words) of pinned-image-applets.txt."""
    image, words = "", set()
    for line in open(path):
        s = line.strip()
        if s.startswith("#"):
            m = re.search(r"(docker\.io/[^\s@]+@sha256:[0-9a-f]{64})", s)
            if m and not image:
                image = m.group(1)
            continue
        if s:
            words.add(s)
    return image, words

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))
    return ok


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def sha256(data):
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def render(chart, values_file, ns="sigstore"):
    r = run(["helm", "template", "sigstore", chart, "-n", ns, "-f", values_file])
    if r.returncode != 0:
        raise SystemExit(f"helm template failed:\n{r.stdout}\n{r.stderr}")
    return r.stdout


def docs(text):
    return [d for d in yaml.safe_load_all(text) if d]


def dump_yaml_stream(ds):
    return yaml.safe_dump_all(ds, sort_keys=False, default_flow_style=False, allow_unicode=True, width=10**6)


def patched_values(baseline, patch_dir, work):
    """Apply 320a+320b to a private copy of the baseline fixture, in a temp git repo."""
    repo = os.path.join(work, "repo")
    os.makedirs(os.path.join(repo, "manifests", "sigstore"))
    run(["git", "init", "-q"], cwd=repo)
    tgt = os.path.join(repo, "manifests", "sigstore", "values.yaml")
    shutil.copyfile(baseline, tgt)
    run(["git", "add", "-A"], cwd=repo)
    for p in ("320a-ct-enable.patch", "320b-fulcio-forgejo-subject.patch"):
        r = run(["git", "apply", os.path.join(patch_dir, p)], cwd=repo)
        if r.returncode != 0:
            raise SystemExit(f"git apply {p} failed:\n{r.stderr}")
    return tgt


def stable_render_hash(text):
    """The chart renders RANDOM Secret payloads (mysql/rekor passwords), so the raw
    render hash changes on every run and cannot serve as provenance. Hash the
    document set instead, with Secret payloads redacted and chart-generated
    metadata.annotations dropped - deterministic for a fixed chart + values."""
    entries = []
    for d in docs(text):
        body = json.loads(json.dumps(d, default=str))
        if body.get("kind") == "Secret":
            body["data"] = {k: "<redacted>" for k in (body.get("data") or {})}
            body["stringData"] = {k: "<redacted>" for k in (body.get("stringData") or {})}
        body.get("metadata", {}).pop("annotations", None)
        key = (body.get("kind"), body.get("metadata", {}).get("namespace", ""), body.get("metadata", {}).get("name", ""))
        entries.append(json.dumps([key, body], sort_keys=True, default=str))
    return sha256("\n".join(sorted(entries)))


def is_ct_object(d):
    name = d.get("metadata", {}).get("name") or ""
    if "createtree" in name and "rekor" in name:
        return False
    return ("ctlog" in name) or ("ctconfig" in name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--patch-dir", required=True)
    ap.add_argument("--chart", required=True, help="already extracted scaffold-0.6.125 chart dir")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--check-dir", help="compare the freshly generated artifacts against this committed directory, byte for byte")
    a = ap.parse_args()

    a.baseline = os.path.abspath(a.baseline)
    a.patch_dir = os.path.abspath(a.patch_dir)
    # the rollback guard's reference set lives in preflight_prestate; the render
    # must produce exactly it, so import the same module the guard uses
    sys.path.insert(0, a.patch_dir)
    import preflight_prestate
    a.chart = os.path.abspath(a.chart)
    a.out_dir = os.path.abspath(a.out_dir)
    gate_path = os.path.join(a.patch_dir, "ctlog-get-roots-gate.sh")
    gate_src = open(gate_path).read()
    check("gate script present in the kit", os.path.exists(gate_path), gate_path)

    chart_yaml = open(os.path.join(a.chart, "Chart.yaml")).read()
    check(f"chart is the pinned {CHART_VERSION}",
          re.search(rf"^version:\s*{re.escape(CHART_VERSION)}\s*$", chart_yaml, re.M) is not None)

    work = tempfile.mkdtemp(prefix="p8c327-")
    try:
        values = patched_values(a.baseline, a.patch_dir, work)
        kit_values = yaml.safe_load(open(values))
        kit_gate = (kit_values["fulcio"]["init"]["extraInitContainers"][0])
        check("320a embeds the gate script byte-for-byte",
              kit_gate["command"][2] == gate_src and kit_gate["name"] == GATE_NAME,
              f"gate {len(gate_src)} bytes, patch copy {len(kit_gate['command'][2])} bytes")
        text = render(a.chart, values)
        ds = docs(text)

        ful = [d for d in ds if d.get("kind") == "Deployment" and d["metadata"]["name"] == "fulcio"]
        if len(ful) != 1:
            raise SystemExit("no single Deployment/fulcio in the render")
        pod = ful[0]["spec"]["template"]["spec"]
        args = pod["containers"][0]["args"]
        inits = pod.get("initContainers") or []

        # ---- source-of-truth checks on the rendered gate
        names = [i["name"] for i in inits]
        check("chart wait container still first (it cannot be dropped by values)",
              names[:1] == [WAIT_NAME], str(names))
        gates = [i for i in inits if i["name"] == GATE_NAME]
        check("strict gate rendered exactly once", len(gates) == 1, str(names))
        gate = gates[0]
        script = (gate.get("command") or ["", "", ""])[2]
        check("rendered gate script == ctlog-get-roots-gate.sh", script == gate_src,
              f"{len(script)} vs {len(gate_src)} bytes")
        check("gate script is the LAST init container (runs after the wait)",
              names[-1] == GATE_NAME, str(names))
        env = {e["name"]: e["value"] for e in gate.get("env") or []}
        check("gate probes the same URL Fulcio will use",
              env.get("CT_ROOTS_URL") == CT_URL + CT_ROOTS_PATH, str(env.get("CT_ROOTS_URL")))
        check("gate probes get-roots, not add-chain (a read, not a log write)",
              env.get("CT_ROOTS_URL", "").endswith(CT_ROOTS_PATH))
        images = {i["image"] for i in inits}
        check("all init containers use one digest-pinned image", len(images) == 1 and "@sha256:" in images.pop(), str(images))
        gate_image = inits[0]["image"]
        check("gate has no continueOnError escape hatch", not gate.get("continueOnError"))
        check("gate fails closed: no shell fallback, script exits non-zero on failure",
              "exit 1" in script and "exit 0" in script)
        check("gate checks the HTTP status explicitly",
              "%{http_code}" in script and '= "200"' in script)
        # ---- structural parsing, not substring matching (#329 remark 1)
        check("gate parses the JSON body structurally (tokenizer + grammar, no substring search)",
              "CT_GATE_AWK" in script and "parse_object" in script and "parse_array" in script
              and "parse_string" in script and "trailing data after the JSON object" in script)
        # code only: the header comment is allowed to name what was removed
        gate_code = "\n".join(l for l in script.split("\n")
                               if l.strip() and not l.strip().startswith("#"))
        check("gate no longer accepts a payload on an `MII` prefix or a bare length floor",
              "MII" not in gate_code and "MII" in script)
        check("gate requires a single top-level \"certificates\" array and refuses duplicates",
              'duplicate top-level' in script and 'is not an array' in script)
        check("gate decodes base64 instead of checking the alphabet only",
              "base64 -d" in script)
        check("gate compares the DER length header with the decoded size",
              "od -An -tu1" in script and '[ "$want" -eq "$size" ]' in script)
        check("gate refuses BER indefinite length and non-minimal DER length",
              "indefinite-length" in script and "non-minimal DER length" in script)
        check("gate requires the first inner element to be a SEQUENCE (TBSCertificate)",
              "not an X.509 Certificate" in script)
        # ---- #331: control bytes are refused as BYTES, before the reader runs
        check("gate refuses control bytes document-wide, on the bytes curl wrote",
              "bad_bytes=" in script and "tr -d '" in script
              and script.index("bad_bytes=") < script.index("awk -v diag="),
              "the scan line precedes the invocation of the JSON reader")
        check("gate's string reader rejects every byte below 0x20, not only LF, TAB and CR",
              'if (c < " ") {' in script and "export LC_ALL=C" in script)
        # ---- every command the gate invokes must exist in the pinned image
        inv_image, inv_words = applet_inventory(os.path.join(a.patch_dir, APPLET_FILE))
        gate_words = shell_command_words(script)
        check(f"{APPLET_FILE}: the applet inventory belongs to the image the chart pins",
              inv_image == gate_image, f"{inv_image} vs {gate_image}")
        check("gate invokes exactly the pinned command set (no silent new dependency)",
              gate_words == EXPECTED_GATE_COMMANDS,
              f"used={sorted(gate_words)} expected={sorted(EXPECTED_GATE_COMMANDS)}")
        check("every command the gate invokes exists in the pinned image",
              gate_words <= inv_words,
              f"missing from the image: {sorted(gate_words - inv_words) or 'none'}")
        check("gate never reads a Secret / never mounts one",
              not gate.get("volumeMounts") and "secret" not in json.dumps(gate).lower())

        ctu = [x for x in args if x.startswith("--ct-log-url")]
        check("Fulcio --ct-log-url is non-empty and equals the probed prefix",
              ctu == [f"--ct-log-url={CT_URL}"] and env.get("CT_ROOTS_URL") == CT_URL + CT_ROOTS_PATH, str(ctu))

        # ---- derived artifacts
        os.makedirs(a.out_dir, exist_ok=True)
        patch = [
            {"op": "replace", "path": "/spec/template/spec/containers/0/args", "value": args},
            {"op": "add", "path": "/spec/template/spec/initContainers", "value": inits},
        ]
        patch_path = os.path.join(a.out_dir, "limited-fulcio-patch.json")
        patch_text = json.dumps(patch, indent=2, ensure_ascii=False) + "\n"
        open(patch_path, "w").write(patch_text)
        check("limited patch carries args AND initContainers from the same render",
              json.loads(patch_text)[0]["value"] == args and json.loads(patch_text)[1]["value"] == inits)

        cms = [d for d in ds if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "fulcio-config"]
        check("exactly one ConfigMap/fulcio-config rendered", len(cms) == 1)
        cfg_bytes = cms[0]["data"]["config.json"]
        target = os.path.join(a.patch_dir, "fulcio-config.forgejo-subject.json")
        check("rendered config.json == committed fulcio-config.forgejo-subject.json (semantically)",
              os.path.exists(target) and json.loads(open(target).read()) == json.loads(cfg_bytes),
              f"rendered {len(cfg_bytes)} bytes, committed {os.path.getsize(target) if os.path.exists(target) else 0} bytes")
        merge_path = os.path.join(a.out_dir, "limited-fulcio-config-merge.json")
        merge_text = json.dumps({"data": {"config.json": cfg_bytes}}, indent=2, ensure_ascii=False) + "\n"
        open(merge_path, "w").write(merge_text)

        ct = [d for d in ds if is_ct_object(d)]
        kinds = sorted((d["kind"], d["metadata"]["name"]) for d in ct)
        check("12 CT objects selected", len(ct) == 12, str(len(ct)))
        check("no Secret in the CT object set", not [d for d in ct if d["kind"] == "Secret"])
        check("rekor createtree excluded from the CT set",
              not [n for k, n in kinds if "rekor" in n])
        ct_path = os.path.join(a.out_dir, "limited-ct-objects.yaml")
        open(ct_path, "w").write(
            "# P8C #327 - derived from the same render as limited-fulcio-patch.json.\n"
            "# Apply order: ServiceAccounts, ConfigMap, Roles/RoleBindings, Service, Deployment, Jobs.\n"
            + dump_yaml_stream(ct))
        check("CT objects file holds exactly the 12 rendered documents",
              len(docs(open(ct_path).read())) == 12)
        # ---- the rollback guard's reference set must BE the render (#329 remark 2)
        identity = {(d["apiVersion"], d["kind"], d["metadata"].get("namespace"), d["metadata"]["name"])
                    for d in ct}
        check("every CT object in the render carries an explicit namespace",
              all(t[2] for t in identity), str(sorted({str(t[2]) for t in identity})))
        check("the guard's admitted identity set == the render's (apiVersion, kind, namespace, name)",
              identity == set(preflight_prestate.CT_ADMITTED),
              f"render-only={sorted(identity - set(preflight_prestate.CT_ADMITTED))} "
              f"guard-only={sorted(set(preflight_prestate.CT_ADMITTED) - identity)}")
        _parsed_docs, parsed, guard_problems = preflight_prestate.ct_identity(ct_path)
        check("the guard's own parser accepts the delete list and returns that identity set",
              not guard_problems and parsed == identity, str(guard_problems[:2]))

        # ---- provenance of every artifact
        prov = {
            "chart": f"sigstore/scaffold {CHART_VERSION}",
            "baseline_sha256": sha256(open(a.baseline, "rb").read()),
            "gate_script_sha256": sha256(gate_src),
            "gate_script_bytes": len(gate_src),
            "render_stable_sha256": stable_render_hash(text),
            "render_documents": len(docs(text)),
            "artifacts": {os.path.basename(p): {"bytes": os.path.getsize(p), "sha256": sha256(open(p, "rb").read())}
                          for p in (patch_path, merge_path, ct_path)},
        }
        open(os.path.join(a.out_dir, "limited-package.provenance.json"), "w").write(
            json.dumps(prov, indent=2) + "\n")
        print(json.dumps(prov["artifacts"], indent=2))

        if a.check_dir:
            a.check_dir = os.path.abspath(a.check_dir)
            for name in ("limited-fulcio-patch.json", "limited-fulcio-config-merge.json",
                         "limited-ct-objects.yaml"):
                committed = os.path.join(a.check_dir, name)
                same = os.path.exists(committed) and \
                    sha256(open(committed, "rb").read()) == prov["artifacts"][name]["sha256"]
                check(f"committed {name} is exactly what this render produces", same,
                      f"{prov['artifacts'][name]['sha256'][:16]}… ")
            prov_path = os.path.join(a.check_dir, "limited-package.provenance.json")
            if os.path.exists(prov_path):
                committed_prov = json.load(open(prov_path))
                check("committed provenance matches the regenerated provenance",
                      committed_prov == prov)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    failed = [n for n, ok, _ in results if not ok]
    print(f"\nRESULT={'PASS' if not failed else 'FAIL'} checks={len(results)} failed={len(failed)}")
    for n in failed:
        print(f"  failed: {n}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
