# HTTPRoute: маршрутизация по имени к сервисам действующего развёртывания.
# Точные hostnames (НЕТ wildcard), НЕТ route к trillian/БД/метрикам/admin.
# trust — только GET/HEAD по пути /anchors (статическая публикация якорей).
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: fulcio
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/part-of: sigstore-https-trust
spec:
  parentRefs:
    - name: {{ gateway_name }}
      sectionName: {{ gateway_listener_prefix }}-fulcio
  hostnames:
    - {{ fulcio_fqdn }}
  rules:
    - matches:
        - path:
            type: PathPrefix
            value: /
      backendRefs:
        - name: {{ fulcio_name }}
          port: {{ fulcio_port }}
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: rekor
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/part-of: sigstore-https-trust
spec:
  parentRefs:
    - name: {{ gateway_name }}
      sectionName: {{ gateway_listener_prefix }}-rekor
  hostnames:
    - {{ rekor_fqdn }}
  rules:
    - matches:
        - path:
            type: PathPrefix
            value: /
      backendRefs:
        - name: {{ rekor_name }}
          port: {{ rekor_port }}
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: trust
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/part-of: sigstore-https-trust
spec:
  parentRefs:
    - name: {{ gateway_name }}
      sectionName: {{ gateway_listener_prefix }}-trust
  hostnames:
    - {{ trust_fqdn }}
  rules:
    - matches:
        - path:
            type: PathPrefix
            value: {{ trust_anchors_path }}
          method: GET
        - path:
            type: PathPrefix
            value: {{ trust_anchors_path }}
          method: HEAD
      backendRefs:
        - name: {{ trust_name }}
          port: {{ trust_port }}
