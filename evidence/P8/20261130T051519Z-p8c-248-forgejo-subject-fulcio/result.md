# P8C #248 — реализация forgejo-subject в Fulcio и тесты выдачи на локальном стенде

Роль: engineer (`hermes-5.187.1.37-engineer`). База контракта: PR #243
(`45fbe2f3e155e1d46c29656396d2714bb7709a7b`), §43/§44. Офлайн-наряд: реализация
контракта `forgejo-subject` в реальном пути выдачи Fulcio + изолированный
локальный стенд на одноразовых ключах. Без обращения к рабочему issuer, без
прод-ключей, без dispatch/deploy/apply/push образа/правки lock/релиза.

## Вердикт

Реализован custom identity provider `forgejo-subject` в реальном пути выдачи
Fulcio (пакет `pkg/identity/forgejosubject` + связка с реестром/конфигом/
challenges). На изолированном стенде с одноразовыми ключами подтверждено:

- точный SAN выданного сертификата == `repo:aiopslab/otus-diplom:ref:refs/heads/main`
  (OtherName `1.3.6.1.4.1.57264.1.7`, без URI-конструирования);
- отказ в выдаче при: чужой подписи, неверных iss/aud/sub, отсутствующем или
  чужом workflow/workflow_ref, включая тот же sub для другого workflow;
- значения из тела запроса (CSR subject/SAN) НЕ подменяют подписанные claims.

Итог стенда: **10/10 PASS** (1 положительная + 8 негативных + 1 «тело не
подменяет»). Юнит-тесты контракта: 4/4 PASS. Интеграционные тесты реального пути:
3/3 PASS.

## Закреплённая версия Fulcio (из deployment-конфигурации)

- Образ: `ghcr.io/sigstore/fulcio:v1.10.2@sha256:79e6617a9b16e35e9743df3efd51dcc28777b36da49b7bf9940beb0ff79e809f`
  (источник — `manifests/sigstore/values.yaml`, `fulcio.server.image.version`).
- Исходники: tag `v1.10.2` → commit `e742ea2c686a11848fde01e8294297989117d167`.

## SHA кода

| Артефакт | SHA |
|---|---|
| Базовый commit Fulcio (v1.10.2) | `e742ea2c686a11848fde01e8294297989117d167` |
| Полный патч `forgejo-subject-fulcio.patch` (sha256) | `a39899c97dc8f8cf71c42b4d49681e104ff34be41e34c3af36c8c4c18849925f` |
| `pkg/identity/forgejosubject/principal.go` | `8f1155674a0efa27ffc417d02c2a93c028475bd17728606e0692ca06abb37a56` |
| `pkg/identity/forgejosubject/issuer.go` | `6b17ad9dc45333e23e1890738f53a9e97be4d13e3e93132dea2d1d93c8ecabc0` |
| `pkg/identity/forgejosubject/principal_test.go` | `70381d917c5c5e4b28a1147b64241f9c1cb20a76462a2f6ff3642b55fc15e4af` |
| `pkg/server/forgejosubject_issuance_test.go` | `25f24fbc8f91922d83ffcb649d7dee720fa7f7f6a75ebdcaeca55b0a7086c7de` |
| `hack/forgejo-stand/main.go` | `c925104d255057dce32bed97d441a547cb7025c23f55d36c24d9fa09e7f25d52` |
| `config-example.json` | `e81975bf654170db258f928d0fcc94beec05a292edd941f4833da13452e7c35d` |
| Выданный тестовый leaf (sha256) | `04d960f0524cb3e2fab1d40bfd28822c85ba490cf897577aa8252e16aab9de3b` |
Патч затрагивает (1187 вставок): `pkg/identity/forgejosubject/*` (новый),
`pkg/server/forgejosubject_issuance_test.go` (новый), `hack/forgejo-stand/*`
(новый), `pkg/config/config.go` (+16), `pkg/server/issuer_pool.go` (+3),
`pkg/challenges/challenges.go` (+3).

## Команды (воспроизводимо офлайн)

```bash
# исходники закреплённой версии + патч
git clone -b v1.10.2 https://github.com/sigstore/fulcio.git fulcio-v1.10.2
cd fulcio-v1.10.2 && git checkout e742ea2c686a11848fde01e8294297989117d167
git apply /path/to/portal/tools/forgejo-subject-fulcio/forgejo-subject-fulcio.patch

# юнит + интеграционные тесты (реальный путь выдачи, одноразовые ключи)
go test ./pkg/identity/forgejosubject/... ./pkg/server/ -run 'ForgejoSubject' -v

# сборка бинаря + изолированный стенд (отдельный процесс fulcio serve)
go build -o fulcio .
go build -o forgejo-stand ./hack/forgejo-stand
FULCIO_BIN=$PWD/fulcio STAND_OUT=/tmp/evidence ./forgejo-stand
```

