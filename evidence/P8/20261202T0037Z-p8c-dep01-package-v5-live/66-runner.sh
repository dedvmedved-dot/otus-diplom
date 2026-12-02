#!/usr/bin/env bash
# Read-only release-gate facts for the #341 report (review 3 -> delivery).
# The registry credential is fed to curl on stdin (curl -K -), never in argv.
set -uo pipefail
cd /root/otus-341 || exit 1
HOST=${FORGEJO_HOST:?}; TOK=${FORGEJO_TOKEN:?}
D=evidence/P8/20261202T0037Z-p8c-dep01-package-v5-live
tok_esc=$(printf '%s' "$TOK" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')
reg() { printf 'user = "oauth2:%s"\n' "$tok_esc" | curl -sS -K - "$@"; }
{
  echo "## gate facts, read-only, $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo
  echo "### release-precondition.sh --allow-unswitched (the gate itself)"
  bash ops/p8c/release-precondition.sh --allow-unswitched; echo "gate_rc=$?"
  echo
  echo "### portal/versions.lock (origin/main)"
  git show origin/main:portal/versions.lock | sed -n '/^image:/,/^$/p'
  echo
  echo "### images.lock entry for portal (working tree vs origin/main: $(git diff --quiet origin/main -- images.lock && echo identical || echo DIFFERS))"
  grep -n -A3 'component: portal' images.lock || echo '<no portal entry>'
  echo
  echo "### registry /v2/_catalog"
  reg "https://$HOST/v2/_catalog"; echo
  echo "### registry tags: aiopslab/otus-diplom-portal"
  reg -o /dev/null -w 'http=%{http_code}\n' "https://$HOST/v2/aiopslab/otus-diplom-portal/tags/list"
  echo "### control: aiopslab/fulcio (proves the credential and the probe work)"
  reg -o /dev/null -w 'http=%{http_code}\n' "https://$HOST/v2/aiopslab/fulcio/tags/list"
} >"$D/66-live-gate-facts.txt" 2>&1
unset tok_esc
cat "$D/66-live-gate-facts.txt"
