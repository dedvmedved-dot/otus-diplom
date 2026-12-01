#!/bin/bash
# Ad-hoc verification of the #324 evidence scripts (NOT a project test suite — the repo has none).
# Runs the committed scripts from a FRESH clone of the pushed branch and checks:
#   1) syntax of every changed .sh/.py
#   2) positive runs with their expected verdict lines + exit codes
#   3) NEGATIVE controls: the fail-closed guards must reject broken input
#       (the original bug was a script that printed PASS after a failed `git apply`)
set -uo pipefail
BR=${1:?branch}; CHART_OUT=${2:-/tmp/chart324}; FJ=https://git.aiopslab.online/aiopslab/otus-diplom.git
T=$(mktemp -d /tmp/hermes-verify-324.XXXXXX); RC=0
fail(){ echo "FAIL  $*"; RC=1; }; pass(){ echo "PASS  $*"; }
cleanup(){ cd /; rm -rf "$T"; }; trap cleanup EXIT

git clone -q --depth 1 --branch "$BR" "https://oauth2:${FORGEJO_TOKEN}@${FJ#https://}" "$T/repo" || { echo "clone failed"; exit 2; }
cd "$T/repo" || exit 2
EV=evidence/P8/20261201T094338Z-324-ct-san-proof
echo "# HEAD $(git rev-parse HEAD)"; echo

