#!/usr/bin/env python3
"""P8C #335 — separate canned script text from live observations in a transcript.

The #334 decision says: "Заготовленные строки INTERPRETATION и старые снимки не
являются наблюдениями" and "При ошибках GET не принимать статический текст
скрипта за результат". This tool makes that separation mechanical instead of
trusting the reader's eye.

Method — not a substring search (which would call a bare `{` or `],` "static"):

  * from every BASH source, collect the payload of `echo`/`printf` statements
    whose argument is a SINGLE quoted literal with no expansion (`$`, `` ` ``,
    `%s`), and the payload of literal `cat <<'EOF'` bodies;
  * from every PYTHON source, collect the argument of `print("<literal>")` /
    `print(f"<literal without {}>")` when it is a single string literal;
  * a transcript line is STATIC iff its stripped text equals one of those
    payloads (stripped); otherwise it is OBSERVED.

Consequences, stated so they are not over-read:

  STATIC    the line is emitted unconditionally (a header, or the script's own
            INTERPRETATION/fallback text). It carries no cluster bytes.
  OBSERVED  the line does not exist as a literal in any source: it carries bytes
            that came from the cluster, from a live value interpolated into a
            format string, or from `cat` of a produced artifact.

A STATIC fallback branch such as "   (no match)" is emitted only when the
preceding pipeline exited non-zero, so it does record a command outcome — but it
cannot distinguish "no objects" from "the command failed", because that pipeline
discards stderr. STATIC lines must therefore never be quoted as a measurement.

Read-only and offline: no cluster access, no kubectl.
"""
import argparse
import ast
import json
import re
import shlex
import sys

BASH_ECHO = re.compile(r'(?:^|[\s;&|(])(echo|printf)\s+(.+)$')


def bash_literals(text):
    out = set()
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("#"):
            continue
        m = BASH_ECHO.search(s)
        if not m:
            continue
        try:
            args = shlex.split(m.group(2), comments=True)
        except ValueError:
            continue
        if len(args) != 1:
            continue
        payload = args[0]
        if "$" in payload or "`" in payload or "%" in payload:
            continue          # dynamic: the printed line is not a source literal
        out.add(payload.strip())
    return out


def python_literals(text):
    out = set()
    for node in ast.walk(ast.parse(text)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "print" and len(node.args) == 1):
            continue
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            out.add(arg.value.strip())
        elif isinstance(arg, ast.JoinedStr) and all(
                isinstance(v, ast.Constant) for v in arg.values):
            out.add("".join(v.value for v in arg.values).strip())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--transcript", required=True)
    ap.add_argument("--bash-source", action="append", default=[])
    ap.add_argument("--python-source", action="append", default=[])
    ap.add_argument("--json-out")
    a = ap.parse_args()

    literals, origin = set(), {}
    for p in a.bash_source:
        for lit in bash_literals(open(p, encoding="utf-8", errors="replace").read()):
            literals.add(lit)
            origin.setdefault(lit, p)
    for p in a.python_source:
        for lit in python_literals(open(p, encoding="utf-8", errors="replace").read()):
            literals.add(lit)
            origin.setdefault(lit, p)

    lines = open(a.transcript, encoding="utf-8", errors="replace").read().splitlines()
    static, observed, section = [], [], "(header)"
    for n, raw in enumerate(lines, 1):
        s = raw.strip()
        if not s:
            continue
        if s.startswith("#####"):
            section = s.strip("# ")
        if s in literals:
            static.append((n, section, s, origin[s]))
        else:
            observed.append((n, section, s))

    print(f"# static-vs-observed classification of {a.transcript}")
    print(f"# bash sources  : {', '.join(a.bash_source) or '-'}")
    print(f"# python sources: {', '.join(a.python_source) or '-'}")
    print(f"# literal payloads extracted: {len(literals)}")
    print(f"# lines: total={len(lines)} classified={len(static) + len(observed)} "
          f"STATIC={len(static)} OBSERVED={len(observed)}")
    print()
    print("## STATIC — unconditional tool text; NOT a measurement")
    for n, sec, s, w in static:
        print(f"   L{n:<4} [{sec}] {s}")
        print(f"          ^ literal emitted by {w}")
    print()
    print("## OBSERVED — no such literal in any source: carries live bytes")
    for n, sec, s in observed:
        print(f"   L{n:<4} [{sec}] {s}")
    print()
    print(f"CLASSIFICATION=STATIC:{len(static)} OBSERVED:{len(observed)}")
    if a.json_out:
        json.dump({
            "bash_sources": a.bash_source,
            "python_sources": a.python_source,
            "static": [{"line": n, "section": s, "text": t, "source": w} for n, s, t, w in static],
            "observed": [{"line": n, "section": s, "text": t} for n, s, t in observed],
            "counts": {"static": len(static), "observed": len(observed)},
        }, open(a.json_out, "w"), indent=2, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())