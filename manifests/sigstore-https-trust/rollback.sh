#!/usr/bin/env bash
# Rollback собственных ресурсов HTTPS-маршрута и публикации якорей к сохранённой
# исправной версии. НЕ удаляет общие ресурсы (namespace, GatewayClass, Services
# fulcio/rekor пакета sigstore, Secret'ы bootstrap).
#
# Использование:
#   rollback.sh [--plan] [SNAPSHOT_DIR]
#     --plan         печатает команды без выполнения
#     SNAPSHOT_DIR   каталог с сохранённой исправной версией (по умолчанию ./snapshot)
#
# Реализация — rollback.py: owner/content-проверка snapshot, восстановление
# apply'ем и удаление только «остатков» (собственных ресурсов, которых НЕТ в
# исправном snapshot'е). Любая ошибка kubectl прерывает откат ненулевым кодом.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$HERE/rollback.py" "$@"
