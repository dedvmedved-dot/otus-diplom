#!/usr/bin/env sh
# Подтверждение отсутствия остатков релиза приватного Sigstore (rollback.md §7).
#
# Роль: engineer. Наряд #190 (rework #184 по review-189.md п.3). Каноническая
# РЕАЛИЗАЦИЯ §7 — rollback.md §7 ссылается на этот скрипт, а offline-проверка
# (offline_verify.py, check ROLLBACK) прогоняет ИМЕННО его с kubectl-заглушкой.
# При расхождении текста в rollback.md §7 и этого скрипта приоритетен скрипт.
#
# Семантика (review-189 п.3):
#   - именованные Secret проверяются по `secret/<name>` (не голым именем);
#   - отсутствие проверяется через `--ignore-not-found -o name`: пустой stdout
#     при rc=0 -> отсутствует, непустой -> PRESENT, любой rc!=0 -> API_ERROR;
#   - stderr НЕ разбирается по подстроке `NotFound`;
#   - сохраняется НАСТОЯЩИЙ rc команды (не `$?` после `!`/`grep`);
#   - списки инициализируются ОДИН раз (общие для инвентаризации §3 и этого
#     скрипта §7), поэтому проверки не пропадают в новом shell.
#
# Выход: 0 -> RELEASE_RESIDUE=CLEAN; ненулевой -> PRESENT (1) или API_ERROR
# (настоящий rc kubectl).

set -u

RELEASE="${RELEASE:-sigstore}"
NS="${NS:-sigstore}"
KUBECTL="${KUBECTL:-kubectl}"
LABEL="app.kubernetes.io/instance=${RELEASE}"

# ИМЕНОВАННЫЕ объекты (bootstrap.md §4/§5): Secret — с типом `secret/`, иначе
# `kubectl get "$obj"` трактует голое имя как ТИП ресурса.
NAMED_SECRETS="secret/fulcio-server-secret secret/fulcio-root-key secret/rekor-signer"
NAMED_OBJECTS="deploy/fulcio deploy/rekor svc/fulcio svc/rekor svc/trillian-logserver svc/trillian-logsigner svc/trillian-mysql"
# Типы ресурсов для label-выборки (ОБЩИЕ с §3 — НЕ переопределяются ниже).
INVENTORY_KINDS="deploy statefulset svc ingress secret configmap pvc job sa role rolebinding"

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
