#!/bin/bash
# P8C #324 step 1 — rehearse the REVERSE order of the kit on a throwaway copy:
#   apply 320a -> 320b, then undo 320b -> 320a, expect byte-exact return of values.
# Nothing here touches the repo working tree or any cluster.
# Any non-zero git apply aborts the rehearsal (a "PASS" from a no-op would be a lie).
set -uo pipefail
KIT=$(cd "${1:?kit dir with patches+baseline}" && pwd) || exit 2
PA="$KIT/320a-ct-enable.patch"
PB="$KIT/320b-fulcio-forgejo-subject.patch"
BASELINE="$KIT/values-baseline.yaml"
for f in "$PA" "$PB" "$BASELINE"; do [ -f "$f" ] || { echo "MISSING: $f"; exit 2; }; done
WORK=$(mktemp -d /tmp/p8c324-rehearse.XXXXXX)
echo "# rehearsal workdir: $WORK"
echo "# kit: $KIT"
echo "# date: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
mkdir -p "$WORK/manifests/sigstore"
cp "$BASELINE" "$WORK/manifests/sigstore/values.yaml"
cd "$WORK" || exit 1
git init -q . && git add -A && git -c user.email=e@x -c user.name=e commit -qm base
TGT=manifests/sigstore/values.yaml
BASE_SHA=$(sha256sum "$TGT" | cut -d' ' -f1)
echo "BASE sha256 = $BASE_SHA"

step() {  # step <label> <git apply args...> — writes the resulting sha to $WORK/.sha
  local label=$1; shift
  echo; echo "## $label"
  git apply -v "$@" 2>&1 | sed 's/^/  /'
  local rc=${PIPESTATUS[0]}
  local sha; sha=$(sha256sum "$TGT" | cut -d' ' -f1)
  echo "$sha" > "$WORK/.sha"
  echo "  exit=$rc sha256=$sha"
  if [ $rc -ne 0 ]; then echo "ABORT: git apply failed at '$label'"; rm -rf "$WORK"; exit 1; fi
}

step "forward: 320a" "$PA";                 A_ONLY_SHA=$(cat "$WORK/.sha")
step "forward: 320b on top of 320a" "$PB";  AB_SHA=$(cat "$WORK/.sha")
echo
echo "## reverse order check: 320b is undone BEFORE 320a"
step "reverse: undo 320b FIRST" -R "$PB";   BACK1_SHA=$(cat "$WORK/.sha")
if [ "$BACK1_SHA" = "$A_ONLY_SHA" ]; then
  echo "CHECK undo-320b restores the 320a-only state: PASS"
else
  echo "CHECK undo-320b restores the 320a-only state: FAIL ($BACK1_SHA != $A_ONLY_SHA)"
fi
step "reverse: undo 320a second" -R "$PA";  FINAL_SHA=$(cat "$WORK/.sha")

echo
echo "## byte-exact return to the baseline"
RC=0
if [ "$FINAL_SHA" = "$BASE_SHA" ]; then
  echo "BYTE-EXACT: PASS  ($FINAL_SHA)"
else
  echo "BYTE-EXACT: FAIL  (got $FINAL_SHA, want $BASE_SHA)"
  echo "--- diff vs baseline ---"; diff -u "$BASELINE" "$TGT"; RC=1
fi

echo
echo "## is the kit itself unchanged by the rehearsal?"
git -C "$(dirname "$KIT")" status --porcelain 2>/dev/null | sed 's/^/  /' || true
sha256sum "$PA" "$PB" "$BASELINE" | sed 's/^/  /'

echo
echo "REHEARSAL RESULT=$([ $RC -eq 0 ] && echo PASS || echo FAIL) baseline=$BASE_SHA a_only=$A_ONLY_SHA both=$AB_SHA back_after_320b=$BACK1_SHA final=$FINAL_SHA"
rm -rf "$WORK"
exit $RC
