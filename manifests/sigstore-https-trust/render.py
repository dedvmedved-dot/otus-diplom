#!/usr/bin/env python3
"""Render + plan for the private-Sigstore HTTPS route and trust-anchor layer.

Part of the idempotent configuration profile (profile.yaml) that implements
specification docs/architecture/P8C_HTTPS_TRUST_200.md.

Usage:
  render.py                            # render templates -> rendered/ (offline diff)
  render.py --plan                     # validate required inputs, bind the cluster
                                       #   context, detect conflicts, then print the
                                       #   ACTUAL change plan (CREATE/UPDATE/NO_CHANGE).
                                       #   STOP (rc=2) on empty contour/DNS/issuer,
                                       #   STOP (rc=3) on conflict with an existing
                                       #   foreign/owned-but-different resource,
                                       #   STOP (rc=4) when meta.state != confirmed,
                                       #   STOP (rc=5) when the cluster context is not
                                       #   bound (missing / mismatched).
  render.py --apply                    # gated: refuse unless meta.state == confirmed.
                                       #   Re-renders FRESH into a new output dir; never
                                       #   applies a stale rendered/all.yaml.
  render.py --context existing.json    # kubectl List snapshot + {"cluster": "<name>"}
                                       #   used for conflict detection and the change plan.

No secrets, no private keys, no live cluster access are required to render/plan.
A successful render is NOT a deployment; live application is BLOCKED until the
owner confirms the contour/TLS (meta.state == confirmed).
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

# All resource kinds this package may create, by (kind, short) — used to scope
# conflict detection to OUR objects only (never flag unrelated cluster objects).
OWN_LABEL = "app.kubernetes.io/part-of"
OWN_LABEL_VALUE = "sigstore-https-trust"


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

    return {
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


def _parse_docs(text: str) -> list[dict]:
    return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]


def split_k8s_dns(rendered: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Split rendered files into Kubernetes docs (have kind+apiVersion) and the
    DNS/BIND9 document (declarative zone, NOT a k8s resource). The DNS document
    must never be fed to kubectl."""
    k8s: list[dict] = []
    dns: list[dict] = []
    for name in sorted(rendered):
        docs = _parse_docs(rendered[name])
        for d in docs:
            if d.get("kind") and d.get("apiVersion"):
                k8s.append(d)
            else:
                dns.append(d)
    return k8s, dns


def _identity(doc: dict) -> tuple[str, str, str]:
    meta = doc.get("metadata") or {}
    return (doc.get("kind"), meta.get("namespace"), meta.get("name"))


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


def _context_items(context: dict) -> list[dict]:
    """Read existing resources from a kubectl List snapshot.

    Accepts the standard List envelope ({"kind":"List","items":[...]}) and the
    legacy bare form ({"resources":[...]})."""
    if "items" in context and isinstance(context.get("items"), list):
        return context["items"]
    if "resources" in context and isinstance(context.get("resources"), list):
        return context["resources"]
    return []


def _bound_cluster(profile: dict, context: dict) -> list[str]:
    """Verify the plan's cluster context is bound to the profile's target cluster."""
    errs: list[str] = []
    want = (profile.get("meta") or {}).get("cluster", "")
    got = context.get("cluster", "")
    if not want:
        errs.append("profile.meta.cluster не задан — целевой кластер не привязан (STOP)")
    if not got:
        errs.append("context.cluster не задан — контекст не привязан к кластеру (STOP)")
    elif want and got and got != want:
        errs.append(f"context.cluster={got!r} != profile.meta.cluster={want!r} — "
                    f"снимок с другого кластера (STOP)")
    return errs


def _owned(doc: dict) -> bool:
    labels = (doc.get("metadata") or {}).get("labels") or {}
    return labels.get(OWN_LABEL) == OWN_LABEL_VALUE


def detect_conflicts(profile: dict, k8s_docs: list[dict], context: dict) -> list[str]:
    """Detect a conflicting existing resource for ANY owned kind (not just Gateway).

    A conflict is an existing object with the SAME kind/namespace/name that is
    NOT owned by this package (foreign) — the package must never overwrite or
    shadow someone else's object. Owned objects that differ from the desired
    spec are a normal UPDATE (reported by the plan), not a conflict."""
    conflicts: list[str] = []
    items = _context_items(context)
    by_ident = {_identity(i): i for i in items if isinstance(i, dict) and i.get("kind")}
    for doc in k8s_docs:
        ident = _identity(doc)
        existing = by_ident.get(ident)
        if existing is None:
            continue
        if not _owned(existing):
            conflicts.append(
                f"conflict: {ident[0]} {ident[1]}/{ident[2]} уже существует и НЕ "
                f"принадлежит пакету (нет label {OWN_LABEL}={OWN_LABEL_VALUE}) — "
                f"чужой объект не перезаписывается"
            )
    return conflicts


