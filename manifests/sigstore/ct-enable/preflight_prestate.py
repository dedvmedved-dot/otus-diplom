#!/usr/bin/env python3
"""P8C #327 / #352 - READ-ONLY precondition for the limited Fulcio/CT package.

Classifies the live contour as one of:
    PRE_STATE      live == saved pre-state, forward change not applied
    FORWARD_STATE  live == exactly what the package produces (see job accounting)
    ROLLED_BACK    live == saved pre-state PLUS the preserved CT key secrets
    DRIFT          anything else, with the differing fields listed
    CREATED        (creation stage only) all 12 admitted identities exist and both
                   Jobs prove completion for this run; job evidence is recorded
    ERROR          a required read failed (no cluster access, missing object)

Every cluster call is `kubectl get`. No apply, patch, delete, rollout or exec.
Secrets are never read: only `-o name` existence checks for the two CT Secret
names, because a rollback must prove it did NOT delete the log key.

#352 - offline forward derivation
---------------------------------
The expected forward state is still not retyped: it is derived by applying the
committed `limited-fulcio-patch.json` / `limited-fulcio-config-merge.json` to the
SAVED pre-state objects. What changed after the 02.12.2026 window is that the
derivation now models the defaulting the API server applies on write to the
containers the patch ADDS. The window observed exactly two extra fields per added
init container:

    terminationMessagePath   = "/dev/termination-log"
    terminationMessagePolicy = "File"

and the derivation also fills `imagePullPolicy` (Always only for `:latest`,
otherwise IfNotPresent) and `resources: {}` when the patch does not state them.
Defaults are only FILLED IN when absent; a live non-default value is never
filtered, replaced or accepted, so it still shows up as DRIFT. The model lives in
`default_added_containers()`; its output is printed as `DERIVATION=` lines and
written to the JSON, and the committed window fixture
(`fixtures/fulcio-deployment.forward-window-339.json`) pins the result.

#352 - TTL accounting
---------------------
The 12 admitted identities include two Jobs with `ttlSecondsAfterFinished=3600`
(#339 §4.3). They exist only for an hour, so "12 objects present" cannot be the
forward invariant forever. The architect's decision (docs/p8/350-architect-decision.md)
splits the package:

  * creation stage (`--stage created`): all 12 identities MUST be present and
    each Job MUST prove completion - metadata.uid, Complete=True, completionTime,
    ttlSecondsAfterFinished=3600. The proof is written to `--job-evidence-out`
    together with the run ID. No proof - CREATED=FAIL, rc 20, no evidence written.
  * later reconciliation (`--stage reconcile`): the 10 permanent objects MUST be
    present. Each Job may be absent ONLY after its OWN TTL deadline
    (completionTime + 3600s), and only while the recorded UID+success evidence
    for THIS run is preserved. A surviving Job is checked live against that
    evidence (UID, Complete, completionTime, TTL). A Job lost before its own
    deadline, a missing permanent object, a missing/mismatched evidence record or
    an unconfirmed completion is DRIFT - never a rollback permission.

The clock is the system UTC clock. There is no `--now` override on any
production entry point (#355): an absent Job is legitimate only after its own
deadline in real time. Offline tests inject a clock by importing the module and
replacing `utc_now` in-process.

#352 - exclusivity
------------------
Before this script opens an OUT file or calls kubectl it verifies that the
window lock is held by its own run (`window_lock.verify`). A direct invocation
without the lock refuses with rc 30 and issues zero kubectl calls. The lock
itself is acquired once per run by `window_lock.py run`.

#355 - the lock check is a capability check. The run ID alone is evidence, so
`verify` also requires the random token minted at acquire (`--token-file` or
`$P8C_LOCK_TOKEN`); a process that knows the run ID but not the token is refused
with rc 32 before the first kubectl call and before any OUT write.

Exit codes (stable contract, used by rollback_fulcio_ct.py):
   0  PRE_STATE (or CREATED on the creation stage)
  10  FORWARD_STATE  rollback may proceed
  11  ROLLED_BACK    only reachable after rollback_fulcio_ct.py has run
  20  DRIFT          anything else (including any job-accounting failure)
   1  ERROR          a required read failed
  30  LOCK_NOT_HELD  - no cluster read and no OUT file was touched
"""
import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import window_lock  # noqa: E402

