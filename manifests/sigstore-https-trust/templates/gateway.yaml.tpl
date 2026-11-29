# Gateway HTTPS-маршрута private Sigstore (Envoy Gateway, GatewayClass `eg`).
# ТОЛЬКО HTTPS (порт 443). Три listener'а с ТОЧНЫМИ hostname: неизвестный host
# не привязывается ни к одному listener и не попадает в backend.
# TLS terminate на gateway; certificateRef -> Secret `sigstore-tls`.
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata:
  name: {{ gateway_name }}
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/part-of: sigstore-https-trust
spec:
  gatewayClassName: {{ gateway_class }}
  listeners:
    - name: {{ gateway_listener_prefix }}-fulcio
      port: {{ gateway_port }}
      protocol: HTTPS
      hostname: {{ fulcio_fqdn }}
      tls:
        mode: Terminate
        certificateRefs:
          - kind: Secret
            name: {{ tls_secret }}
      allowedRoutes:
        namespaces:
          from: Same
    - name: {{ gateway_listener_prefix }}-rekor
      port: {{ gateway_port }}
      protocol: HTTPS
      hostname: {{ rekor_fqdn }}
      tls:
        mode: Terminate
        certificateRefs:
          - kind: Secret
            name: {{ tls_secret }}
      allowedRoutes:
        namespaces:
          from: Same
    - name: {{ gateway_listener_prefix }}-trust
      port: {{ gateway_port }}
      protocol: HTTPS
      hostname: {{ trust_fqdn }}
      tls:
        mode: Terminate
        certificateRefs:
          - kind: Secret
            name: {{ tls_secret }}
      allowedRoutes:
        namespaces:
          from: Same
