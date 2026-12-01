# P8C #324 — ограниченный diff и откат к реальному pre-state (ПОДГОТОВЛЕН, НЕ ПРИМЕНЁН)

Роль: engineer. Наряд #323, п.3: «При разрыве с live подготовить ограниченный diff/откат к
реальному pre-state (image, pull-настройки, RBAC, Jobs, ключ/дерево), **не применять его**.»

**Состояние: подготовлено и проверено на согласованность с рендером; в кластер ничего не
отправлялось.** Ни `kubectl apply`, ни `kubectl patch`, ни `delete`, ни `rollout` не
выполнялись. Причина, по которой полный рендер неприменим, — `13-render-vs-live-divergence.txt`
и `manifests/sigstore/ct-enable/README.md`: он подменил бы образ и снял pull-креденшл.

## 0. Закреплённый pre-state (цель отката)

| Объект / поле | Значение | Чем закреплено |
|---|---|---|
| `Deployment/fulcio` revision | `2` | `10-live-rollback-anchors.txt` |
| pod-template sha256 | `a8bbe6526cd4a08b91e59812d018e17b296858dac70450f3df0e1b1d3e271db4` | там же |
| образ | `git.aiopslab.online/aiopslab/fulcio:v1.10.2@sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` | там же |
| `imagePullSecrets` | `fulcio-registry-pull` (pod-level) | `08` |
| args | `--ct-log-url=` пусто, `initContainers: []` | `08`, `13` |
| `ConfigMap/fulcio-config` | `config.json` sha256 `e39bece171465ad30daaef8850c3ee84858be568da2a53f6bd76388fc8d1a145` | `10` |
| `ConfigMap/trust-anchors` | 5 ключей, sha256 по каждому — в `10` | `10` |
| CT-объекты / ключ журнала | отсутствуют; Secret `ctlog-secret` нет | `10` |
| Trillian | общий `trillian-logserver.sigstore:8091`, CT-дерева нет | `08`, `10` |
| Rekor | `treeID=2285622714593126149`, `treeSize=1` | `10` |

## 1. Что именно затронул бы ограниченный diff

Всё перечисленное — **производные** от того же рендера (`03-render-after.yaml`), но взяты
пообъектно, а не «весь рендер целиком».

### 1.1 Fulcio — одна хирургическая правка (`15-limited-fulcio-patch.json`)

```json
[ {"op":"replace","path":"/spec/template/spec/containers/0/args",
   "value":[ "... --ct-log-url=http://ctlog.sigstore.svc/sigstorescaffolding", "... --config-path=/etc/fulcio-config/config.json" ]},
  {"op":"add","path":"/spec/template/spec/initContainers",
   "value":[ <check-ctlog-health: curlimages/curl@sha256:935d9100…> ]} ]
```

Так делается потому, что `kubectl patch` меняет **только** args и initContainers, а
`image`, `imagePullSecrets`, `strategy` остаются живыми. Правка стратегии, лейблов и
`securityContext` не требуется — они уже совпадают.

### 1.2 Fulcio config — `ConfigMap/fulcio-config`

`config.json` = `manifests/sigstore/ct-enable/fulcio-config.forgejo-subject.json` (побайтно
равен рендеру, проверено `04-render-assertions.txt` (42/42)): `Type: forgejo-subject` + три литерала;
`IssuerURL`/`ClientID` не меняются. Правка `data.config.json` — точечная, Secret не
участвует.

### 1.3 CT — 12 объектов (`14-limited-ct-objects.yaml`)

| Kind | Имя | Зачем |
|---|---|---|
| ServiceAccount | `ctlog`, `ctlog-createtree`, `sigstore-ctlog-createctconfig` | кто запускает ctfe и Jobs |
| Role / RoleBinding | `ctlog-cm-operator`, `ctlog-secret-operator` | право создать `ctlog-config` и ключ |
| ConfigMap | `ctlog-config` | адрес Trillian + префикс журнала |
| Job | `sigstore-ctlog-createctconfig`, `ctlog-createtree` | создать ключ журнала и дерево |
| Deployment | `ctlog` | ctfe, `ct_server:v0.7.40@sha256:b3f5962d…` |
| Service | `ctlog` | `80 → 6962` |

Исключено намеренно: `sigstore-rekor-createtree` (уже есть в контуре, 35 ч, к CT не относится),
а также Fulcio/Rekor/Trillian/прочие SA и Secret.

### 1.4 Ключ журнала и дерево — создаются **внутри** кластера, не в Git

`Job/sigstore-ctlog-createctconfig` создаёт дерево в общем Trillian (`--trillian-server=trillian-logserver.sigstore:8091`,
`--log-prefix=sigstorescaffolding`) и кладёт ключ/конфиг в Secret `ctlog-secret` +
публичный ключ в `ctlog-public-key` (`--pubkeysecret`). В git эти байты не попадают и
инженером не копируются: Secret не читаются.

