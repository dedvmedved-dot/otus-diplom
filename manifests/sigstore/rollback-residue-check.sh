#!/bin/sh
# Подтверждение отсутствия остатков релиза приватного Sigstore (rollback.md §7).
#
# Роль: engineer. Наряд #192 (rework #184 по review-191.md п.3). Каноническая
# РЕАЛИЗАЦИЯ §7 — rollback.md §7 вызывает ИМЕННО этот скрипт (без inline-копии),
# а offline-проверка (offline_verify.py, check ROLLBACK) прогоняет его с
# kubectl-заглушкой и в чистом shell без kubectl. Инвентаризация (списки
# NAMED_SECRETS/NAMED_OBJECTS/INVENTORY_KINDS и RELEASE/NS/KUBECTL/LABEL)
# подключается из ЕДИНСТВЕННОГО источника rollback-inventory.sh.
#
# Шебанг `#!/bin/sh` — АБСОЛЮТНЫЙ интерпретатор: скрипт исполняется напрямую
# (`manifests/sigstore/rollback-residue-check.sh`) даже в чистом shell с
# PATH=/nonexistent. Путь к inventory вычисляется только средствами shell
# (${0%/*}), без внешнего `dirname`, поэтому в чистом shell единственная внешняя
# зависимость — `kubectl` (что и проверяется).
#
# Семантика (review-189 п.3 / review-191 п.3):
#   - именованные Secret проверяются по `secret/<name>` (не голым именем);
#   - отсутствие проверяется через `--ignore-not-found -o name`: пустой stdout
#     при rc=0 -> отсутствует, непустой -> PRESENT, любой rc!=0 -> API_ERROR;
#   - stderr НЕ разбирается по подстроке `NotFound`;
#   - сохраняется НАСТОЯЩИЙ rc команды (не `$?` после `!`/`grep`);
#   - `set -u`: при отсутствии kubectl (или пустом PATH) вызов падает с rc=127,
#     и проверка даёт API_ERROR — отсутствие kubectl НЕ может дать CLEAN.
#
# Выход: 0 -> RELEASE_RESIDUE=CLEAN; 1 -> PRESENT; реальный rc kubectl -> API_ERROR.

set -u

# ЕДИНСТВЕННЫЙ источник inventory (списки + RELEASE/NS/KUBECTL/LABEL).
# ${0%/*} — каталог скрипта без внешнего `dirname`.
_HERE=${0%/*}
[ "$_HERE" = "$0" ] && _HERE=.
. "$_HERE/rollback-inventory.sh"

rc=0

# (a) Label-выборка по всем типам (реальный rc, не `$?` после `!`).
for kind in $INVENTORY_KINDS; do
  out=$("$KUBECTL" -n "$NS" get "$kind" -l "$LABEL" -o name 2>/dev/null); rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "RELEASE_RESIDUE=API_ERROR ($kind rc=$rc)"
    exit "$rc"
  fi
  if [ -n "$out" ]; then
    echo "RELEASE_RESIDUE=PRESENT ($kind: $out)"
    exit 1
  fi
done

# (b) Именованные объекты (вне label-выборки).
for obj in $NAMED_SECRETS $NAMED_OBJECTS; do
  out=$("$KUBECTL" -n "$NS" get "$obj" --ignore-not-found -o name 2>/dev/null); rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "RELEASE_RESIDUE=API_ERROR ($obj rc=$rc)"
    exit "$rc"
  fi
  if [ -n "$out" ]; then
    echo "RELEASE_RESIDUE=PRESENT ($obj)"
    exit 1
  fi
done

echo "RELEASE_RESIDUE=CLEAN"
exit 0
