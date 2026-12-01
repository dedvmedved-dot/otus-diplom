#!/bin/bash
# P8C #324 step 2 — reproduce 320a -> 320b on values-baseline in a SEPARATE worktree.
# Produces: the applied diff, the render before/after, the negative control, and an
# independent assertion set over the render that was actually produced here (not the
# verifier's internal temp copy).
# Nothing is applied to any cluster; no Secret is read.
set -uo pipefail
REPO=${1:?path to the git clone}
EV=$(cd "${2:?evidence dir}" && pwd) || exit 2
CHART=${3:?extracted scaffold 0.6.125 chart dir}
KIT="$REPO/manifests/sigstore/ct-enable"
SCRIPTS=$(cd "$(dirname "$0")" && pwd)
WT=$(mktemp -d /tmp/p8c324-apply.XXXXXX)
FAIL=0
LOG="$EV/03-apply-and-render.txt"
say() { echo "$@" | tee -a "$LOG"; }
bad() { FAIL=1; say "FAIL  $*"; }
ok()  { say "PASS  $*"; }

: > "$LOG"
say "# 320a -> 320b applied to values-baseline in a separate worktree"
say "# repo HEAD : $(git -C "$REPO" rev-parse HEAD)"
say "# kit       : manifests/sigstore/ct-enable  320a sha256 $(sha256sum "$KIT/320a-ct-enable.patch" | cut -d' ' -f1)"
say "#                                        320b sha256 $(sha256sum "$KIT/320b-fulcio-forgejo-subject.patch" | cut -d' ' -f1)"
say "# baseline  : sha256 $(sha256sum "$KIT/values-baseline.yaml" | cut -d' ' -f1)  blob $(git -C "$REPO" hash-object "$KIT/values-baseline.yaml")"
say "# chart     : $CHART $(grep '^version:' "$CHART/Chart.yaml")  tree-sha256 $(cd "$CHART" && find . -type f | sort | xargs sha256sum | sha256sum | cut -d' ' -f1)"
say "# worktree  : $WT (fresh git worktree of $REPO, detached HEAD — not the verification tree)"
say "# date      : $(date -u +%Y-%m-%dT%H:%M:%SZ)"

git -C "$REPO" worktree add -q --detach "$WT" HEAD || { echo "worktree add failed"; exit 2; }
cd "$WT" || exit 1

# --- materialise the baseline as the file the patches expect
mkdir -p manifests/sigstore
cp "$KIT/values-baseline.yaml" manifests/sigstore/values.yaml
TGT=manifests/sigstore/values.yaml
git add -N "$TGT"          # so `git diff` shows the applied changes of an untracked fixture

say ""
say "## render BEFORE (unpatched baseline) — negative control"
helm template sigstore "$CHART" -n sigstore -f "$TGT" > "$EV/03-render-before.yaml" 2>"$EV/03-render-before.err" \
  && ok "render before: helm template exit 0 -> 03-render-before.yaml ($(wc -l < "$EV/03-render-before.yaml") lines)" \
  || { bad "render before failed"; sed 's/^/  /' "$EV/03-render-before.err" | tee -a "$LOG"; }
say "  unpatched --ct-log-url args: $(grep -o -- '--ct-log-url=[^"]*' "$EV/03-render-before.yaml" | sort -u | tr '\n' ' ')"

# --- apply per README: 320a first, then 320b
say ""
say "## apply 320a-ct-enable.patch"
git apply -v "$KIT/320a-ct-enable.patch" 2>&1 | sed 's/^/  /' | tee -a "$LOG"
[ "${PIPESTATUS[0]}" -eq 0 ] && ok "320a applied" || bad "320a failed to apply"
say "## apply 320b-fulcio-forgejo-subject.patch"
git apply -v "$KIT/320b-fulcio-forgejo-subject.patch" 2>&1 | sed 's/^/  /' | tee -a "$LOG"
[ "${PIPESTATUS[0]}" -eq 0 ] && ok "320b applied" || bad "320b failed to apply"

say ""
say "## diff actually applied to values.yaml -> 03-diff-applied.patch"
cp "$TGT" /tmp/p8c324-patched.yaml
# the honest content diff: baseline -> patched. The fixture is untracked, so `git diff`
# against the index only shows a whole-file addition; diff the two files directly.
( cd /tmp && diff -u --label a/manifests/sigstore/values.yaml --label b/manifests/sigstore/values.yaml \
    "$KIT/values-baseline.yaml" /tmp/p8c324-patched.yaml > "$EV/03-diff-applied.patch" )
ADD=$(grep -c '^+[^+]' "$EV/03-diff-applied.patch" || true)
DEL=$(grep -c '^-[^-]' "$EV/03-diff-applied.patch" || true)
say "  content diff: +$ADD / -$DEL lines  (03-diff-applied.patch)"
say "  files touched by the two patches together: values.yaml only"
cp "$TGT" "$EV/03-values-patched.yaml"
say "  patched values sha256 : $(sha256sum "$TGT" | cut -d' ' -f1)  blob $(git hash-object "$TGT")"

say ""
say "## render AFTER (patched)"
helm template sigstore "$CHART" -n sigstore -f "$TGT" > "$EV/03-render-after.yaml" 2>"$EV/03-render-after.err" \
  && ok "render after: helm template exit 0 -> 03-render-after.yaml ($(wc -l < "$EV/03-render-after.yaml") lines)" \
  || { bad "render after failed"; sed 's/^/  /' "$EV/03-render-after.err" | tee -a "$LOG"; }

say ""
say "## independent assertions over the render produced here (03-render-after.yaml)"
python3 "$SCRIPTS/assert_render.py" "$EV/03-render-after.yaml" "$EV/03-render-before.yaml" "$EV/04-render-assertions.txt" >> "$LOG" 2>&1 \
  && ok "render assertions: RESULT=PASS (04-render-assertions.txt)" \
  || bad "render assertions FAILED (04-render-assertions.txt)"

say ""
say "## redact chart-generated Secret payloads before the render is committed"
python3 "$SCRIPTS/redact_render.py" "$EV/03-render-after.yaml"  | tee -a "$LOG"
python3 "$SCRIPTS/redact_render.py" "$EV/03-render-before.yaml" | tee -a "$LOG"

say ""
say "## untouched paths in the worktree"
git status --porcelain | sed 's/^/  /' | tee -a "$LOG"
TRACKED=$(git diff --name-only)
[ "$TRACKED" = "manifests/sigstore/values.yaml" ] && ok "the only modified path is manifests/sigstore/values.yaml" \
  || bad "unexpected modified paths: [$TRACKED]"
UNTRACKED=$(git status --porcelain | awk '$1=="??"{print $2}' | tr '\n' ' ')
[ -z "$UNTRACKED" ] && ok "no other new files in the worktree" || bad "unexpected new files: [$UNTRACKED]"

say ""
say "APPLY RESULT=$([ $FAIL -eq 0 ] && echo PASS || echo FAIL)"
cd /
git -C "$REPO" worktree remove --force "$WT"
say "# worktree $WT removed; verification tree untouched"
exit $FAIL
