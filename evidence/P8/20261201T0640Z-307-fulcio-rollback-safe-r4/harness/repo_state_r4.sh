#!/usr/bin/env bash
# Regenerate 13-repo-state.txt for #307 round 4. Repository-only: no cluster.
set -u
cd "$(dirname "$0")/../../.."   # -> repository root
START=60f7f074c24008673cec64b6eafa308327714e86
SRC=$(git rev-parse HEAD)
HIST=evidence/P8/20261201T0300Z-304-fulcio-image-mutation

echo "# #307 round 4 — repository state and static checks"
echo "# Date (UTC): $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo
echo "## 1. git"
echo "branch            : $(git rev-parse --abbrev-ref HEAD)"
echo "HEAD (evidence)   : $SRC"
echo "source commit     : 0cda026a91b4537fce36edb2f2f68092a0b1aba0"
echo "start HEAD        : $START"
echo "origin/…          : $(git rev-parse origin/engineer/307-fulcio-rollback-safe)"
echo "remote            : $(git ls-remote origin refs/heads/engineer/307-fulcio-rollback-safe | cut -f1)"
echo "changed by the source commit:"
git diff --stat "$START" 0cda026a91b4537fce36edb2f2f68092a0b1aba0 | sed 's/^/  /'
echo
echo "## 2. sha256 of the shipped sources (after the fix)"
sha256sum ops/fulcio/rollback.sh ops/fulcio/fulcio_rollback_state.py \
          ops/fulcio/README.md tests/fulcio/test_rollback_safe.py | sed 's/^/  /'
echo
echo "## 3. sha256 of the same sources at the start HEAD (pre-fix)"
for f in ops/fulcio/rollback.sh ops/fulcio/fulcio_rollback_state.py ops/fulcio/README.md \
         tests/fulcio/test_rollback_safe.py; do
  printf '  %s  %s (%s)\n' \
    "$(git show "$START:$f" | sha256sum | cut -d' ' -f1)" "$f" "${START:0:8}"
done
echo
echo "## 4. static checks"
bash -n ops/fulcio/rollback.sh;  echo "  bash -n ops/fulcio/rollback.sh      rc=$?"
shellcheck -S warning ops/fulcio/rollback.sh
echo "  shellcheck -S warning rollback.sh   rc=$?"
python3 -m py_compile ops/fulcio/fulcio_rollback_state.py
echo "  py_compile fulcio_rollback_state.py rc=$?"
python3 -m py_compile tests/fulcio/test_rollback_safe.py
echo "  py_compile test_rollback_safe.py    rc=$?"
echo "  $(bash --version | head -1)"
echo "  $(python3 -V 2>&1)"
echo "  $(shellcheck --version | sed -n '2p')"
echo "  PyYAML $(python3 -c 'import yaml;print(yaml.__version__)')"
echo
echo "## 5. historical #304 evidence untouched"
echo "  a) git diff --name-status main...HEAD -- $HIST"
out=$(git diff --name-status main...HEAD -- "$HIST"); rc=$?
echo "     rc=$rc"
if [ -n "$out" ]; then printf '     %s\n' "$out"; else echo "     <empty: nothing changed relative to main>"; fi
echo "  b) git ls-tree -r --name-only HEAD -- $HIST"
out=$(git ls-tree -r --name-only HEAD -- "$HIST"); rc=$?
echo "     rc=$rc"
if [ -n "$out" ]; then printf '     %s\n' "$out"; else echo "     <empty: this branch adds nothing under that path>"; fi
echo "  c) historical blob, addressed by the pinned historical commit:"
a=$(git cat-file -p "e7d7a14b74c5c59924bcc000ca14abe5d6ec760d:$HIST/rollback.sh" 2>/dev/null); rc=$?
echo "     git cat-file rc=$rc  sha256=$(printf '%s\n' "$a" | sha256sum | cut -d' ' -f1)"
echo "     first line: $(printf '%s\n' "$a" | head -1)"
if git cat-file -e "HEAD:$HIST/rollback.sh" 2>/dev/null; then
  b=$(git cat-file -p "HEAD:$HIST/rollback.sh" | sha256sum | cut -d' ' -f1)
  echo "     HEAD blob sha256=$b"
else
  echo "     HEAD:$HIST/rollback.sh does not exist (the branch never adds it),"
  echo "     so this change cannot have rewritten the historical file."
fi
echo
echo "## 6. no cluster was contacted"
echo "  KUBECONFIG: ${KUBECONFIG:-<unset>}"
echo "  kubectl on PATH: $(command -v kubectl || echo '<absent>')"
echo "  Every run in this evidence directory drives ops/fulcio/rollback.sh with the"
echo "  stub kubectl written by the harnesses (a Python file that only appends its"
echo "  argv to \$STUB_LOG and echoes a fixture Deployment)."