echo "== 1. syntax =="
n=0; for f in "$EV"/scripts/*.sh; do bash -n "$f" && n=$((n+1)) || fail "bash -n $f"; done; pass "$n shell scripts parse"
n=0; for f in "$EV"/scripts/*.py; do python3 -m py_compile "$f" && n=$((n+1)) || fail "py_compile $f"; done; pass "$n python scripts compile"

CH=$CHART_OUT/scaffold
[ -f "$CH/Chart.yaml" ] || { helm pull sigstore/scaffold --version 0.6.125 --untar --untardir "$CHART_OUT" >/dev/null 2>&1; }
echo; echo "== 2. positive runs =="
bash manifests/sigstore/ct-enable/verify_ct_enable.sh "$CH" > "$T/v.log" 2>&1; e=$?
grep -q "RESULT=PASS checks=32 failed=0" "$T/v.log" && [ $e -eq 0 ] && pass "verifier 32/32 (exit 0)" || fail "verifier: exit=$e $(tail -2 "$T/v.log")"

bash "$EV"/scripts/rehearse_reverse.sh manifests/sigstore/ct-enable > "$T/r.log" 2>&1; e=$?
grep -q "BYTE-EXACT: PASS" "$T/r.log" && grep -q "final=4a9106a4ccd0e05eb9b89f164553fa05a6ec123a3573b677e03f177e93808ea4" "$T/r.log" && [ $e -eq 0 ] \
  && pass "reverse-order rehearsal byte-exact (exit 0)" || fail "rehearsal: exit=$e"

mkdir -p "$T/ev"
bash "$EV"/scripts/apply_in_worktree.sh "$PWD" "$T/ev" "$CH" > "$T/a.log" 2>&1; e=$?
grep -q "APPLY RESULT=PASS" "$T/a.log" && [ $e -eq 0 ] && pass "apply+render (exit 0)" || fail "apply: exit=$e $(tail -3 "$T/a.log")"
grep -q "RENDER RESULT=PASS checks=42 failed=0" "$T/ev/04-render-assertions.txt" && pass "42 render assertions" || fail "render assertions"
python3 - "$T/ev/03-render-after.yaml" <<'PYX' && pass "every Secret payload redacted before commit" || fail "render not redacted"
import sys,yaml
d=[x for x in yaml.safe_load_all(open(sys.argv[1])) if x]
sec=[x for x in d if x["kind"]=="Secret"]
assert sec, "no Secret in render to check"
bad=[(x["metadata"]["name"],k,v) for x in sec for k in ("data","stringData") for v in (x.get(k) or {}).values() if v!="<redacted>"]
sys.exit(1 if bad else 0)
PYX
grep -q "content diff: +43 / -6 lines" "$T/a.log" && pass "content diff +43/-6" || fail "diff stat"

python3 "$EV"/scripts/divergence.py "$EV"/12-live-fulcio-deployment.json "$T/ev/03-render-after.yaml" "$T/d.txt" >/dev/null 2>&1
grep -q "fields differing: 5 of 15" "$T/d.txt" && pass "divergence 5/15" || fail "divergence"
grep -q "CRITICAL. container.image\|CRITICAL.  *container.image\|\[CRITICAL\] container.image" "$T/d.txt" && pass "image drift flagged CRITICAL" || fail "image drift not CRITICAL"

python3 "$EV"/scripts/analyse_certs.py "$T/c.txt" >/dev/null 2>&1
grep -q "SAN == spec     : YES" "$T/c.txt" && grep -q "embedded SCT ext: ABSENT" "$T/c.txt" \
  && pass "cert analysis: SAN exact, SCT absent" || fail "cert analysis"

echo; echo "== 3. negative controls (fail-closed guards) =="
mkdir -p "$T/badkit"; cp manifests/sigstore/ct-enable/values-baseline.yaml "$T/badkit/"
: > "$T/badkit/320a-ct-enable.patch"; cp manifests/sigstore/ct-enable/320b-fulcio-forgejo-subject.patch "$T/badkit/"
bash "$EV"/scripts/rehearse_reverse.sh "$T/badkit" > "$T/rn.log" 2>&1; e=$?
[ $e -ne 0 ] && ! grep -q "REHEARSAL RESULT=PASS" "$T/rn.log" && pass "rehearsal aborts on broken patch (exit $e, no PASS)" \
  || fail "rehearsal still claims PASS on broken input"

bash "$EV"/scripts/rehearse_reverse.sh "$T/nonexistent-kit" > "$T/rn2.log" 2>&1; e=$?
[ $e -ne 0 ] && pass "rehearsal rejects missing kit (exit $e)" || fail "missing kit accepted"

python3 "$EV"/scripts/assert_render.py "$T/ev/03-render-before.yaml" "$T/ev/03-render-before.yaml" "$T/x.txt" >/dev/null 2>&1; e=$?
[ $e -ne 0 ] && grep -q "RENDER RESULT=FAIL" "$T/x.txt" && pass "assert_render rejects the unpatched render (exit $e)" \
  || fail "assert_render cannot fail — assertions are vacuous"

echo; echo "== 4. evidence integrity: every INDEX.md artifact exists AND is tracked by git =="
python3 - "$EV/INDEX.md" "$EV" <<'PYX' && pass "all INDEX.md artifacts present and tracked" || fail "INDEX.md lists untracked/missing artifacts"
import sys, re, hashlib, os, subprocess
idx, base = sys.argv[1], sys.argv[2]
bad, n = [], 0
for line in open(idx):
    m = re.match(r"\|\s*`([^`]+)`\s*\|\s*(\d+)\s*\|\s*`([0-9a-f]{64})`\s*\|", line)
    if not m:
        continue
    rel, size, sha = m.group(1), int(m.group(2)), m.group(3)
    p = os.path.join(base, rel); n += 1
    if not os.path.exists(p):
        bad.append((rel, "missing")); continue
    if hashlib.sha256(open(p, "rb").read()).hexdigest() != sha or os.path.getsize(p) != size:
        bad.append((rel, "sha/size mismatch"))
    # the failure mode this guards: a repo-wide ignore rule (*.pem, *.log) silently
    # drops the artifact from the commit while INDEX.md keeps advertising it
    if subprocess.run(["git", "ls-files", "--error-unmatch", p],
                      capture_output=True).returncode != 0:
        bad.append((rel, "UNTRACKED by git"))
print(f"   checked {n} artifacts, {len(bad)} problems")
if bad:
    print("  ", bad[:6])
sys.exit(1 if bad or n < 30 else 0)
PYX

echo; echo "AD-HOC VERIFY RESULT=$([ $RC -eq 0 ] && echo PASS || echo FAIL)"
exit $RC
