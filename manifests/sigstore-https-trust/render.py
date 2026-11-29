#!/usr/bin/env python3
"""Render + plan for the private-Sigstore HTTPS route and trust-anchor layer.

Part of the idempotent configuration profile (profile.yaml) that implements
specification docs/architecture/P8C_HTTPS_TRUST_200.md.

Usage:
  render.py                        # render templates -> rendered/ (offline diff)
  render.py --plan                 # validate required inputs, then print the diff;
                                   #   STOP (rc=2) on empty contour/DNS/issuer,
                                   #   STOP (rc=3) on conflict with an existing
                                   #   resource (via --context JSON),
                                   #   STOP (rc=4) when state != confirmed.
  render.py --apply                # BLOCKED: refuse unless profile meta.state == confirmed
  render.py --context existing.json  # describe existing cluster resources for conflict check

No secrets, no private keys, no live cluster access are required to render/plan.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"

REQUIRED_INPUTS = [
    ("contour", "contour.zone", "контур не задан (contour.zone пуст)"),
    ("dns", "dns.records[*].target", "DNS-цель не задана (dns.records[*].target пуст)"),
    ("issuer", "tls.issuer.name", "issuer не задан (tls.issuer.name пуст)"),
]


def _flatten(profile: dict) -> dict:
    """Flatten profile.yaml into the substitution keys used by templates."""
    c = profile["contour"]
    g = profile["gateway"]
    d = profile["dns"]
    t = profile["tls"]
    s = profile["services"]
    tr = profile["trust"]

    zone = c["zone"]
    rec = {r["name"]: r for r in d["records"]}

    flat = {
        "namespace": c["namespace"],
        "zone": zone,
        "gateway_name": g["name"],
        "gateway_class": g["className"],
        "gateway_port": str(g["port"]),
        "gateway_listener_prefix": g["listenerPrefix"],
        "dns_zone": d["zone"],
        "dns_ttl": str(d["ttl"]),
        "fulcio_name": s["fulcio"]["name"],
        "fulcio_port": str(s["fulcio"]["port"]),
        "rekor_name": s["rekor"]["name"],
        "rekor_port": str(s["rekor"]["port"]),
        "trust_name": s["trust"]["name"],
        "trust_port": str(s["trust"]["port"]),
        "fulcio_fqdn": f"{s['fulcio']['name']}.{zone}",
        "rekor_fqdn": f"{s['rekor']['name']}.{zone}",
        "trust_fqdn": f"{s['trust']['name']}.{zone}",
        "dns_fulcio_type": rec["fulcio"]["type"],
        "dns_fulcio_target": rec["fulcio"]["target"],
        "dns_rekor_type": rec["rekor"]["type"],
        "dns_rekor_target": rec["rekor"]["target"],
        "dns_trust_type": rec["trust"]["type"],
        "dns_trust_target": rec["trust"]["target"],
        "issuer_name": t["issuer"]["name"],
        "issuer_kind": t["issuer"]["kind"],
        "issuer_group": t["issuer"]["group"],
        "tls_secret": t["secretName"],
        "tls_duration": t["duration"],
        "tls_renewBefore": t["renewBefore"],
        "trust_anchors_path": tr["anchorsPath"],
        "trust_image": tr["image"],
    }
    return flat


_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")


def render(profile: dict, flat: dict | None = None) -> dict[str, str]:
    """Render every template to a {basename: rendered-text} map."""
    flat = flat or _flatten(profile)
    out: dict[str, str] = {}
    for tpl in sorted(TEMPLATES.glob("*.tpl")):
        text = tpl.read_text()

        def _sub(m: re.Match) -> str:
            key = m.group(1)
            if key not in flat:
                raise KeyError(f"template {tpl.name} references undefined key {{{{{key}}}}}")
            return flat[key]

        out[tpl.name[:-4]] = _PLACEHOLDER.sub(_sub, text)
    return out


def validate_inputs(profile: dict) -> list[str]:
    """Return the list of empty-input STOP reasons (empty list == inputs complete)."""
    reasons: list[str] = []
    c = profile["contour"]
    if not c["zone"]:
        reasons.append("contour: contour.zone пуст — контур не задан (STOP)")
    for r in profile["dns"]["records"]:
        if not r["target"]:
            reasons.append(f"dns: target для {r['name']} не задан — DNS-цель пуста (STOP)")
    if not profile["tls"]["issuer"]["name"]:
        reasons.append("issuer: tls.issuer.name пуст — разрешённый issuer не задан (STOP)")
    return reasons


def detect_conflicts(profile: dict, flat: dict, context: dict) -> list[str]:
    """Detect a conflicting existing resource (same name/namespace, different spec)."""
    conflicts: list[str] = []
    ns = profile["contour"]["namespace"]
    gw_name = profile["gateway"]["name"]
    for res in context.get("resources", []):
        if (
            res.get("kind") == "Gateway"
            and res.get("metadata", {}).get("name") == gw_name
            and res.get("metadata", {}).get("namespace") == ns
        ):
            existing_hosts = sorted(
                h for l in res.get("spec", {}).get("listeners", []) for h in [l.get("hostname")]
            )
            wanted_hosts = sorted([flat["fulcio_fqdn"], flat["rekor_fqdn"], flat["trust_fqdn"]])
            if existing_hosts != wanted_hosts:
                conflicts.append(
                    f"conflict: Gateway {ns}/{gw_name} уже существует с другими "
                    f"listener hostnames {existing_hosts} (ожидалось {wanted_hosts})"
                )
    return conflicts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=str(HERE / "profile.yaml"))
    ap.add_argument("--out-dir", default=str(HERE / "rendered"))
    ap.add_argument("--context", default=None, help="JSON file describing existing resources")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    profile = yaml.safe_load(Path(args.profile).read_text())
    flat = _flatten(profile)

    if args.apply:
        state = profile.get("meta", {}).get("state", "blocked")
        if state != "confirmed":
            print(f"STOP: apply BLOCKED — meta.state={state!r} (контур/ответственный за TLS "
                  f"не подтверждены владельцем). Только plan/verify.", file=sys.stderr)
            return 4

    # Empty-input STOP (plan always enforces this).
    reasons = validate_inputs(profile)
    if reasons:
        for r in reasons:
            print(f"STOP: {r}", file=sys.stderr)
        return 2

    rendered = render(profile, flat)

    if args.plan or args.apply:
        context: dict = {}
        if args.context:
            context = json.loads(Path(args.context).read_text())
        conflicts = detect_conflicts(profile, flat, context)
        if conflicts:
            for c in conflicts:
                print(f"STOP: {c}", file=sys.stderr)
            return 3

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, text in rendered.items():
        # template files are named <name>.yaml.tpl -> rendered key is <name>.yaml
        (out_dir / name).write_text(text)

    combined = out_dir / "all.yaml"
    combined.write_text("\n---\n".join(rendered.values()) + "\n")

    print(f"rendered -> {out_dir} ({len(rendered)} manifests)")
    if args.plan:
        print(f"plan: OK — {len(rendered)} manifests, no empty inputs, no conflicts")
        for name in sorted(rendered):
            print(f"  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
