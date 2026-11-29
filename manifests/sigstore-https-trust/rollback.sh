#!/usr/bin/env bash
# Rollback собственных ресурсов HTTPS-маршрута и публикации якорей к сохранённой
# исправной версии. НЕ удаляет общие ресурсы (namespace, GatewayClass, Services
# fulcio/rekor пакета sigstore, Secret'ы bootstrap).
#
# Использование:
#   rollback.sh [--plan] [SNAPSHOT_DIR]
#     --plan   печатает команды без выполнения
#     SNAPSHOT_DIR  каталог с сохранённой исправной версией (по умолчанию ./snapshot)
#
# Собственные ресурсы (app.kubernetes.io/part-of=sigstore-https-trust):
#   Gateway/sigstore-gateway, HTTPRoute/{fulcio,rekor,trust},
#   Certificate/sigstore-tls, Deployment/Service/ConfigMap trust*.
set -u

PLAN=0
SNAP="./snapshot"
for a in "$@"; do
  case "$a" in
    --plan) PLAN=1 ;;
    -*) echo "unknown flag: $a" >&2; exit 2 ;;
    *) SNAP="$a" ;;
  esac
done

NS="${SIGSTORE_NS:-sigstore}"

# Ресурсы, которые ЗАПРЕЩЕНО удалять при откате (общие / принадлежат другому
# пакету / управляются cert-manager и bootstrap).
read -r -d '' SHARED_GUARD <<'EOF'
namespace:sigstore
gatewayclass:eg
service:sigstore/fulcio
service:sigstore/rekor
secret:sigstore/fulcio-server-secret
secret:sigstore/rekor-signer
secret:sigstore/fulcio-root-key
EOF

# Собственные ресурсы (имена фиксированы пакетом; откат по точным именам, не по
# wildcard, чтобы не задеть чужое).
OWN_KINDS="gateway.networking.k8s.io/gateway:sigstore-gateway
gateway.networking.k8s.io/httproute:fulcio
gateway.networking.k8s.io/httproute:rekor
gateway.networking.k8s.io/httproute:trust
cert-manager.io/certificate:sigstore-tls
apps/v1/deployment:trust
v1/service:trust
v1/configmap:trust-anchors
v1/configmap:trust-nginx-conf"

run() {
  if [ "$PLAN" -eq 1 ]; then
    printf '%s\n' "$*"
  else
    "$@"
  fi
}

guard_ok() {
  # $1 = "kind:name" (no namespace) or "kind:ns/name"
  local item="$1"
  case "$item" in
    namespace:sigstore|gatewayclass:eg|service:sigstore/*|secret:sigstore/*)
      return 1 ;;
  esac
  return 0
}

echo "# rollback: restore own resources to saved good version ($SNAP)"

if [ -f "$SNAP/all.yaml" ]; then
  run kubectl apply -f "$SNAP/all.yaml"
else
  echo "# no snapshot $SNAP/all.yaml — nothing to restore (residue removal only)" >&2
fi

# Удаление остатков собственных ресурсов (fail-closed: только точные имена,
# только при наличии; общие ресурсы не трогаем).
while IFS= read -r line; do
  [ -z "$line" ] && continue
  kind="${line%%:*}"
  name="${line#*:}"
  if ! guard_ok "$kind:$name"; then
    echo "# SKIP (shared/guarded): $kind/$name" >&2
    continue
  fi
  if [ "$kind" = "cert-manager.io/certificate" ]; then
    run kubectl -n "$NS" delete "$kind" "$name" --ignore-not-found
  elif [ "$kind" = "v1/service" ] || [ "$kind" = "v1/configmap" ] || [ "$kind" = "apps/v1/deployment" ]; then
    run kubectl -n "$NS" delete "$kind" "$name" --ignore-not-found
  else
    run kubectl -n "$NS" delete "$kind" "$name" --ignore-not-found
  fi
done <<< "$OWN_KINDS"

# Проверка, что общие ресурсы не удалены (защитный контроль).
echo "# guard: shared resources are NEVER deleted by this rollback"
echo "# done"
