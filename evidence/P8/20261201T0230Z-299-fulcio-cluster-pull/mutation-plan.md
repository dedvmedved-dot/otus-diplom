# План замены и откатa — Fulcio v1.10.2 (кандидат `f268bfac…`), #299

Статус: **план, НЕ выполнен.** Мутация требует отдельного sign-off владельца
(§7). Pull-читаемость проверена на `node-01` (#299, `result.md`, 23/23 PASS, exit 0).

Цель: перевести `sigstore/fulcio` с апстрим-образа
`ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a…` на собранный и опубликованный
`git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`.

---

## 1. Исходное состояние (снято read-only, 2026-12-01T02:31Z)

| Объект | Значение |
|---|---|
| `sigstore/deploy/fulcio` | образ `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16…`, `imagePullPolicy: IfNotPresent`, `replicas: 1`, `revision 1` |
| `imagePullSecrets` | не задан |
| Под | `fulcio-85c6d44b4d-5m7ml 1/1 Running`, node-01 |
| `securityContext` | `runAsNonRoot: true`, `runAsUser: 65533` |
| Аргументы | `serve --port=5555 --grpc-port=5554 --ca=fileca --fileca-key … --fileca-key-passwd $(PASSWORD) --ct-log-url= --config-path=/etc/fulcio-config/config.json` |
| Тома | `fulcio-config` (CM), `oidc-info` (kube-root-ca.crt), `fulcio-cert` (secret `fulcio-server-secret`) |
| Registry-креды на узлах | отсутствуют: `/etc/containerd/certs.d` нет, `config_path=''`, `/var/lib/kubelet/config.json` нет |
| TLS к registry с узла | публичный CA, `ssl_verify_result=0` — доп. CA не нужен |
| Остальной sigstore | rekor / rekor-redis / trillian-logserver / trillian-logsigner / trillian-mysql / trust — `1/1 Running` |

## 2. Кандидат (проверен в #299)

- digest манифеста `sha256:f268bfac…45168`, тег `v1.10.2` указывает на него же;
- config `sha256:2db217da…3260b3`: `amd64/linux`, `User=65532`,
  `Entrypoint=/usr/local/bin/fulcio-server`, `Cmd=["serve"]`;
- 14 слоёв, все digest+size сверены с узла;
- **отличия от текущего образа, требующие явного принятия владельцем:**
  1. `User=65532` в образе против `runAsUser: 65533` в поде (в рантайме действует
     `runAsUser: 65533`; секреты проецируются с правами 0444 — читаемость сохраняется);
  2. single-arch `amd64` против multi-arch index апстрима (в кластере только x86_64);
  3. образ пере-собран из исходников с `forgejo-subject`-патчем (#281/#283) —
     меняется формирование subject/SAN, это и есть цель замены, но это и есть
     источник регрессионного риска;
  4. `--ct-log-url=` остаётся пустым: Certificate Transparency **не включается**
     этой мутацией (SCT-цепочка остаётся `NOT PROVEN`, `oidc_trust_confirmed=false`).

## 3. Точная мутация (2 объекта, namespace `sigstore`)

Мутация №1 — Secret с read-only registry-креденшелом для kubelet (значение
доставляется файлом, **не** через argv/лог):

```bash
# на узле/хосте, где лежит kredenshel-файл mode 600; значение токена в argv не попадает
python3 - <<'PY' > /root/299-mut/fulcio-pull-secret.yaml
import json, base64
tok = open('/run/299-mut/pull.token').read().strip()
cfg = {"auths": {"git.aiopslab.online": {"username": "gitaiopslab",
       "password": tok, "auth": base64.b64encode(f"gitaiopslab:{tok}".encode()).decode()}}}
print(json.dumps({"apiVersion":"v1","kind":"Secret","type":"kubernetes.io/dockerconfigjson",
 "metadata":{"name":"fulcio-registry-pull","namespace":"sigstore"},
 "data":{".dockerconfigjson": base64.b64encode(json.dumps(cfg).encode()).decode()}}, indent=2))
PY
kubectl -n sigstore apply -f /root/299-mut/fulcio-pull-secret.yaml
```

Мутация №2 — замена образа + подключение pull-secret (одним стратегическим patch,
`revision` станет 2):

```bash
kubectl -n sigstore patch deployment fulcio --type=strategic -p '{
  "spec": {"template": {"spec": {
    "imagePullSecrets": [{"name": "fulcio-registry-pull"}],
    "containers": [{"name": "fulcio",
      "image": "git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168"}]}}}}'
```

Ничего другого не меняется: аргументы, пробы, тома, `securityContext`, ConfigMap
`fulcio-config`, `trust-anchors`, cert-manager объекты, rekor/trillian/trust,
Portal — без изменений. `imagePullPolicy` остаётся `IfNotPresent` (при digest-пине
это безопасно: при отсутствии образа он будет скачан).

## 4. Предпроверки перед мутацией (все read-only)

| # | Проверка | Критерий |
|---|---|---|
| P1 | Повторный pull-verify на `node-01` | 23/23 PASS, exit 0 |
| P2 | Тот же verify на `node-02` и `node-03` | PASS (нужно, т.к. под может уехать на любой узел) |
| P3 | Бэкап состояния | `kubectl -n sigstore get deploy fulcio -o yaml > /root/299-mut/fulcio-deploy-pre.yaml`; `revision=1`; список секретов namespace сохранён |
| P4 | Registry-доступность с узлов | `/v2/` 401 за <1 c, TLS verify 0 |
| P5 | `kubectl -n sigstore get pods` | все `1/1 Running` до начала окна |

## 5. Проверка после мутации (критерии успеха, окно 10 мин)

1. `kubectl -n sigstore rollout status deploy/fulcio --timeout=300s` → success;
2. `kubectl -n sigstore get pod -l app.kubernetes.io/name=fulcio -o jsonpath='{..imageID}'`
   содержит `git.aiopslab.online/aiopslab/fulcio@sha256:f268bfac…`;
3. `kubectl -n sigstore exec … -- /bin/sh -c 'wget -qO- localhost:5555/healthz'` либо
   проверка `/healthz` через `svc/fulcio` → 200;
4. логи пода: нет `fatal`/`panic`, сервер слушает 5555/5554/2112;
5. `kubectl -n sigstore get deploy fulcio -o jsonpath='{.metadata.annotations.deployment\.kubernetes\.io/revision}'` = 2;
6. `trust-anchors` и `fulcio-tls` без изменений (сверка sha256 до/после).

Выдача сертификата (`/api/v1/signingCert`) в эту мутацию **не входит** — это
отдельная операция «выдача», запрещённая нарядом #299; проверка OIDC-цепочки
остаётся `NOT VERIFIED`, `oidc_trust_confirmed=false`.

## 6. Откат (триггеры и процедура)

Триггеры немедленного откатa: `rollout status` не завершился за 300 c;
`CrashLoopBackOff` / `ImagePullBackOff` дольше 180 c; под не становится `Ready`
(пробы `/healthz`); `fatal`/`panic` в логах; 5xx от `svc/fulcio`.

```bash
# 1) вернуть прежний ReplicaSet (revision 1): образ ghcr…79e6617a, imagePullSecrets пусто
kubectl -n sigstore rollout undo deployment/fulcio
kubectl -n sigstore rollout status deployment/fulcio --timeout=300s
# 2) убрать добавленный секрет
kubectl -n sigstore delete secret fulcio-registry-pull --ignore-not-found
# 3) если undo недоступен — восстановить сохранённый манифест P3
kubectl -n sigstore apply -f /root/299-mut/fulcio-deploy-pre.yaml
# 4) подтвердить откат
kubectl -n sigstore get pod -l app.kubernetes.io/name=fulcio -o jsonpath='{..imageID}'
```

Откат не затрагивает данные: Fulcio использует `fileca` в секрете
`fulcio-server-secret`; замена образа не меняет CA/ключи, поэтому выпущенные
сертификаты остаются валидными. Ожидаемое время откатa — < 2 мин.

## 7. Запрос sign-off (владельцу, отдельной задачей)

Прошу подтвердить ровно две мутации в namespace `sigstore` кластера `pak-portal`:

1. создание Secret `sigstore/fulcio-registry-pull` (`kubernetes.io/dockerconfigjson`,
   read-`package` доступ `gitaiopslab` к `aiopslab/fulcio`);
2. strategic patch `deployment/fulcio`: образ →
   `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`,
   `imagePullSecrets: [fulcio-registry-pull]`.

Отдельно прошу подтвердить принятие четырёх отличий из §2.1–2.4 (в частности
`User=65532` против `runAsUser: 65533` и отсутствие CT-включения).

Не входит в запрос: выдача сертификатов, включение CT, изменение Portal, dispatch,
изменение trust-anchors, любые действия вне `sigstore/fulcio`.