### 1.5 Публикация якоря `ctlog` — **отдельный допуск**, в этот diff не входит

`ConfigMap/trust-anchors` + `docs/architecture/trust-anchors/v1/*` + пересчёт
`v1.manifest.json` меняются только после появления реального SPKI журнала. Anchors в #324 не
трогались (наряд запрещает), сейчас роли `ctlog` в контуре нет (`07`).

## 2. Порядок применения (подготовлен, НЕ выполнялся)

```
# предпосылки: отдельный допуск на мутацию; окно; pull-секрет остаётся на месте
1) kubectl apply -f evidence/.../14-limited-ct-objects.yaml      # RBAC, CM, Jobs, Deployment, Service
2) дождаться Complete у Job/sigstore-ctlog-createctconfig, затем Job/ctlog-createtree
3) kubectl patch configmap fulcio-config -n sigstore --type merge -p "$(config.json из 1.2)"
4) kubectl patch deployment fulcio -n sigstore --type json -p "$(15-limited-fulcio-patch.json)"
5) проверить: pod Ready, --ct-log-url непустой, гейт check-ctlog-health прошёл,
   GET http://ctlog.sigstore.svc/sigstorescaffolding/ct/v1/get-roots отвечает
```

Шаги 3 и 4 меняют `fulcio-config` и pod-template → rollout; ожидаемая новая revision `3`,
новый pod-template hash. Образ при этом **не меняется** (`f268bfac…`).

## 3. Откат именно к этому pre-state (подготовлен, НЕ выполнялся)

```
1) kubectl patch deployment fulcio -n sigstore --type json -p \
   '[{"op":"replace","path":"/spec/template/spec/containers/0/args","value":[<args из 08 с пустым --ct-log-url>]},
     {"op":"remove","path":"/spec/template/spec/initContainers"}]'
2) kubectl patch configmap fulcio-config -n sigstore --type merge -p \
   '{"data":{"config.json":"<байты sha256 e39bece1…>"}}'
3) kubectl delete -f evidence/.../14-limited-ct-objects.yaml        # CT workload/RBAC/CM
4) НЕ удалять: Secret ctlog-secret / ctlog-public-key и уже созданное дерево Trillian
   — они сохраняются как доказательство и как источник для повторного запуска.
5) НЕ трогать: rekor (treeID 2285622714593126149, treeSize 1), trust-anchors, fulcio-registry-pull
```

**Критерий успешного откатa** (машинно проверяемый, не «на глаз»):

- pod-template sha256 снова `a8bbe6526cd4a08b91e59812d018e17b296858dac70450f3df0e1b1d3e271db4`;
- `--ct-log-url=` пуст, `initContainers: []`;
- `config.json` sha256 снова `e39bece171465ad30daaef8850c3ee84858be568da2a53f6bd76388fc8d1a145`;
- `kubectl get all,cm,role,rolebinding,sa -A | grep -i ctlog` пуст;
- `trust-anchors` — те же 5 ключей с теми же sha256;
- образ по-прежнему `f268bfac…`, `imagePullSecrets: fulcio-registry-pull` на месте.

Ключ журнала и дерево Trillian при откате **сохраняются**: удаление ключа сделало бы
невозможной проверку уже выданных SCT, а дерево — часть публичной истории. Если потребуется
полная зачистка, это отдельное решение владельца с предварительной выгрузкой доказательств.

## 4. Чего в этом diff'е нет и почему

| Исключено | Причина |
|---|---|
| образ Fulcio из рендера (`ghcr.io/sigstore/fulcio@79e6617a…`) | подменил бы единственный образ с провайдером `forgejo-subject` |
| отсутствие `imagePullSecrets` | сняло бы pull-креденшл приватного registry; SA `fulcio` его не восстанавливает |
| `spec.strategy` из рендера (`null`) | не относится к предмету, дрейф существующего релиза |
| остальные 29 документов рендера (Rekor, Trillian, чужие SA) | контур уже их несёт; полный upgrade запрещён нарядом |
| anchors `ctlog`, verifier/tools-пины | отдельные предметы допуска |

## За владельца:

1. Ограниченный diff строится пообъектно из рендера, а Fulcio правится JSON-patch'ем —
   иначе невозможно сохранить живой образ и pull-настройки.
2. Ключ журнала и дерево Trillian при откате сохраняются, а не удаляются.
3. Публикация якоря `ctlog` и правка verifier/tools-пинов — отдельные допуски, в этот
   diff не включены.
4. Критерий откатa — совпадение sha256 pod-template и `config.json`, а не визуальная проверка.

**Не применено.** Применение и откат требуют отдельного допуска владельца на мутацию
production; в #324 они не запрашиваются и не выполнялись.
