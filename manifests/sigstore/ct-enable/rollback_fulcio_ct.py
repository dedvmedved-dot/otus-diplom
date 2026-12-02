#!/usr/bin/env python3
"""P8C #327 - EXECUTABLE rollback of the limited Fulcio/CT package back to the
saved pre-state. Not run in #327: the package is prepared for a separate sign-off.

What it restores, and from where (nothing is retyped by hand):
  * Deployment/fulcio args        <- saved fulcio-deployment.json (containers[0].args)
  * Deployment/fulcio initContainers
                                  <- removed (the saved pre-state has none)
  * ConfigMap/fulcio-config       <- saved fulcio-config-cm.json (data.config.json bytes)
  * CT workload/RBAC/ConfigMap    <- deleted from limited-ct-objects.yaml
  * Secret ctlog-secret / ctlog-public-key and the Trillian tree
                                  <- NEVER deleted. The log key is what lets already
                                     issued SCTs stay verifiable; the tree is public
                                     history. Deleting either is a separate owner
                                     decision, not a rollback.
  * Deployment image, imagePullSecrets, Rekor, trust-anchors, Trillian
                                  <- never touched; verified unchanged afterwards.

Safety properties, in the order the script enforces them:
  1. PRECONDITION ON DRIFT - the read-only preflight must classify the live contour
     as exactly FORWARD_STATE. PRE_STATE (nothing to roll back), ROLLED_BACK (already
     rolled back) and DRIFT (someone else changed something) all abort before the
     first mutation.
  2. NO MASKED FAILURES - every kubectl call is checked; a failed step stops the
     script and leaves the contour in a state that is still fail-closed (Fulcio is
     rolled back FIRST, so a later failure cannot leave Fulcio pointing at a CT that
     was just removed).
  3. DELETE LIST IS GUARDED BY IDENTITY, NOT BY COUNT (#329 remark 2) - the object
     file must contain EXACTLY the 12 admitted (apiVersion, kind, namespace, name)
     tuples, once each. A duplicate document, a foreign namespace, a different
     apiVersion for an admitted kind/name, a missing document and an extra one are
     all refusals. The delete then issues those coordinates explicitly
     (`kubectl delete <Kind>/<name> -n <namespace>`), so namespace and apiVersion
     are never taken from a document at delete time - the action can only target
     what the guard admitted. A Secret, a Trillian/Rekor object or anything else
     outside the admitted set cannot pass the set comparison in the first place.
  4. POST-CONDITIONS - pod-template sha256, args, initContainers, config.json sha256,
     image, pull secrets, anchors and object absence are re-verified; the preserved
     key secrets are re-verified as PRESENT.

Usage:
  preflight only          : rollback_fulcio_ct.py --package-dir DIR --pre-dir DIR \
                                --lock-dir DIR --run-id RUN
  show the plan           : add --dry-run
  actually roll back      : add --apply          (needs the admission window)
Options: --kubectl "CMD" (default kubectl), --timeout 300, --evidence FILE,
         --job-evidence FILE (creation-stage proof, required before --apply can
         classify a contour whose Jobs have already expired), --token-file FILE
         (the ownership capability minted by `window_lock.py acquire`; default
         $P8C_LOCK_TOKEN).

#352: before the guard, any kubectl call or the --evidence write, the script
verifies that the window lock is held by its own --run-id. Without the lock it
exits 30 and touches neither the cluster nor any OUT file. The drift
precondition now includes TTL-aware job accounting: an expired Job without
recorded UID+success for this run is DRIFT, not a rollback permission.

#355: two hardening rules. (1) The lock check is a capability check, not a run
ID match: the random token minted at acquire must be presented, otherwise the
script exits 32 before the guard and before the first kubectl call, even when
the run ID in the lock is exactly ours. (2) There is NO clock override on this
mutating entry point: the deadline check that authorises --apply always uses the
machine's real UTC. A `--now` flag is rejected by argparse (rc 2), so a post-TTL
contour cannot be manufactured through the production interface; the offline
test injects its clock in-process instead.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import preflight_prestate as pf  # noqa: E402

# The reference identity set lives in preflight_prestate (pf.CT_ADMITTED) so the
# read-only preflight and the mutating rollback can never drift apart, and
# build_limited_package.py proves it equals the render.
ALLOWED_CT = pf.CT_ADMITTED

# Delete order for the explicit `kubectl delete <Kind>/<name> -n <ns>` calls:
# workload first (it stops any further reconcile of the ConfigMap it owns), then
# the Service, then configuration, then RBAC, then the identities.
DELETE_ORDER = ("Job", "Deployment", "Service", "ConfigMap", "RoleBinding", "Role", "ServiceAccount")


def log(msg):
    print(msg, flush=True)


def utc_now():
    """The only clock this mutating entry point uses (#355).

    There is deliberately no CLI override: the TTL/deadline check that gates
    --apply must run on the machine's real UTC, so an operator or a copied
    runbook line cannot tell the rollback that an absent Job's deadline has
    already passed. The offline test injects a clock by importing this module and
    replacing `utc_now` in-process (test_package_327.py, `--clock` wrapper).
    """
    return datetime.now(timezone.utc)


def run_checked(cmd, what, timeout=180):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    ok = r.returncode == 0
    log(f"$ {' '.join(cmd)}")
    if r.stdout.strip():
        log("  " + r.stdout.strip().replace("\n", "\n  "))
    if r.stderr.strip():
        log("  stderr: " + r.stderr.strip().replace("\n", "\n  "))
    if not ok:
        log(f"!! FAILED ({r.returncode}): {what} - aborting, no further step is attempted")
    return ok


def guard_delete_list(path):
    """Return (docs, identity_set, problems) for the delete list.

    The guard is an exact set comparison against pf.CT_ADMITTED: 12 unique
    (apiVersion, kind, namespace, name) tuples, no more and no less. kind+name and
    a document count were not enough - `kubectl delete -f` resolved namespace and
    apiVersion from the document itself (#329 remark 2).
    """
    return pf.ct_identity(path)


def delete_order_key(t):
    api, kind, ns, name = t
    rank = DELETE_ORDER.index(kind) if kind in DELETE_ORDER else len(DELETE_ORDER)
    return (rank, api, kind, ns, name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--package-dir", required=True)
    ap.add_argument("--pre-dir", required=True)
    ap.add_argument("--kubectl", default="kubectl")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--evidence", help="append the transcript to this file")
    ap.add_argument("--lock-dir", required=True,
                    help="window lock directory; this run must hold the lock before the guard, "
                         "the first kubectl call and every OUT write")
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--job-evidence", help="creation-stage job proof (UID/completion/TTL for this run)")
    ap.add_argument("--token-file",
                    help="ownership capability written by `window_lock.py acquire` "
                         "(default: $P8C_LOCK_TOKEN). Required: a matching run ID alone is not ownership")
    a = ap.parse_args()

    # ---- -1. exclusivity: no lock, no capability, no cluster, no OUT
    try:
        token = pf.window_lock.resolve_token(a.token_file)
        lock = pf.window_lock.verify(a.lock_dir, a.run_id, token)
    except pf.window_lock.LockError as e:
        print(f"ROLLBACK=LOCK_NOT_HELD rc={e.code} {e}")
        return e.code
    print(f"# lock: run {lock['run_id']} owner {lock['owner']} instance {lock['instance']} "
          f"since {lock['utc_acquired']}")

    now = utc_now()
    job_evidence = None
    if a.job_evidence:
        try:
            job_evidence = pf.load_job_evidence(a.job_evidence)
        except Exception as e:  # noqa: BLE001 - unusable evidence is a hard stop
            print(f"ROLLBACK=ERROR  job evidence: {e}")
            return 1

    out = []

    def emit(line):
        out.append(line)
        log(line)

    ct_path = os.path.join(a.package_dir, "limited-ct-objects.yaml")

    emit("# rollback plan - limited Fulcio/CT package (#327), prepared, NOT executed in #327")
    emit(f"# package : {os.path.abspath(a.package_dir)}")
    emit(f"# pre-state: {os.path.abspath(a.pre_dir)}")
    emit(f"# mode    : {'APPLY' if a.apply else 'DRY-RUN (no mutation)'}")
    emit(f"# clock   : {pf.iso(now)} (system UTC; this entry point accepts no clock override)")

    # ---- 0. static guard on the delete list, before anything else is even read
    objs, ident, problems = guard_delete_list(ct_path)
    for p in problems:
        emit(f"GUARD FAIL: {p}")
    if problems:
        emit(f"ROLLBACK=REFUSED  (delete list is not the admitted identity set: "
             f"{len(problems)} problem(s), nothing was mutated)")
        _write(a.evidence, out)
        return 2
    emit(f"GUARD OK: exactly {len(ident)} unique (apiVersion, kind, namespace, name) tuples "
         f"== the admitted set, no duplicates, no foreign namespace")
    for t in sorted(ident, key=delete_order_key):
        emit(f"    delete {t[1]}/{t[3]} -n {t[2]}   ({t[0]})")

    kcmd = a.kubectl.split()
    kb = pf.Kubectl(a.kubectl)
    saved = pf.load_saved(a.pre_dir)
    expected = pf.expected_forward(saved, a.package_dir)

    # ---- 1. precondition on drift (read-only)
    try:
        live = pf.read_live(kb, ct_path)
    except Exception as e:  # noqa: BLE001
        emit(f"PRECHECK FAIL: cannot read the live contour: {e}")
        return 1
    state, diffs = pf.compare(saved, expected, live, a.package_dir,
                              job_evidence=job_evidence, run_id=a.run_id, now=now)
    emit(f"PRECHECK: live state = {state}")
    for d in diffs:
        emit(f"  DIFF[{d['source']}] {d['field']} expected={json.dumps(d['expected'], ensure_ascii=False)} live={json.dumps(d['live'], ensure_ascii=False)}")
        for p in d.get("problems", []):
            emit(f"    problem: {p}")
    if state != "FORWARD_STATE":
        emit(f"ROLLBACK=BLOCKED  precondition requires FORWARD_STATE, got {state} - nothing was changed")
        return 3
    emit(f"PRECHECK OK: pod-template {live.summary()['pod_template_sha256']} matches the package's forward state")

    # ---- what would be restored (explicit, from the saved objects)
    saved_args = saved.args
    saved_cfg = saved.config_bytes
    emit("")
    emit("restore Deployment/fulcio args  <- saved fulcio-deployment.json:")
    for x in saved_args:
        emit(f"    {x}")
    emit("remove  /spec/template/spec/initContainers (saved pre-state has none)")
    emit(f"restore ConfigMap/fulcio-config data.config.json <- saved bytes sha256 {pf.sha256_bytes(saved_cfg.encode())}")
    emit(f"delete  the {len(ident)} CT objects listed above, by explicit kind/name/namespace")
    emit(f"keep    Secret {', '.join(pf.CT_SECRET_NAMES)} and every Trillian object (never deleted)")

    if not a.apply:
        emit("")
        emit("ROLLBACK=DRY_RUN  (no mutation; re-run with --apply inside an admitted window)")
        _write(a.evidence, out)
        return 0

    # ---- 2. mutation: config first, deployment second (the restart picks up the config)
    # the restore payload is built from the SAVED object at run time; it is written to a
    # temp file, never into the package or the evidence dir (they must stay read-only).
    import tempfile
    tmpdir = tempfile.mkdtemp(prefix="p8c327-rollback-")
    saved_cfg_file = os.path.join(tmpdir, "fulcio-config-rollback-merge.json")
    json.dump({"data": {"config.json": saved_cfg}}, open(saved_cfg_file, "w"), ensure_ascii=False)

    if not run_checked(kcmd + ["patch", "configmap", "fulcio-config", "-n", pf.NS,
                        "--type", "merge", "-p", open(saved_cfg_file).read()],
                       "restore fulcio-config"):
        emit("ROLLBACK=FAILED at config restore; Deployment untouched")
        _write(a.evidence, out)
        return 4

    patch = [
        {"op": "replace", "path": "/spec/template/spec/containers/0/args", "value": saved_args},
        {"op": "remove", "path": "/spec/template/spec/initContainers"},
    ]
    if not run_checked(kcmd + ["patch", "deployment", "fulcio", "-n", pf.NS,
                        "--type", "json", "-p", json.dumps(patch, ensure_ascii=False)],
                       "restore fulcio pod template"):
        emit("ROLLBACK=FAILED at Deployment restore; CT objects untouched (still harmless: Fulcio is the only consumer)")
        _write(a.evidence, out)
        return 4

    # ---- 3. wait for the rolled-back Fulcio to be Ready again
    ok = run_checked(kcmd + ["rollout", "status", "deployment/fulcio", "-n", pf.NS,
                      f"--timeout={a.timeout}s"], "wait for Fulcio rollout", timeout=a.timeout + 60)
    if not ok:
        emit("ROLLBACK=FAILED Fulcio did not become Ready; CT objects were NOT deleted")
        _write(a.evidence, out)
        return 5

    # ---- 4. remove the CT workload (Fulcio no longer references it)
    #    The coordinates come from the validated identity set, not from the
    #    document: no namespace/apiVersion from a file can steer this step.
    for api, kind, ns, name in sorted(ident, key=delete_order_key):
        if not run_checked(kcmd + ["delete", f"{kind}/{name}", "-n", ns, "--ignore-not-found"],
                           f"delete {api} {kind}/{ns}/{name}"):
            emit(f"ROLLBACK=PARTIAL Fulcio is rolled back but {kind}/{name} remains; "
                 f"re-run the delete step")
            _write(a.evidence, out)
            return 6

    # ---- 5. post-conditions
    time.sleep(1)
    live2 = pf.read_live(kb, ct_path)
    state2, diffs2 = pf.compare(saved, expected, live2, a.package_dir,
                                job_evidence=job_evidence, run_id=a.run_id, now=now)
    emit("")
    emit(f"POSTCHECK: live state = {state2}")
    for d in diffs2:
        emit(f"  DIFF[{d['source']}] {d['field']} expected={json.dumps(d['expected'], ensure_ascii=False)} live={json.dumps(d['live'], ensure_ascii=False)}")
        for p in d.get("problems", []):
            emit(f"    problem: {p}")
    s = live2.summary()
    checks = [
        ("pod-template sha256 back to the pre-state", s["pod_template_sha256"] == pf.PRE_POD_TEMPLATE_SHA, s["pod_template_sha256"]),
        ("--ct-log-url empty again", "--ct-log-url=" in s["args"] and not [x for x in s["args"] if x.startswith("--ct-log-url=http")], str(s["args"])),
        ("initContainers gone", s["initContainers"] == [], str(s["initContainers"])),
        ("config.json back to the pre-state bytes", s["config_json_sha256"] == pf.PRE_CONFIG_SHA, s["config_json_sha256"]),
        ("issuer Type back to github-workflow", s["oidc_type"] == "github-workflow", s["oidc_type"]),
        ("Fulcio image unchanged (still the forgejo-subject build)", "f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168" in s["image"], s["image"]),
        ("imagePullSecrets fulcio-registry-pull still present", "fulcio-registry-pull" in s["imagePullSecrets"], str(s["imagePullSecrets"])),
        ("trust-anchors unchanged", s["anchors"] == pf.PRE_ANCHORS, "same 5 keys/sha256" if s["anchors"] == pf.PRE_ANCHORS else str(s["anchors"])),
        ("no CT object remains", s["ct_objects_present"] == [], str(s["ct_objects_present"])),
        ("log key PRESERVED (Secret ctlog-secret, ctlog-public-key)",
         sorted(s["ct_secrets_present"]) == sorted(pf.CT_SECRET_NAMES), str(s["ct_secrets_present"])),
    ]
    for name, ok_, detail in checks:
        emit(f"{'PASS' if ok_ else 'FAIL'}  {name}  [{detail}]")
    failed = [n for n, ok_, _ in checks if not ok_]
    emit("")
    emit(f"ROLLBACK={'COMPLETE' if not failed and state2 == 'ROLLED_BACK' else 'FAILED'} checks={len(checks)} failed={len(failed)}")
    _write(a.evidence, out)
    return 0 if not failed and state2 == "ROLLED_BACK" else 7


def _write(path, lines):
    if path:
        with open(path, "a") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())