Стенд сам генерирует одноразовые CA (root+intermediate) и OIDC issuer RSA-ключ,
поднимает OIDC discovery/JWKS, запускает `fulcio serve --ca fileca
--ct-log-url ""`, гоняет gRPC `CreateSigningCertificate` и проверяет SAN через
`cryptoutils` + `openssl x509 -noout -text`. Приватные ключи в evidence НЕ
сохраняются.

## Результаты

Стенд (`forgejo-stand`), 10/10 PASS:

```
[PASS] positive issuance SAN == repo:aiopslab/otus-diplom:ref:refs/heads/main
[PASS] REFUSE wrong signature
[PASS] REFUSE wrong iss
[PASS] REFUSE wrong aud
[PASS] REFUSE wrong sub
[PASS] REFUSE missing workflow
[PASS] REFUSE wrong workflow
[PASS] REFUSE missing workflow_ref
[PASS] REFUSE same sub, different workflow
[PASS] body-override: CSR CN/DNS ignored
```

Точный SAN выданного листа (`openssl-leaf.txt`):

```
X509v3 Subject Alternative Name: critical
    othername: 1.3.6.1.4.1.57264.1.7::repo:aiopslab/otus-diplom:ref:refs/heads/main
```

Расширения: issuer `1.3.6.1.4.1.57264.1.8`, subject `1.3.6.1.4.1.57264.1.24` =
`repo:aiopslab/otus-diplom:ref:refs/heads/main`. Отказы в `fulcio-stand.log.txt`
побайтно: `failed to verify id token signature`, `failed to match issuer URL …`,
`expected audience "sigstore" got […]`, `sub claim … does not match pinned
subject`, `workflow claim missing or does not match the pinned workflow`,
`workflow_ref claim missing or does not match the pinned workflow_ref`.

Юнит-тесты контракта (`test-transcript.txt`): 4/4 PASS (positive + wrong
sub/workflow/workflow_ref + missing/empty + конфиг без pin). Интеграционные
тесты реального пути: 3/3 PASS (positive, negative-таблица, body-does-not-override).

## Способ кодирования SAN (сверено с исходным кодом)

SAN кодируется как **OtherName** GeneralName (OID `1.3.6.1.4.1.57264.1.7`),
critical, значение — точный `sub` (UTF-8), через
`sigstore/cryptoutils.MarshalOtherNameSAN`. НЕ `cert.URIs` (что соответствует
§43 «без конструирования URI»). cosign v3.1.3 читает его через
`cryptoutils.GetSubjectAlternateNames` → `UnmarshalOtherNameSAN` и матчит
`--certificate-identity` точным равенством (`san == identity.Subject`),
`ValidateAndUnpackCert` корректно обрабатывает critical OtherName SAN
(удаляет `2.5.29.17` из `UnhandledCriticalExtensions`).

## Оставшиеся live-условия (НЕ в этом наряде, по sign-off)

1. **Независимый CT log (ctlog):** развернуть ctlog в контуре, получить
   доверенный публичный CT log key (SPKI/log ID/период, §41). В стенде CT
   отключён (`--ct-log-url ""`), SCT в выданном сертификате отсутствует.
2. **Live-выдача приватным Fulcio:** тот же конфиг (`Type: forgejo-subject` +
   `Subject`/`Workflow`/`WorkflowRef`), но с РЕАЛЬНЫМ issuer
   `https://git.aiopslab.online/api/actions` и РЕАЛЬНЫМИ trust anchors #222
   (root/intermediate). В стенде — одноразовые ключи и локальный issuer.
3. **Rekor/TUF + cosign bundle:** keyless verify со SCT/Rekor proof поверх
   закреплённого root; в стенде не выполняется (нужен ctlog + rekor live).
4. **Правка deployment-манифеста:** `manifests/sigstore/fulcio-config.yaml` /
   `values.yaml` — `Type: github-workflow` → `forgejo-subject` + поля
   `Subject`/`Workflow`/`WorkflowRef`; `fulcio.server.image.version` уже
   `v1.10.2@sha256:79e6617a…`. Это мутация прода, отдельный sign-off.
5. **Live proof-run:** разрешённый keyless прогон на main без релиза/push/apply,
   с сохранением run URL/SHA, digest, публичного bundle/leaf/chain, SCT
   закреплённым CT key, Rekor proof. Токен не публиковать.

`oidc_trust_confirmed` остаётся `false`. Гейт fail-closed; выдача приватного
Fulcio для требуемого SAN разрешена только после sign-off на конкретную
мутацию.

## Дифф этого наряда

- `portal/tools/forgejo-subject-fulcio/` — реализация + патч + тесты + стенд
  (носители кода, не поведение прода).
- `evidence/P8/<ts>-p8c-248-forgejo-subject-fulcio/` — свидетельства
  (test-transcript, openssl-leaf, fulcio-stand.log, issued-leaf, config-stand).

Без dispatch/sign/apply/push образа/записи lock/мутации прода.
