# cert-manager: штатная автоматическая выдача/продление TLS для ТОЧНЫХ SAN.
# issuerRef — РАЗРЕШЁННЫЙ issuer (из ответа владельца); пустой => plan STOP.
# Закрытые ключи создаёт cert-manager и держит в штатном Secret `sigstore-tls`;
# в Git они не попадают. НЕ использовать TLS CA как Fulcio CA.
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: sigstore-tls
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/part-of: sigstore-https-trust
spec:
  secretName: {{ tls_secret }}
  dnsNames:
    - {{ fulcio_fqdn }}
    - {{ rekor_fqdn }}
    - {{ trust_fqdn }}
  duration: {{ tls_duration }}
  renewBefore: {{ tls_renewBefore }}
  privateKey:
    algorithm: ECDSA
    size: 256
    rotationPolicy: Always
  usages:
    - digital signature
    - server auth
  issuerRef:
    name: {{ issuer_name }}
    kind: {{ issuer_kind }}
    group: {{ issuer_group }}