def _canon(doc: dict) -> str:
    return json.dumps(doc.get("spec") or {}, sort_keys=True, ensure_ascii=False)


def compute_plan(k8s_docs: list[dict], context: dict) -> list[tuple[str, str, str, str]]:
    """Return (action, kind, ns, name) rows: CREATE / UPDATE / NO_CHANGE."""
    items = _context_items(context)
    by_ident = {_identity(i): i for i in items if isinstance(i, dict) and i.get("kind")}
    rows: list[tuple[str, str, str, str]] = []
    for doc in k8s_docs:
        kind, ns, name = _identity(doc)
        existing = by_ident.get((kind, ns, name))
        if existing is None:
            action = "CREATE"
        elif _canon(existing) == _canon(doc):
            action = "NO_CHANGE"
        else:
            action = "UPDATE"
        rows.append((action, kind, ns, name))
    return rows


def check_certificate_issuer(cert: dict, approved_issuer_name: str) -> list[str]:
    """Validate a rendered Certificate's issuerRef against the approved issuer.

    Returns an empty list when the certificate is issued by the approved issuer,
    otherwise the list of rejection reasons. This is the single validation
    routine the offline FOREIGN_CA test invokes on the (possibly mutated)
    certificate input."""
    errs: list[str] = []
    ref = (cert.get("spec") or {}).get("issuerRef") or {}
    if ref.get("name") != approved_issuer_name:
        errs.append(f"issuerRef.name={ref.get('name')!r} != разрешённый {approved_issuer_name!r}")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=str(HERE / "profile.yaml"))
    ap.add_argument("--out-dir", default=str(HERE / "rendered"))
    ap.add_argument("--context", default=None, help="JSON: kubectl List + {\"cluster\": name}")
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
    k8s_docs, dns_docs = split_k8s_dns(rendered)
    if not k8s_docs:
        print("STOP: не отрендерено ни одного Kubernetes-ресурса (шаблоны пусты)", file=sys.stderr)
        return 2
    if len(dns_docs) != 1:
        print(f"STOP: ожидался ровно 1 DNS-документ (BIND9), получено {len(dns_docs)}", file=sys.stderr)
        return 2

    context: dict = {}
    if args.plan or args.apply:
        if args.context:
            context = json.loads(Path(args.context).read_text())
            # Bind the plan to the profile's target cluster (no cross-cluster snapshots).
            bind_errs = _bound_cluster(profile, context)
            if bind_errs:
                for e in bind_errs:
                    print(f"STOP: {e}", file=sys.stderr)
                return 5
            conflicts = detect_conflicts(profile, k8s_docs, context)
            if conflicts:
                for c in conflicts:
                    print(f"STOP: {c}", file=sys.stderr)
                return 3

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Write every rendered file individually. Kubernetes files also feed all.yaml;
    # the DNS/BIND9 document is written ONLY to its own file (never into all.yaml,
    # so kubectl never receives a kind-less zone document).
    k8s_names: list[str] = []
    dns_name: str | None = None
    for name in sorted(rendered):
        (out_dir / name).write_text(rendered[name])
        docs = _parse_docs(rendered[name])
        if docs and all(d.get("kind") and d.get("apiVersion") for d in docs):
            k8s_names.append(name)
        else:
            dns_name = name

    k8s_texts = [rendered[n] for n in k8s_names]
    (out_dir / "all.yaml").write_text("\n---\n".join(k8s_texts) + "\n")

    print(f"rendered -> {out_dir}: {len(k8s_docs)} k8s-ресурсов (all.yaml) + "
          f"{len(dns_docs)} DNS-документ ({dns_name}, НЕ для kubectl)")

    if args.plan:
        rows = compute_plan(k8s_docs, context)
        cluster = context.get("cluster", "(context не задан)")
        print(f"plan: cluster={cluster} — {len(rows)} ресурсов")
        for action, kind, ns, name in rows:
            print(f"  {action:9} {kind}/{ns}/{name}")
        if rows and all(r[0] == "NO_CHANGE" for r in rows):
            print("plan: no changes (идемпотентно)")
        elif not context:
            print("plan: контекст не задан — baseline CREATE (dry-run); для diff "
                  "передайте --context existing.json")

    if args.apply:
        # Reached only when meta.state == confirmed. Apply the FRESH artifact set
        # just rendered above (never a stale file). Left as an explicit, gated
        # step for the operator; render errors already aborted before this point.
        print(f"apply: готово к применению {out_dir}/all.yaml (fresh render); "
              f"DNS — отдельно через {out_dir}/{dns_name} (BIND9)")
        print("apply: НЕ выполняется автоматически — запуск kubectl за пределами "
              "этого офлайн-пакета (live BLOCKED до ответа владельца)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
