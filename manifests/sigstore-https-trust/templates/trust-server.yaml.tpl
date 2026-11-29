# Публикатор якорей `trust`: статический сервер, отдаёт ТОЛЬКО публичные файлы
# /anchors/<version>/ через GET/HEAD (nginx limit_except deny all для прочих
# методов; autoindex off). Якоря (публичные Fulcio root/intermediate X.509 PEM,
# ключ Rekor SPKI PEM) размещаются оператором при bootstrap из авторитетного
# хранилища; в этом коммите — только структура и заглушка манифеста, БЕЗ
# реальных корней/ключей (см. anchors/README.md).
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: trust-nginx-conf
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/part-of: sigstore-https-trust
data:
  nginx.conf: |
    worker_processes 1;
    events { worker_connections 256; }
    http {
      server {
        listen 80;
        server_name _;
        root /srv/anchors;
        autoindex off;
        location /anchors/ {
          alias /srv/anchors/;
          limit_except GET HEAD { deny all; }
          default_type application/octet-stream;
        }
        location / { return 404; }
      }
    }
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: trust-anchors
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/part-of: sigstore-https-trust
data:
  # Дерево версии/current-version (см. anchors/README.md): ConfigMap-ключи с "/"
  # разворачиваются при монтировании в подкаталоги — /srv/anchors/current-version
  # и /srv/anchors/v1/manifest.json. Реальные якоря (public Fulcio root/intermediate
  # X.509 PEM, Rekor SPKI PEM) подставляет оператор при bootstrap из авторитетного
  # хранилища; в Git реальных корней/ключей нет.
  current-version: |
    none
  v1/manifest.json: |
    {"version":"v1","anchors":[],"note":"populated at bootstrap from the authoritative private-Sigstore storage; see anchors/README.md and anchors/manifest.schema.json"}
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: trust
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/name: trust
    app.kubernetes.io/part-of: sigstore-https-trust
spec:
  replicas: 1
  selector:
    matchLabels:
      app.kubernetes.io/name: trust
  template:
    metadata:
      labels:
        app.kubernetes.io/name: trust
    spec:
      containers:
        - name: trust
          image: "{{ trust_image }}"
          ports:
            - containerPort: 80
              name: http
          volumeMounts:
            - name: anchors
              mountPath: /srv/anchors
              readOnly: true
            - name: nginx-conf
              mountPath: /etc/nginx/nginx.conf
              subPath: nginx.conf
              readOnly: true
      volumes:
        - name: anchors
          configMap:
            name: trust-anchors
        - name: nginx-conf
          configMap:
            name: trust-nginx-conf
---
apiVersion: v1
kind: Service
metadata:
  name: trust
  namespace: {{ namespace }}
  labels:
    app.kubernetes.io/name: trust
    app.kubernetes.io/part-of: sigstore-https-trust
spec:
  selector:
    app.kubernetes.io/name: trust
  ports:
    - name: http
      port: 80
      targetPort: http
      protocol: TCP
