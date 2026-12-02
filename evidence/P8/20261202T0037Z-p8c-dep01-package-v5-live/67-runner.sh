#!/usr/bin/env bash
# Independent verification of PR #342 (release side of #340) by the engineer,
# for review of the assigned pull request. Read-only: three detached git
# worktrees, no cluster call, no registry push, no branch mutation.
set -uo pipefail
REPO=/root/otus-341
PR=/root/otus-341-review342          # PR head ce5001c
MAIN=/root/otus-341-review342-main   # origin/main 4a4336a
TOOLS=/root/otus-341-tools           # PINNED_TOOLS_SHA 32a38ea
OUT=${1:?usage: 67-runner.sh <outfile>}
export PATH=/root/go/bin:/usr/local/go/bin:$PATH
S_PIN=c24205d559aee6c5e4ee0eab8c2a5c9d09aca592
T_PIN=32a38ea1223ab8b0e10913a3c32c95d62c2661c6
TREE=867501aa8e92935f83f85b51ae28bc3e524c14cf26d10936ef5f8938d0587aa8

{
echo "## independent review of PR #342 at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "   reviewer: hermes-5.187.1.37-engineer; PR head ce5001cc35c61ca299e32a24e08092becdbd4e49"
echo
echo "### 1 toolchain pin is real bytes, not metadata"
sha256sum /root/go1.27.4.tar.gz
echo -n "go.dev/dl metadata: "
curl -sS --max-time 25 'https://go.dev/dl/?mode=json&include=all' | python3 -c "
import sys,json
d=json.load(sys.stdin)
for r in d:
    if r['version']=='go1.27.4':
        for f in r['files']:
            if f['filename'].endswith('linux-amd64.tar.gz'): print(f['sha256'], f['size'], 'bytes')
"
echo -n "installed toolchain: "; go version
echo
echo "### 2 module graph + build + vet + tests on the PR head"
cd "$PR/portal" || exit 1
echo "-- go mod verify"; go mod verify
echo "-- go build ./..."; go build ./... && echo "build rc=0"
echo "-- go vet ./..."; go vet ./... && echo "vet rc=0"
echo "-- go test -count=1 ./..."; go test -count=1 ./... 2>&1 | tail -10
echo
echo "### 3 govulncheck: before (origin/main) vs after (PR head)"
echo "-- origin/main (go.mod x/net v0.49.0, x/text v0.33.0, stdlib go1.27.4)"
cd "$MAIN/portal" || exit 1
govulncheck ./... >/tmp/gv-main.txt 2>&1; echo "rc=$?"
grep -E '^Vulnerability #' /tmp/gv-main.txt | wc -l | sed 's/^/findings=/'
grep -E '^Vulnerability #|Found in:' /tmp/gv-main.txt
echo "-- PR head"
cd "$PR/portal" || exit 1
govulncheck ./... >/tmp/gv-pr.txt 2>&1; echo "rc=$?"
grep -E '^Vulnerability #' /tmp/gv-pr.txt | wc -l | sed 's/^/findings=/'
tail -3 /tmp/gv-pr.txt
echo
echo "### 4 the stdlib finding the bump is meant to close (vuln DB, not a report)"
curl -sS --max-time 25 https://vuln.go.dev/ID/GO-2026-6859.json | python3 -c "
import sys,json
d=json.load(sys.stdin)
print('id', d['id'], 'aliases', d.get('aliases'))
print('summary:', (d.get('summary') or '')[:100])
a=d['affected'][0]
print('package', a['package'])
print('events', a['ranges'][0]['events'])
"
echo
echo "### 5 workflow pins are internally consistent with the trees they name"
cd "$REPO" || exit 1
echo -n "PINNED_SOURCE_SHA=$S_PIN tree_sha256 (python sorted, newline-joined) = "
git ls-tree -r --name-only "$S_PIN" | python3 -c "
import sys,hashlib
print(hashlib.sha256(('\n'.join(sorted(l.rstrip() for l in sys.stdin))+'\n').encode()).hexdigest())
"
echo "PINNED_SOURCE_TREE_SHA256=$TREE"
echo -n "source tree vs PR head portal/ diff: "
git diff --stat "$S_PIN" ce5001cc35c61ca299e32a24e08092becdbd4e49 -- portal | tail -1
echo -n "(empty line above = the released source is the same portal tree as PR head) "
echo
echo "-- gate inventory over the REAL trees (not fixture strings)"
python3 - "$S_PIN" "$T_PIN" "$TREE" <<'PY'
import subprocess, sys, importlib.util
spec = importlib.util.spec_from_file_location('flg', '/root/otus-341-tools/portal/tools/forgejo_lock_gate.py')
flg = importlib.util.module_from_spec(spec); spec.loader.exec_module(flg)
S, T, PIN = sys.argv[1], sys.argv[2], sys.argv[3]
inv = lambda sha: [l for l in subprocess.run(['git','-C','/root/otus-341','ls-tree','-r','--name-only',sha],
                                             capture_output=True, text=True, check=True).stdout.splitlines() if l]
src, tls = inv(S), inv(T)
print('source entries', len(src), '| tools entries', len(tls))
print('verify_file_inventory  ->', flg.verify_file_inventory(src, tls, source_pin=S, tools_pin=T, source_tree_sha256=PIN))
print('negative: one file removed ->', flg.verify_source_tree_complete(src[:-1], PIN))
print('negative: source pin == tools pin ->', flg.verify_file_inventory(src, tls, source_pin=S, tools_pin=S, source_tree_sha256=PIN)[1])
PY
echo
echo "### 6 the gate's own suite in a real checkout of the tools pin"
cd "$TOOLS" || exit 1
python3 portal/tools/test_forgejo_lock_gate.py 2>&1 | tail -4
echo
echo "### 7 lock / workflow / manifest agreement (no digest is invented)"
cd "$PR" || exit 1
python3 - <<'PY'
import json, re, yaml
pins = json.load(open('portal/tools/pins.lock.json'))
vl = yaml.safe_load(open('portal/versions.lock'))
gov = [b for b in pins['binaries'] if b['id'] == 'go'][0]
print('pins.lock go      :', gov['version'], gov['sha256'])
print('versions.lock go  :', vl['application']['go'], vl['application']['go_archive_sha256'])
print('agree             :', gov['version'] == vl['application']['go'] and gov['sha256'] == vl['application']['go_archive_sha256'])
print('versions.lock image:', vl['image']['registry'], vl['image']['digest'])
wf = open('.forgejo/workflows/p8c-portal-forgejo-release.yml').read()
for k in ('PINNED_SOURCE_SHA', 'PINNED_TOOLS_SHA', 'PINNED_SOURCE_TREE_SHA256', 'GO_VERSION', 'GO_SHA256', 'REGISTRY'):
    m = re.search(rf'^\s*{k}:\s*"?([^"\n]+)"?', wf, re.M)
    print(f'{k:26s}=', m.group(1) if m else 'MISSING')
print('deployment / migrator image hosts:')
for l in open('portal/manifests/deployment.yaml'):
    if 'image:' in l:
        print('  ', l.strip())
print('images.lock portal entry:', 'ABSENT (correct before release)' if 'otus-diplom-portal' not in open('/root/otus-341/images.lock').read() else 'PRESENT')
PY
echo
echo "### 8 no secret material in the PR diff"
cd "$REPO" || exit 1
git diff origin/main...origin/architect/340-closure -- portal .forgejo | grep -inE 'password|secret|token|BEGIN [A-Z ]*PRIVATE' | grep -v '^[+-].*# ' || echo '<none>'
} >"$OUT" 2>&1
echo "wrote $OUT"
