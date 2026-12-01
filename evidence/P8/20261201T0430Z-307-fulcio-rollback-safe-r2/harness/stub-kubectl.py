#!/usr/bin/env python3
"""Stub kubectl for the offline #307 evidence runs.

Records every invocation as a JSON line in $STUB_LOG and replays the scenario
described by $STUB_CONFIG. Never talks to a cluster, never mutates anything.

Config keys: undo_rc, apply_rc, status_rc, get_rc, delete_rc, *_sleep,
get_sleep="sliced" (sleep 90 % of the --request-timeout we were given),
deployment (the JSON printed for `get deployment -o json`).
"""

import json
import os
import re
import sys
import time

argv = sys.argv[1:]
with open(os.environ["STUB_CONFIG"], encoding="utf-8") as fh:
    cfg = json.load(fh)
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": argv}) + "\n")


def finish(rc, out=""):
    if out:
        sys.stdout.write(out if out.endswith("\n") else out + "\n")
    sys.stdout.flush()
    sys.exit(rc)


def sleep_for(value):
    if value in (None, 0, "0"):
        return
    if value == "sliced":
        for arg in argv:
            if arg.startswith("--request-timeout="):
                limit = float(re.sub(r"[^0-9.]", "", arg.split("=", 1)[1]) or 0)
                time.sleep(0.9 * limit)
                return
        raise SystemExit("stub: get_sleep=sliced without --request-timeout")
    time.sleep(float(value))


if "rollout" in argv and "undo" in argv:
    sleep_for(cfg.get("undo_sleep"))
    finish(cfg.get("undo_rc", 0), cfg.get("undo_out", ""))
if "apply" in argv:
    sleep_for(cfg.get("apply_sleep"))
    finish(cfg.get("apply_rc", 0), cfg.get("apply_out", ""))
if "rollout" in argv and "status" in argv:
    sleep_for(cfg.get("status_sleep"))
    finish(cfg.get("status_rc", 0), cfg.get("status_out", ""))
if "get" in argv and "deployment" in argv:
    sleep_for(cfg.get("get_sleep"))
    rc = cfg.get("get_rc", 0)
    if rc != 0:
        finish(rc, cfg.get("get_out", 'Error from server (NotFound): deployments.apps "fulcio" not found'))
    finish(0, json.dumps(cfg["deployment"]))
if "delete" in argv and "secret" in argv:
    sleep_for(cfg.get("delete_sleep"))
    finish(cfg.get("delete_rc", 0), cfg.get("delete_out", ""))
finish(0)