GATE_NAME = "verify-ctlog-get-roots"
WAIT_NAME = "check-ctlog-health"
CT_URL = "http://ctlog.sigstore.svc/sigstorescaffolding"
CT_SECRET_NAMES = ("ctlog-secret", "ctlog-public-key")
NS = "sigstore"
JOB_NAMES = ("sigstore-ctlog-createctconfig", "ctlog-createtree")
JOB_TTL_SECONDS = 3600
JOB_EVIDENCE_SCHEMA = "p8c-job-evidence/1"
# The admitted identity of the CT objects: the exact SET of
# (apiVersion, kind, namespace, name). A delete must be steered by nothing else,
# so the rollback targets exactly these coordinates (#329 remark 2). The set is
# not hand-maintained: build_limited_package.py fails unless it equals the
# identity set of the rendered limited-ct-objects.yaml.
CT_ADMITTED = frozenset({
    ("v1", "ServiceAccount", "sigstore", "sigstore-ctlog-createctconfig"),
    ("v1", "ServiceAccount", "sigstore", "ctlog-createtree"),
    ("v1", "ServiceAccount", "sigstore", "ctlog"),
    ("v1", "ConfigMap", "sigstore", "ctlog-config"),
    ("rbac.authorization.k8s.io/v1", "Role", "sigstore", "ctlog-cm-operator"),
    ("rbac.authorization.k8s.io/v1", "Role", "sigstore", "ctlog-secret-operator"),
    ("rbac.authorization.k8s.io/v1", "RoleBinding", "sigstore", "ctlog-cm-operator"),
    ("rbac.authorization.k8s.io/v1", "RoleBinding", "sigstore", "ctlog-secret-operator"),
    ("v1", "Service", "sigstore", "ctlog"),
    ("apps/v1", "Deployment", "sigstore", "ctlog"),
    ("batch/v1", "Job", "sigstore", "sigstore-ctlog-createctconfig"),
    ("batch/v1", "Job", "sigstore", "ctlog-createtree"),
})
JOB_ADMITTED = frozenset(t for t in CT_ADMITTED if t[1] == "Job")
PERMANENT_ADMITTED = frozenset(t for t in CT_ADMITTED if t[1] != "Job")
# Anchors of the saved pre-state (10-live-rollback-anchors.txt in #324). Any change
# here is drift, regardless of which state the Fulcio deployment is in.
PRE_ANCHORS = {
    "current.json": "7f81cd9e2c1f79e80e569735acd94837ae08c7f01c9540fc8ea8293b2b650c43",
    "v1.fulcio-intermediate.pem": "97ee4ce723b365edb9df6b236da481d8eff4e2ead33207d452d295e2330eb091",
    "v1.fulcio-root.pem": "f38e7fe6c8e11b24300624ba9591a4c3a455bbf600ebf7ebb9f2f5144312068c",
    "v1.manifest.json": "57ecb4c852ead3fb08f1247063cfebc24eab5e7419fd4f2ac9d2448f67cfec31",
    "v1.rekor.pem": "e5b443f022fdb510593a0c18899c42077bee11f0d534170042d366e3d66ca39d",
}
PRE_POD_TEMPLATE_SHA = "a8bbe6526cd4a08b91e59812d018e17b296858dac70450f3df0e1b1d3e271db4"
PRE_CONFIG_SHA = "e39bece171465ad30daaef8850c3ee84858be568da2a53f6bd76388fc8d1a145"


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def template_sha(template):
    return sha256_bytes(json.dumps(template, sort_keys=True, separators=(",", ":")).encode())


