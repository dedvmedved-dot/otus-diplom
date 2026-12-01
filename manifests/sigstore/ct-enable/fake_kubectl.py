#!/usr/bin/env python3
"""P8C #327 - offline `kubectl` double used ONLY by test_package_327.py.

It exists so the executable rollback and the read-only preflight can be tested
end to end without a cluster: every mutation lands in a JSON "store" file instead
of the API server. It implements exactly the verbs those two scripts use, and
nothing else - an unknown verb is a hard error, so a test can never pass because a
call was silently ignored.

Store layout (JSON):
  {"objects": {"<kind>/<namespace>/<name>": {...}},
   "deleted": [{"kind":..., "name":..., "namespace":...}]}

Supported:
  get <kind> <name> -n <ns> --ignore-not-found -o name|json
  patch <kind> <name> -n <ns> --type json|merge -p <json>
  delete <kind>/<name> -n <ns> [--ignore-not-found]
  delete -f <file> [--ignore-not-found]
  rollout status deployment/<name> -n <ns> [--timeout=Ns]

Environment:
  FAKE_CLUSTER   path to the store file (required)
  FAKE_ROLLOUT_FAIL=1  make `rollout status` fail, to prove the fail-closed order
  FAKE_CALL_LOG  path to a file; every invocation appends its argv, so a test can
                 prove that a refused guard issued no delete/patch at all
"""
import copy
import json
import os
import sys

import yaml


def die(msg, rc=1):
    print(msg, file=sys.stderr)
    sys.exit(rc)


def load():
    path = os.environ.get("FAKE_CLUSTER")
    if not path:
        die("fake_kubectl: FAKE_CLUSTER is not set")
    if not os.path.exists(path):
        die(f"fake_kubectl: store {path} does not exist")
    return path, json.load(open(path))


def call_log(argv):
    path = os.environ.get("FAKE_CALL_LOG")
    if path:
        with open(path, "a") as f:
            f.write(" ".join(argv) + "\n")


def save(path, store):
    tmp = path + ".tmp"
    json.dump(store, open(tmp, "w"), indent=1, sort_keys=True)
    os.replace(tmp, path)


def key(kind, ns, name):
    return f"{kind.lower()}/{ns}/{name}"


def merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


def apply_patch(obj, ops):
    for op in ops:
        node = obj
        parts = op["path"].split("/")[1:]
        for p in parts[:-1]:
            node = node[int(p)] if isinstance(node, list) else node[p]
        last = parts[-1]
        if op["op"] == "replace":
            if isinstance(node, list):
                node[int(last)] = copy.deepcopy(op["value"])
            elif last in node:
                node[last] = copy.deepcopy(op["value"])
            else:
                die(f"fake_kubectl: replace of missing path {op['path']}")
        elif op["op"] == "add":
            if isinstance(node, list):
                node.insert(int(last), copy.deepcopy(op["value"]))
            else:
                node[last] = copy.deepcopy(op["value"])
        elif op["op"] == "remove":
            if isinstance(node, list):
                node.pop(int(last))
            elif last in node:
                node.pop(last)
            else:
                die(f"fake_kubectl: remove of missing path {op['path']}")
        else:
            die(f"fake_kubectl: unsupported op {op['op']}")
    return obj


def opt(argv, flag, default=None):
    if flag in argv:
        i = argv.index(flag)
        return argv[i + 1] if i + 1 < len(argv) else default
    return default


def main(argv):
    if not argv:
        die("fake_kubectl: no verb")
    call_log(argv)
    path, store = load()
    verb = argv[0]
    ns = opt(argv, "-n", "sigstore")

    if verb == "get":
        rest = [a for a in argv[1:] if not a.startswith("-") and a not in (ns,)]
        kind = rest[0]
        name = rest[1] if len(rest) > 1 else None
        out = opt(argv, "-o", "")
        ignore_missing = "--ignore-not-found" in argv
        if name is None:
            items = [o for k, o in store["objects"].items() if k.startswith(f"{kind.lower()}/{ns}/")]
            print(json.dumps({"apiVersion": "v1", "kind": "List", "items": items}))
            return 0
        k = key(kind, ns, name)
        if k not in store["objects"]:
            if ignore_missing:
                return 0
            die(f'Error from server (NotFound): {kind} "{name}" not found', 1)
        obj = store["objects"][k]
        if out == "name":
            print(f"{kind.lower()}/{name}")
        else:
            print(json.dumps(obj, indent=1, sort_keys=True))
        return 0

    if verb == "patch":
        rest = [a for a in argv[1:] if not a.startswith("-") and a not in (ns,)]
        kind, name = rest[0], rest[1]
        k = key(kind, ns, name)
        if k not in store["objects"]:
            die(f'Error from server (NotFound): {kind} "{name}" not found', 1)
        ptype = opt(argv, "--type", "strategic")
        payload = json.loads(opt(argv, "-p"))
        obj = store["objects"][k]
        if ptype == "json":
            apply_patch(obj, payload)
        elif ptype == "merge":
            merge(obj, payload)
        else:
            die(f"fake_kubectl: unsupported patch type {ptype}")
        if kind.lower() == "deployment":
            ann = obj.setdefault("metadata", {}).setdefault("annotations", {})
            ann["deployment.kubernetes.io/revision"] = str(int(ann.get("deployment.kubernetes.io/revision", "1")) + 1)
        save(path, store)
        print(f"{kind.lower()}/{name} patched ({ptype})")
        return 0

    if verb == "delete":
        f = opt(argv, "-f")
        if f:
            for d in yaml.safe_load_all(open(f)):
                if not d:
                    continue
                kind = d["kind"]
                name = d["metadata"]["name"]
                o_ns = d["metadata"].get("namespace", ns)
                k = key(kind, o_ns, name)
                if k in store["objects"]:
                    store["objects"].pop(k)
                    store.setdefault("deleted", []).append({"kind": kind, "name": name, "namespace": o_ns})
                    print(f'{kind.lower()}/{name} deleted (fake cluster, key {k})')
                else:
                    print(f'{kind.lower()}/{name} not found (fake cluster)')
            save(path, store)
            return 0
        # explicit coordinates: delete <Kind>/<name> -n <ns>
        target = [a for a in argv[1:] if not a.startswith("-") and a not in (ns,)]
        if not target or "/" not in target[0]:
            die("fake_kubectl: delete needs -f <file> or <Kind>/<name>")
        kind, name = target[0].split("/", 1)
        k = key(kind, ns, name)
        if k in store["objects"]:
            store["objects"].pop(k)
            store.setdefault("deleted", []).append({"kind": kind, "name": name, "namespace": ns})
            print(f"{kind.lower()}/{name} deleted (fake cluster, key {k})")
        elif "--ignore-not-found" in argv:
            print(f'{kind.lower()}/{name} not found (fake cluster, --ignore-not-found)')
        else:
            die(f'Error from server (NotFound): {kind.lower()}s "{name}" not found', 1)
        save(path, store)
        return 0

    if verb == "rollout":
        if os.environ.get("FAKE_ROLLOUT_FAIL") == "1":
            print("error: deployment \"fulcio\" exceeded its progress deadline", file=sys.stderr)
            return 1
        print('deployment "fulcio" successfully rolled out')
        return 0

    die(f"fake_kubectl: verb {verb!r} is not implemented - refusing to guess")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))