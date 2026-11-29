#!/usr/bin/env bash
# P8C #226 — offline verification of the unified first-B candidate (PR #167).
# Runs against the candidate worktree (origin/engineer/165-first-b-san-pin).
# NO network, NO secrets, NO dispatch, NO image push, NO prod mutation.
set -uo pipefail
ROOT="${1:-/tmp/otus-226-cand}"
EV_DIR="${2:-/root/otus-226/evidence/P8/20261129T234000Z-p8c-226-unified-first-b-candidate}"
mkdir -p "$EV_DIR"
cd "$ROOT/portal/tools" || exit 1
export COSIGN_BINARY=/tmp/cosign-linux-amd64
export P8C_PIN_CACHE=/tmp/p8c-pin-cache

OUT="$EV_DIR/offline-verification.txt"
{
  echo "UTC_START=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "CANDIDATE_HEAD_SHA=$(git -C "$ROOT" rev-parse HEAD)"
  echo "MAIN_BASE_SHA=03a2af14027019803374bc4ed885af0fac8f29ee"
  echo "MERGE_BASE=$(git -C "$ROOT" merge-base main origin/engineer/165-first-b-san-pin 2>/dev/null || git -C "$ROOT" merge-base 03a2af14027019803374bc4ed885af0fac8f29ee HEAD)"
  echo "TOOLS_PIN=365464c39e9244414a01ce9dd8d1beefd6cadf46"
  echo "SOURCE_PIN=4c09d6b4a85e2d021516244988f48b92eade7acf"
  echo "SOURCE_TREE_SHA256_PINNED=e273368f01ef242d1fe267647d0c8c1c18f84cfc52e99f9d3974a51bccc13e01"
  echo "WORKFLOW_BLOB=$(git -C "$ROOT" hash-object "$ROOT/.forgejo/workflows/p8c-portal-forgejo-release.yml")"
  echo "WORKFLOW_SHA256=$(sha256sum "$ROOT/.forgejo/workflows/p8c-portal-forgejo-release.yml" | cut -d' ' -f1)"
  echo "python=$(python3 -V 2>&1)"

  echo
  echo "=== source pin full-tree sha256 (Python sorted, trailing newline) ==="
  python3 -c "import hashlib,subprocess; t=subprocess.run(['git','-C','$ROOT','ls-tree','-r','--name-only','4c09d6b4a85e2d021516244988f48b92eade7acf'],capture_output=True,text=True,check=True).stdout.splitlines(); print('ACTUAL  :', hashlib.sha256(('\n'.join(sorted(t))+'\n').encode()).hexdigest()); print('PINNED  : e273368f01ef242d1fe267647d0c8c1c18f84cfc52e99f9d3974a51bccc13e01'); print('MATCH   :', hashlib.sha256(('\n'.join(sorted(t))+'\n').encode()).hexdigest() == 'e273368f01ef242d1fe267647d0c8c1c18f84cfc52e99f9d3974a51bccc13e01')"

  echo
  echo "=== template == published workflow (byte-identical) ==="
  if diff <(git -C "$ROOT" show HEAD:portal/tools/p8c-portal-forgejo-release.yml.template) "$ROOT/.forgejo/workflows/p8c-portal-forgejo-release.yml" >/dev/null; then echo "IDENTICAL"; else echo "DIFFER"; fi

  echo
  echo "=== tools-pin-check (implements all gate modes + CUE roles) ==="
  python3 forgejo_lock_gate.py tools-pin-check --tools-dir "$ROOT"

  echo
  echo "=== lock-image-check (IMAGE == versions.lock registry) ==="
  python3 forgejo_lock_gate.py lock-image-check --lock <(git -C "$ROOT" show 4c09d6b4a85e2d021516244988f48b92eade7acf:portal/versions.lock) --image "git.aiopslab.online/aiopslab/otus-diplom-portal"

  echo
  echo "=== check_forgejo_workflow_syntax.py ==="
  python3 check_forgejo_workflow_syntax.py

  echo
  echo "=== forgejo offline suite (gate + integration + owner barrier) ==="
  python3 -m unittest -v test_forgejo_lock_gate test_forgejo_offline_integration test_owner_gate_barrier

  echo
  echo "=== cosign CLI flags + loader runtime (v3.1.3) ==="
  python3 test_cosign_cli_flags.py

  echo
  echo "=== public pins verification (offline: cached bytes + prior evidence) ==="
  python3 verify-pins.py --offline

  echo
  echo "UTC_END=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} 2>&1 | tee "$OUT"
echo "EXIT=${PIPESTATUS[0]}"