def parse_rfc3339(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty timestamp")
    t = text.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    dt = datetime.fromisoformat(t)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def utc_now():
    """The only clock the preflight uses (#355).

    No CLI override exists: the TTL accounting that produces FORWARD_STATE must
    see real time, and the mutating rollback never accepts a clock at all, so a
    stale classification cannot authorise a mutation. Offline tests import this
    module and replace `utc_now` in-process.
    """
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def apply_json_patch(obj, patch):
    """Only the operations this package actually uses, but applied strictly:
    a path that does not exist for `replace` is an error, never a silent skip."""
    out = copy.deepcopy(obj)
    for op in patch:
        node = out
        parts = [p for p in op["path"].split("/")[1:]]
        for p in parts[:-1]:
            node = node[int(p)] if isinstance(node, list) else node[p]
        last = parts[-1]
        if op["op"] == "replace":
            if isinstance(node, list):
                node[int(last)] = copy.deepcopy(op["value"])
            elif last in node:
                node[last] = copy.deepcopy(op["value"])
            else:
                raise SystemExit(f"preflight: replace path not found: {op['path']}")
        elif op["op"] == "add":
            if isinstance(node, list):
                node.insert(int(last), copy.deepcopy(op["value"]))
            else:
                node[last] = copy.deepcopy(op["value"])
        elif op["op"] == "remove":
            if isinstance(node, list):
                node.pop(int(last))
            else:
                node.pop(last, None)
        else:
            raise SystemExit(f"preflight: unsupported op {op['op']}")
    return out


# --------------------------------------------------------------------------- API defaulting
CONTAINER_DEFAULTS = (
    ("terminationMessagePath", "/dev/termination-log"),
    ("terminationMessagePolicy", "File"),
)


def default_image_pull_policy(image):
    """The API server's rule: Always only for the `:latest` tag (or an untagged
    image), IfNotPresent when a digest or any other tag is given."""
    if not isinstance(image, str) or not image:
        return None
    if "@" in image:
        return "IfNotPresent"
    last = image.rsplit("/", 1)[-1]
    tag = last.rsplit(":", 1)[1] if ":" in last else "latest"
    return "Always" if tag == "latest" else "IfNotPresent"


def default_added_containers(spec, added_names):
    """Model the API server's CREATE-time defaulting for containers the patch adds.

    Only fields that are ABSENT are filled: nothing already in the object is
    replaced or removed, so a live non-default value can never be normalised away
    into a match. Returns (new_spec, [human readable defaults applied]).
    """
    out = copy.deepcopy(spec)
    applied = []
    for key in ("initContainers", "containers"):
        for c in out.get(key) or []:
            name = c.get("name")
            if name not in added_names:
                continue
            for field, value in CONTAINER_DEFAULTS:
                if field not in c:
                    c[field] = value
                    applied.append(f"{key}/{name}/{field}={value}")
            policy = default_image_pull_policy(c.get("image"))
            if policy and "imagePullPolicy" not in c:
                c["imagePullPolicy"] = policy
                applied.append(f"{key}/{name}/imagePullPolicy={policy}")
            if "resources" not in c:
                c["resources"] = {}
                applied.append(f"{key}/{name}/resources={{}}")
    return out, applied


class Kubectl:
    def __init__(self, cmd):
        self.cmd = cmd.split()

    def run(self, *args):
        r = subprocess.run(self.cmd + list(args), capture_output=True, text=True, timeout=120)
        return r

    def get_json(self, *args):
        r = self.run("get", *args)
        if r.returncode != 0:
            raise RuntimeError(f"kubectl get {' '.join(args)}: {r.stderr.strip()[:300]}")
        return json.loads(r.stdout)

    def exists(self, kind, name, ns=NS):
        r = self.run("get", kind, name, "-n", ns, "--ignore-not-found", "-o", "name")
        if r.returncode != 0:
            raise RuntimeError(f"kubectl get {kind}/{name}: {r.stderr.strip()[:300]}")
        return r.stdout.strip() != ""


def ct_objects(path):
    return [d for d in yaml.safe_load_all(open(path)) if d]


def fmt_identity(t):
    api, kind, ns, name = t
    return f"{api} {kind} {ns}/{name}"


def ct_identity(path, admitted=CT_ADMITTED):
    """Parse the delete list into the exact identity SET of
    (apiVersion, kind, namespace, name) and compare it with the admitted set.

    No defaulting anywhere: `kubectl delete -f` used to take namespace and
    apiVersion from the document, so a document that only matched on kind/name
    could delete (or fail to delete) an object the guard never checked. Here a
    missing namespace or apiVersion is a refusal, a duplicate identity is a
    refusal, a foreign namespace or a different apiVersion for the same kind/name
    is a refusal, and a missing or extra document is a refusal.

    Returns (docs, identity_set, problems). An empty problems list means the file
    is exactly the admitted set, once each.
    """
    docs = ct_objects(path)
    problems, seen, ident = [], {}, set()
    for idx, d in enumerate(docs, 1):
        meta = d.get("metadata") if isinstance(d.get("metadata"), dict) else {}
        fields = (
            ("apiVersion", d.get("apiVersion")),
            ("kind", d.get("kind")),
            ("metadata.name", meta.get("name")),
            ("metadata.namespace", meta.get("namespace")),
        )
        bad = False
        for field, value in fields:
            if not isinstance(value, str) or not value.strip():
                problems.append(f"document #{idx}: {field} is missing or not a non-empty string "
                                f"- refusing to guess a default")
                bad = True
        if bad:
            continue
        t = (d["apiVersion"], d["kind"], meta["namespace"], meta["name"])
        if t in seen:
            problems.append(f"document #{idx}: duplicate identity {fmt_identity(t)} "
                            f"(already document #{seen[t]}) - the admitted set has no multiplicities")
            continue
        seen[t] = idx
        ident.add(t)
        if d["kind"].lower() == "secret":
            problems.append(f"{fmt_identity(t)}: a Secret is never deleted by this rollback "
                            f"(the log key must survive)")
        if "rekor" in meta["name"].lower() or "trillian" in meta["name"].lower():
            problems.append(f"{fmt_identity(t)}: outside the CT package")
    for t in sorted(admitted - ident):
        problems.append(f"missing from the delete list: {fmt_identity(t)}")
    for t in sorted(ident - admitted):
        same = [a for a in admitted if a[1] == t[1] and a[3] == t[3]]
        if same:
            problems.append(f"rejected {fmt_identity(t)}: {t[1]}/{t[3]} is admitted only as "
                            f"{same[0][0]} in namespace {same[0][2]}; the delete must not be "
                            f"steered by the document")
        else:
            problems.append(f"not in the admitted 12-object set: {fmt_identity(t)}")
    if len(ident) != len(admitted):
        problems.append(f"unique identity count {len(ident)} != {len(admitted)}")
    return docs, ident, problems


def job_summary(job):
    """The only facts TTL accounting may rely on, taken from the live object."""
    status = job.get("status") or {}
    conds = {}
    for c in status.get("conditions") or []:
        if isinstance(c, dict) and c.get("type"):
            conds[c["type"]] = c.get("status")
    return {
        "uid": (job.get("metadata") or {}).get("uid"),
        "complete": conds.get("Complete") == "True",
        "failed": conds.get("Failed") == "True",
        "completion_time": status.get("completionTime"),
        "ttl": (job.get("spec") or {}).get("ttlSecondsAfterFinished"),
    }


class State:
    def __init__(self, deployment, config_cm, anchors_cm, ct_present, secrets_present,
                 jobs=None, defaulted=None):
        self.deployment = deployment
        self.config_cm = config_cm
        self.anchors_cm = anchors_cm
        self.ct_present = ct_present          # every admitted object found: permanent + Jobs
        self.secrets_present = secrets_present
        self.jobs = jobs or {}                # name -> raw Job object (present only)
        self.defaulted = defaulted or []      # derivation: API defaults applied

    @property
    def template(self):
        return self.deployment["spec"]["template"]

    @property
    def pod_spec(self):
        return self.template["spec"]

    @property
    def args(self):
        return self.pod_spec["containers"][0]["args"]

    @property
    def init_names(self):
        return [i["name"] for i in self.pod_spec.get("initContainers") or []]

    @property
    def config_bytes(self):
        return self.config_cm["data"]["config.json"]

    @property
    def permanent_present(self):
        return sorted(f"{k}/{ns}/{n}" for k, n, ns in self.ct_present if k != "job")

    @property
    def jobs_present(self):
        return sorted(n for k, n, _ns in self.ct_present if k == "job")

    def summary(self):
        return {
            "revision": self.deployment["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision"),
            "pod_template_sha256": template_sha(self.template),
            "image": self.pod_spec["containers"][0]["image"],
            "imagePullSecrets": [s.get("name") for s in self.pod_spec.get("imagePullSecrets") or []],
            "args": self.args,
            "initContainers": self.init_names,
            "config_json_sha256": sha256_bytes(self.config_bytes.encode()),
            "oidc_type": list(json.loads(self.config_bytes)["OIDCIssuers"].values())[0].get("Type"),
            "ct_objects_present": sorted(f"{k}/{ns}/{n}" for k, n, ns in self.ct_present),
            "ct_permanent_present": self.permanent_present,
            "ct_jobs_present": self.jobs_present,
            "ct_jobs": {name: job_summary(j) for name, j in sorted(self.jobs.items())},
            "ct_secrets_present": sorted(self.secrets_present),
            "anchors": {k: sha256_bytes(v.encode()) for k, v in sorted(self.anchors_cm["data"].items())},
            "derivation_defaults": list(self.defaulted),
        }


def read_live(kb, ct_paths):
    dep = kb.get_json("deployment", "fulcio", "-n", NS, "-o", "json")
    cfg = kb.get_json("configmap", "fulcio-config", "-n", NS, "-o", "json")
    anchors = kb.get_json("configmap", "trust-anchors", "-n", NS, "-o", "json")
    _docs, ident, problems = ct_identity(ct_paths)
    if problems:
        raise RuntimeError("the CT object file is not the admitted identity set: "
                           + "; ".join(problems[:3])
                           + ("" if len(problems) <= 3 else f" (+{len(problems) - 3} more)"))
    present, jobs = [], {}
    for _api, kind, ns, name in sorted(ident):
        if not kb.exists(kind.lower(), name, ns):
            continue
        present.append((kind.lower(), name, ns))
        if kind == "Job":
            jobs[name] = kb.get_json("job", name, "-n", ns, "-o", "json")
    secrets_present = [s for s in CT_SECRET_NAMES if kb.exists("secret", s)]
    return State(dep, cfg, anchors, present, secrets_present, jobs=jobs)


def load_saved(pre_dir):
    dep = json.load(open(os.path.join(pre_dir, "fulcio-deployment.json")))
    cfg = json.load(open(os.path.join(pre_dir, "fulcio-config-cm.json")))
    anchors = json.load(open(os.path.join(pre_dir, "trust-anchors-cm.json")))
    return State(dep, cfg, anchors, [], [])


def expected_forward(saved, package_dir):
    patch = json.load(open(os.path.join(package_dir, "limited-fulcio-patch.json")))
    merge = json.load(open(os.path.join(package_dir, "limited-fulcio-config-merge.json")))
    dep = apply_json_patch(saved.deployment, patch)
    saved_names = {c.get("name") for key in ("containers", "initContainers")
                   for c in (saved.pod_spec.get(key) or [])}
    spec = dep["spec"]["template"]["spec"]
    added = {c.get("name") for key in ("containers", "initContainers")
             for c in (spec.get(key) or [])} - saved_names
    dep["spec"]["template"]["spec"], defaulted = default_added_containers(spec, added)
    cfg = copy.deepcopy(saved.config_cm)
    cfg.setdefault("data", {}).update(merge["data"])
    _docs, ident, problems = ct_identity(os.path.join(package_dir, "limited-ct-objects.yaml"))
    if problems:
        raise SystemExit("expected_forward: the package's CT object file is not the admitted "
                         "identity set: " + "; ".join(problems[:3]))
    names = [(kind.lower(), name, ns) for _api, kind, ns, name in sorted(ident) if kind != "Job"]
    return State(dep, cfg, copy.deepcopy(saved.anchors_cm), names, list(CT_SECRET_NAMES),
                 defaulted=defaulted)


def load_job_evidence(path):
    """Load the creation-stage proof. Any structural problem is a hard error: the
    accounting never invents a UID or a completion time."""
    d = json.load(open(path))
    if not isinstance(d, dict) or d.get("schema") != JOB_EVIDENCE_SCHEMA:
        raise RuntimeError(f"{path} is not a {JOB_EVIDENCE_SCHEMA} document")
    if not isinstance(d.get("run_id"), str) or not d["run_id"].strip():
        raise RuntimeError(f"{path}: run_id is missing or empty")
    if not isinstance(d.get("jobs"), dict):
        raise RuntimeError(f"{path}: jobs is not an object")
    return d


def job_diffs(name, expected, live, problems):
    return {"source": "jobs", "field": name, "expected": expected, "live": live,
            "problems": list(problems)}


def job_accounting(evidence, live, run_id, now):
    """Return (problems, diffs). Empty problems == every Job is accounted for.

    Rules (docs/p8/350-architect-decision.md):
      * evidence for THIS run is required, with UID and success per Job;
      * a surviving Job must match that evidence live: same UID, Complete=True,
        same completionTime, TTL 3600;
      * an absent Job is legitimate only after ITS OWN TTL deadline
        (completionTime + TTL) - earlier loss is DRIFT;
      * a missing evidence record, Complete!=True or TTL!=3600 is DRIFT;
      * absence is never a rollback permission by itself.
    """
    problems, diffs = [], []
    headline = []
    ev_jobs = (evidence or {}).get("jobs") if isinstance(evidence, dict) else {}
    ev_jobs = ev_jobs or {}
    if evidence is None:
        headline.append("no job completion evidence was supplied: completion of both Jobs "
                        "is unconfirmed for this run")
    elif evidence.get("run_id") != run_id:
        headline.append(f"job evidence was recorded for run {evidence.get('run_id')!r}, "
                        f"not for this run {run_id!r}")
    problems.extend(headline)
    if headline:
        diffs.append({"source": "jobs", "field": "evidence", "expected": f"run {run_id}",
                      "live": "no evidence" if evidence is None else f"run {evidence.get('run_id')!r}",
                      "problems": list(headline)})
    for name in JOB_NAMES:
        ev = ev_jobs.get(name)
        live_job = live.jobs.get(name)
        live_info = job_summary(live_job) if live_job is not None else "absent"
        local = []
        if not isinstance(ev, dict):
            local.append(f"{name}: no completion evidence recorded for this run - "
                         f"absence after a TTL or a surviving Job alone is not proof")
        else:
            uid = ev.get("uid")
            ttl = ev.get("ttl_seconds_after_finished")
            completion = ev.get("completion_time")
            if ev.get("complete") is not True:
                local.append(f"{name}: evidence does not confirm success (complete={ev.get('complete')!r})")
            if not isinstance(uid, str) or not uid.strip():
                local.append(f"{name}: evidence has no metadata.uid")
            if ttl != JOB_TTL_SECONDS:
                local.append(f"{name}: evidence TTL {ttl!r} != {JOB_TTL_SECONDS}")
            try:
                comp_dt = parse_rfc3339(completion)
            except ValueError as e:
                comp_dt = None
                local.append(f"{name}: evidence completion_time is unusable ({e})")
            if live_job is not None:
                if live_info["uid"] != uid:
                    local.append(f"{name}: live UID {live_info['uid']!r} != recorded UID {uid!r}")
                if not live_info["complete"]:
                    local.append(f"{name}: surviving Job is not Complete (conditions say otherwise)")
                if live_info["failed"]:
                    local.append(f"{name}: surviving Job is Failed")
                if live_info["ttl"] != JOB_TTL_SECONDS:
                    local.append(f"{name}: live ttlSecondsAfterFinished {live_info['ttl']!r} "
                                 f"!= {JOB_TTL_SECONDS}")
                if not live_info["completion_time"]:
                    local.append(f"{name}: surviving Job has no status.completionTime")
                elif comp_dt is not None:
                    try:
                        if parse_rfc3339(live_info["completion_time"]) != comp_dt:
                            local.append(f"{name}: live completionTime {live_info['completion_time']} "
                                         f"!= recorded {completion}")
                    except ValueError:
                        local.append(f"{name}: live completionTime is not RFC3339: "
                                     f"{live_info['completion_time']!r}")
            else:
                if comp_dt is not None and ttl == JOB_TTL_SECONDS:
                    deadline = comp_dt + timedelta(seconds=ttl)
                    if now < deadline:
                        local.append(f"{name}: Job disappeared at {iso(now)}, before its own TTL "
                                     f"deadline {iso(deadline)} - early loss, not an expiry")
        if local:
            problems.extend(local)
            diffs.append(job_diffs(name, ev if ev is not None else "no evidence", live_info, local))
    return problems, diffs


def created_accounting(live, run_id, now):
    """Creation stage: 12/12 identities, both Jobs proven complete, TTL recorded.

    Returns (problems, diffs, evidence_or_None). Evidence is produced only when
    there is nothing to complain about - a partial proof is never written.
    """
    problems, diffs = [], []
    present = {(kind, name, ns) for kind, name, ns in live.ct_present}
    for api, kind, ns, name in sorted(CT_ADMITTED):
        if (kind.lower(), name, ns) not in present:
            msg = f"{fmt_identity((api, kind, ns, name))}: missing at the creation stage"
            problems.append(msg)
            diffs.append({"source": "created", "field": f"{kind}/{ns}/{name}",
                          "expected": "present", "live": "missing", "problems": [msg]})
    jobs = {}
    for name in JOB_NAMES:
        job = live.jobs.get(name)
        if job is None:
            continue  # already reported as a missing identity
        info = job_summary(job)
        local = []
        if not info["uid"]:
            local.append(f"{name}: no metadata.uid - the completion cannot be bound to this run")
        if not info["complete"]:
            local.append(f"{name}: Complete condition is not True")
        if info["failed"]:
            local.append(f"{name}: Job is Failed")
        if info["ttl"] != JOB_TTL_SECONDS:
            local.append(f"{name}: ttlSecondsAfterFinished {info['ttl']!r} != {JOB_TTL_SECONDS} "
                         f"(the decision keeps TTL 3600)")
        try:
            parse_rfc3339(info["completion_time"])
        except ValueError:
            local.append(f"{name}: status.completionTime is missing or not RFC3339: "
                         f"{info['completion_time']!r}")
        if local:
            problems.extend(local)
            diffs.append(job_diffs(name, "Complete=True uid/completionTime/ttl=3600", info, local))
        else:
            jobs[name] = {"uid": info["uid"], "complete": True,
                          "completion_time": info["completion_time"],
                          "ttl_seconds_after_finished": info["ttl"]}
    for s in CT_SECRET_NAMES:
        if s not in live.secrets_present:
            msg = f"Secret/{s}: missing - the createctconfig Job's product is not there"
            problems.append(msg)
            diffs.append({"source": "created", "field": f"Secret/{s}", "expected": "present",
                          "live": "missing", "problems": [msg]})
    evidence = None if problems else {
        "schema": JOB_EVIDENCE_SCHEMA,
        "run_id": run_id,
        "recorded_utc": iso(now),
        "jobs": jobs,
    }
    return problems, diffs, evidence


def compare(saved, expected, live, package_dir=None, job_evidence=None, run_id=None, now=None):
    """Return (state, diffs). state is PRE_STATE / FORWARD_STATE / ROLLED_BACK / DRIFT.

    Job accounting is part of FORWARD_STATE: the 10 permanent objects must be
    present and both Jobs must be proven for this run (live or post-TTL evidence).
    """
    pre = saved.summary()
    fwd = expected.summary()
    got = live.summary()
    now = now or datetime.now(timezone.utc)

    def diff_against(target):
        out = []
        for key in ("pod_template_sha256", "image", "imagePullSecrets", "args",
                    "initContainers", "config_json_sha256", "oidc_type",
                    "ct_permanent_present", "anchors"):
            if got[key] != target[key]:
                out.append((key, target[key], got[key]))
        return out

    pre_diff = diff_against(pre)
    fwd_diff = diff_against(fwd)
    # the saved snapshot itself must still be the documented one
    if pre["pod_template_sha256"] != PRE_POD_TEMPLATE_SHA:
        raise SystemExit(f"preflight: saved deployment template sha {pre['pod_template_sha256']} "
                         f"!= documented {PRE_POD_TEMPLATE_SHA}: the saved object is not the pre-state")
    if pre["config_json_sha256"] != PRE_CONFIG_SHA:
        raise SystemExit(f"preflight: saved config.json sha {pre['config_json_sha256']} "
                         f"!= documented {PRE_CONFIG_SHA}")
    if pre["anchors"] != PRE_ANCHORS:
        raise SystemExit("preflight: saved trust-anchors do not match the documented pre-state anchors")

    if not pre_diff and not got["ct_objects_present"] and not got["ct_secrets_present"]:
        return "PRE_STATE", []
    if not pre_diff and not got["ct_objects_present"] and sorted(got["ct_secrets_present"]) == sorted(CT_SECRET_NAMES):
        return "ROLLED_BACK", []

    job_problems = []
    job_diffs = []
    if got["ct_permanent_present"] or got["ct_jobs_present"] or not fwd_diff:
        job_problems, job_diffs = job_accounting(job_evidence, live, run_id, now)
    if not fwd_diff and not job_problems:
        return "FORWARD_STATE", []
    diffs = [{"source": "vs_pre", "field": f, "expected": e, "live": g} for f, e, g in pre_diff]
    diffs += [{"source": "vs_forward", "field": f, "expected": e, "live": g} for f, e, g in fwd_diff]
    diffs += job_diffs
    return "DRIFT", diffs


def write_json_atomic(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pre-dir", required=True, help="dir with saved fulcio-deployment.json, fulcio-config-cm.json, trust-anchors-cm.json")
    ap.add_argument("--package-dir", required=True, help="dir with the derived limited-* artifacts")
    ap.add_argument("--kubectl", default="kubectl", help="kubectl command prefix (overridden by the offline test)")
    ap.add_argument("--stage", default="reconcile", choices=["created", "reconcile"],
                    help="created = all 12 identities + completion proof are required and recorded; "
                         "reconcile = 10 permanent objects + per-Job TTL accounting")
    ap.add_argument("--lock-dir", required=True,
                    help="window lock directory; this run must hold the lock before any kubectl call or OUT write")
    ap.add_argument("--run-id", required=True, help="run ID recorded in the window lock and the job evidence")
    ap.add_argument("--job-evidence", help="creation-stage job evidence (required to reach FORWARD_STATE)")
    ap.add_argument("--job-evidence-out", help="creation stage: write the UID/completion/TTL proof here")
    ap.add_argument("--token-file",
                    help="ownership capability written by `window_lock.py acquire` "
                         "(default: $P8C_LOCK_TOKEN)")
    ap.add_argument("--expect", default="auto",
                    choices=["auto", "pre", "forward", "rolled_back", "created"],
                    help="require a specific state (auto = report only)")
    ap.add_argument("--json-out", help="write the summary + verdict as JSON here")
    a = ap.parse_args()

    # ---- 0. exclusivity, before the first kubectl call and before any OUT write
    try:
        token = window_lock.resolve_token(a.token_file)
        lock = window_lock.verify(a.lock_dir, a.run_id, token)
    except window_lock.LockError as e:
        print(f"PREFLIGHT=LOCK_NOT_HELD rc={e.code} {e}")
        return e.code
    print(f"# lock: run {lock['run_id']} owner {lock['owner']} since {lock['utc_acquired']}")

    if a.stage == "created" and not a.job_evidence_out:
        print("PREFLIGHT=ERROR  --stage created needs --job-evidence-out")
        return 1
    now = utc_now()

    kb = Kubectl(a.kubectl)
    try:
        saved = load_saved(a.pre_dir)
        expected = expected_forward(saved, a.package_dir)
        live = read_live(kb, os.path.join(a.package_dir, "limited-ct-objects.yaml"))
        evidence = load_job_evidence(a.job_evidence) if a.job_evidence else None
    except Exception as e:  # noqa: BLE001 - any failed read is a hard error, never a guess
        print(f"PREFLIGHT=ERROR  {e}")
        return 1

    print(f"# preflight (read-only) — live vs saved pre-state {a.pre_dir}")
    print(f"# stage {a.stage}, run {a.run_id}, clock {iso(now)}")
    for k, v in live.summary().items():
        print(f"live.{k:22s}: {v}")
    for d in expected.defaulted:
        print(f"DERIVATION: API default applied to added container: {d}")
    print()

    if a.stage == "created":
        problems, diffs, job_evidence = created_accounting(live, a.run_id, now)
        for p in problems:
            print(f"JOB-ACCOUNTING: {p}")
        if problems:
            print(f"JOB-STATE=DRIFT  problems={len(problems)}  (no evidence written; "
                  f"creation is not forward)")
            if a.expect == "created":
                print("EXPECT=created violated (state=DRIFT)")
            return 20
        write_json_atomic(a.job_evidence_out, job_evidence)
        print(f"CREATED=12/12 identities, both Jobs complete for run {a.run_id}")
        print(f"EVIDENCE={os.path.abspath(a.job_evidence_out)}")
        print(f"EVIDENCE_SHA256={sha256_bytes(open(a.job_evidence_out, 'rb').read())}")
        print("JOB-STATE=CREATED")
        if a.json_out:
            write_json_atomic(a.json_out, {"state": "CREATED", "stage": a.stage, "run_id": a.run_id,
                                           "diffs": [], "live": live.summary(),
                                           "job_evidence": job_evidence})
        return 0

    state, diffs = compare(saved, expected, live, a.package_dir, job_evidence=evidence,
                           run_id=a.run_id, now=now)
    for d in diffs:
        print(f"DIFF[{d['source']}] {d['field']}")
        print(f"  expected: {json.dumps(d['expected'], ensure_ascii=False)}")
        print(f"  live    : {json.dumps(d['live'], ensure_ascii=False)}")
        for p in d.get("problems", []):
            print(f"  problem : {p}")
    print()
    print(f"PREFLIGHT={state}")
    if a.json_out:
        write_json_atomic(a.json_out, {"state": state, "stage": a.stage, "run_id": a.run_id,
                                       "diffs": diffs, "live": live.summary(),
                                       "derivation": expected.defaulted})

    rc = {"PRE_STATE": 0, "FORWARD_STATE": 10, "ROLLED_BACK": 11, "DRIFT": 20}[state]
    if a.expect in ("pre", "forward", "rolled_back"):
        want = {"pre": "PRE_STATE", "forward": "FORWARD_STATE", "rolled_back": "ROLLED_BACK"}[a.expect]
        if state != want:
            print(f"EXPECT={a.expect} violated (state={state})")
            return 20 if state == "DRIFT" else 2
    return rc


if __name__ == "__main__":
    sys.exit(main())
