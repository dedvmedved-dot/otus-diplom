#!/usr/bin/env python3
"""Expected-state derivation and post-rollback verification for the Fulcio
rollback procedure (task #307).

Pure stdlib; PyYAML is imported only for the `expected --manifest` path.
No cluster, no network: the caller feeds either the saved pre-mutation
manifest (YAML, `kubectl get deployment -o yaml`) or the live deployment
JSON read back with `kubectl get deployment -o json`.

Subcommands
  expected --manifest FILE
      Derive the pre-mutation expectations from the saved manifest and print
      them as KEY=value lines (EXPECTED_IMAGE, EXPECTED_TEMPLATE_SHA256,
      EXPECTED_PULL_SECRETS).

  verify --deployment-json FILE|- --expected-image IMG
         --expected-template-sha256 SHA [--expected-pull-secrets "a b"]
      Compare a read-back deployment against the pre-mutation expectations.
      Prints CHECK/ACTUAL/VERDICT lines. A PASS requires the exact image
      reference AND a digest that is present on both sides, equal, and in the
      documented `sha256:<64 lowercase hex>` form: a matching tag-only or
      malformed reference is rejected, because it cannot prove which bytes will
      be pulled. Exit codes:
        0 verified, 3 image/digest mismatch, 4 template mismatch,
        5 imagePullSecrets mismatch, 6 unparsable input.
      The FAIL line carries a machine-readable slug
      (reason=image-mismatch | image-digest-missing | image-digest-invalid |
      template-mismatch | pull-secrets-drift) which the caller republishes as
      its own reason.

  template-sha256 (--manifest FILE | --deployment-json FILE|-)
      Print the canonical template sha256 only (debugging aid).

Canonicalization: JSON dump with sorted keys and no whitespace after
dropping null-valued keys recursively ("absent" and "null" are the same
thing for the Kubernetes API), so a YAML export of the stored object and a
live `-o json` read of the same object hash identically. The template hash
excludes `spec.template.spec.imagePullSecrets`, which is verified separately
(exit 5 / caller exit 16).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys

EXIT_VERIFIED = 0
EXIT_IMAGE = 3
EXIT_TEMPLATE = 4
EXIT_PULL_SECRETS = 5
EXIT_UNPARSABLE = 6


def _strip_nulls(obj):
    if isinstance(obj, dict):
        return {k: _strip_nulls(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_strip_nulls(v) for v in obj]
    return obj


def canonical(obj) -> str:
    return json.dumps(_strip_nulls(obj), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)


def hashable_template(template: dict) -> dict:
    """Template projection used for the sha256 comparison.

    `imagePullSecrets` is excluded because it has its own dedicated check and
    its own exit code (16): without the split, any pull-secret drift would be
    reported as a generic template mismatch and the secret-removal guard in
    the caller could never be distinguished from unrelated template drift.
    """
    projected = dict(template)
    spec = dict(projected.get("spec") or {})
    spec.pop("imagePullSecrets", None)
    projected["spec"] = spec
    return projected


def template_sha256(template: dict) -> str:
    return hashlib.sha256(canonical(hashable_template(template)).encode("utf-8")).hexdigest()


def pull_secret_names(template: dict) -> list[str]:
    spec = template.get("spec") or {}
    return sorted(s.get("name", "") for s in (spec.get("imagePullSecrets") or []))


def container_image(template: dict) -> str:
    containers = ((template.get("spec") or {}).get("containers") or [])
    for c in containers:
        if c.get("name") == "fulcio":
            return c.get("image", "")
    if containers:
        return containers[0].get("image", "")
    return ""


def image_digest(image: str) -> str:
    """Raw text after `@`, or "" when the reference carries no `@`.

    Deliberately NOT validated here: the caller needs to distinguish "no digest
    at all" from "a digest-shaped string that is not in the documented form",
    so validation is a separate predicate (digest_is_valid).
    """
    _, sep, digest = image.partition("@")
    return digest if sep else ""


DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")


def digest_is_valid(digest: str) -> bool:
    """A digest only proves identity in the documented `sha256:<64 hex>` form.

    Accepting any non-empty suffix after `@` made "matching" malformed
    references pass, e.g. `img@sha256:12ab` or `img@tag`: the two strings were
    equal, so cleanup was authorised although nothing about the pulled bytes was
    proven (review #16086, item 2).

    The match is a FULL match on purpose. `^sha256:[0-9a-f]{64}$` with
    `re.match()` also accepts the same digest followed by one trailing newline,
    because `$` matches just before a final `\n`; a read-back image carrying a
    stray LF therefore compared equal AND digest-valid and authorised the
    Secret deletion (review #312, item 2). `fullmatch` consumes the whole
    string, so only the exact documented form passes.
    """
    return bool(digest) and DIGEST_RE.fullmatch(digest) is not None


def _load_yaml(path: str) -> dict:
    try:
        import yaml  # noqa: WPS433 (optional dependency, manifest path only)
    except ImportError:  # pragma: no cover - explicit, not silent
        sys.stderr.write(
            "PyYAML is required to read the saved pre-mutation manifest; "
            "install it or pass explicit --expected-* values without "
            "--pre-manifest\n")
        raise SystemExit(EXIT_UNPARSABLE)
    with open(path, "r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict):
        raise ValueError("manifest is not a mapping")
    return doc


def _load_json(path: str) -> dict:
    if path == "-":
        return json.load(sys.stdin)
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _template_of_deployment(doc: dict) -> dict:
    if doc.get("kind") not in (None, "Deployment"):
        raise ValueError("unexpected kind %r (expected Deployment)" % doc.get("kind"))
    template = (doc.get("spec") or {}).get("template")
    if not isinstance(template, dict) or not template:
        raise ValueError("deployment has no spec.template")
    return template


def cmd_expected(args) -> int:
    template = _template_of_deployment(_load_yaml(args.manifest))
    print("EXPECTED_IMAGE=%s" % container_image(template))
    print("EXPECTED_TEMPLATE_SHA256=%s" % template_sha256(template))
    print("EXPECTED_PULL_SECRETS=%s" % " ".join(pull_secret_names(template)))
    return 0


def cmd_template_sha(args) -> int:
    if args.manifest:
        template = _template_of_deployment(_load_yaml(args.manifest))
    else:
        template = _template_of_deployment(_load_json(args.deployment_json))
    print(template_sha256(template))
    return 0


def cmd_verify(args) -> int:
    try:
        doc = _load_json(args.deployment_json)
        template = _template_of_deployment(doc)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print("VERDICT=FAIL reason=unparsable-deployment detail=%s" % exc)
        return EXIT_UNPARSABLE

    actual_image = container_image(template)
    actual_sha = template_sha256(template)
    actual_pull = pull_secret_names(template)
    expected_pull = sorted(x for x in args.expected_pull_secrets.split() if x)

    expected_raw = image_digest(args.expected_image)
    actual_raw = image_digest(actual_image)
    expected_digest = expected_raw if digest_is_valid(expected_raw) else ""
    actual_digest = actual_raw if digest_is_valid(actual_raw) else ""

    image_ok = actual_image == args.expected_image
    # A digest is mandatory and must match the documented form: two identical
    # tag-only (or malformed) references prove nothing about which bytes will be
    # pulled, so they never authorise Secret removal.
    digest_ok = bool(expected_digest) and expected_digest == actual_digest
    template_ok = actual_sha == args.expected_template_sha256
    pull_ok = actual_pull == expected_pull

    print("CHECK image status=%s expected=%s actual=%s"
          % ("ok" if image_ok else "mismatch", args.expected_image, actual_image))
    print("CHECK image-digest status=%s expected=%s actual=%s"
          % ("ok" if digest_ok else "mismatch",
             expected_digest or "<none>", actual_digest or "<none>"))
    print("CHECK template status=%s expected_sha256=%s actual_sha256=%s"
          % ("ok" if template_ok else "mismatch",
             args.expected_template_sha256, actual_sha))
    print("CHECK pull-secrets status=%s expected='%s' actual='%s'"
          % ("ok" if pull_ok else "mismatch",
             " ".join(expected_pull), " ".join(actual_pull)))
    print("ACTUAL_IMAGE=%s" % actual_image)
    print("ACTUAL_TEMPLATE_SHA256=%s" % actual_sha)
    print("ACTUAL_PULL_SECRETS=%s" % " ".join(actual_pull))

    if not image_ok:
        if digest_ok:
            print("NOTE image tag differs but the digest matches the pre-mutation "
                  "digest; the tag part of the spec was not restored")
        print("VERDICT=FAIL reason=image-mismatch")
        return EXIT_IMAGE
    if not digest_ok:
        if not expected_raw and not actual_raw:
            print("NOTE both image references are tag-only, so the restored image "
                  "carries no digest and cannot be proven identical to the "
                  "pre-mutation bytes")
        elif expected_raw and not digest_is_valid(expected_raw):
            print("NOTE the pre-mutation image reference carries no digest in the "
                  "documented sha256:<64 hex> form ('%s'), so equality proves "
                  "nothing about the pulled bytes" % expected_raw)
        elif actual_raw and not digest_is_valid(actual_raw):
            print("NOTE the restored image reference carries no digest in the "
                  "documented sha256:<64 hex> form ('%s'), so equality proves "
                  "nothing about the pulled bytes" % actual_raw)
        elif not actual_digest:
            print("NOTE the restored image carries no digest; the pre-mutation "
                  "reference has one")
        else:
            print("NOTE the restored digest differs from the pre-mutation digest")
        malformed = bool((expected_raw and not digest_is_valid(expected_raw))
                         or (actual_raw and not digest_is_valid(actual_raw)))
        print("VERDICT=FAIL reason=%s"
              % ("image-digest-invalid" if malformed and image_ok
                 else "image-digest-missing"))
        return EXIT_IMAGE
    if not template_ok:
        print("VERDICT=FAIL reason=template-mismatch")
        return EXIT_TEMPLATE
    if not pull_ok:
        print("VERDICT=FAIL reason=pull-secrets-drift")
        return EXIT_PULL_SECRETS
    print("VERDICT=PASS")
    return EXIT_VERIFIED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_exp = sub.add_parser("expected", help="derive expectations from the saved manifest")
    p_exp.add_argument("--manifest", required=True)
    p_exp.set_defaults(func=cmd_expected)

    p_ver = sub.add_parser("verify", help="verify a read-back deployment")
    p_ver.add_argument("--deployment-json", required=True)
    p_ver.add_argument("--expected-image", required=True)
    p_ver.add_argument("--expected-template-sha256", required=True)
    p_ver.add_argument("--expected-pull-secrets", default="")
    p_ver.set_defaults(func=cmd_verify)

    p_sha = sub.add_parser("template-sha256", help="print canonical template sha256")
    group = p_sha.add_mutually_exclusive_group(required=True)
    group.add_argument("--manifest")
    group.add_argument("--deployment-json")
    p_sha.set_defaults(func=cmd_template_sha)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
