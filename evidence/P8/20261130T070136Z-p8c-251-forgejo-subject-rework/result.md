# P8C #251 — устранение ложного PASS и воспроизведение стенда из патча PR #249

Роль: engineer (`hermes-5.187.1.37-engineer`). Исполнение замечаний офлайн-ревью
https://git.aiopslab.online/aiopslab/otus-diplom/pulls/249#issuecomment-14657 в
существующей ветке #249 (исходный SHA `31185b147caa888fb8795aed1609bf6661e41ae2`).
Без нового PR, без цепочки ревью, без рабочего issuer/ключей, без
dispatch/deploy/apply/push образа/правки lock/релиза. oidc_trust_confirmed=false.

## Замечания ревью и как они закрыты

| № | Замечание ревью | Закрытие |
|---|---|---|
| 1 | `main.go:173–181` отбрасывает ответ CSR и объявляет CN/DNS ignored при любом успешном RPC (ложный PASS) | `verifyCSRLeaf` разбирает возвращённый leaf и требует ровно один OtherName SAN == закреплённому subject, без CN/DNS/URI (cryptoutils + openssl). |
| 2 | `:161–169` считает отказом любую ошибку, включая транспортную | `classifyRefusal` по gRPC status-коду: InvalidArgument/Unauthenticated/PermissionDenied → отказ; Unavailable/DeadlineExceeded/не-gRPC → FAIL; nil (неожиданный успех) → FAIL. Юнит-тест `TestClassifyRefusal`. |
| 3 | Интеграционный тест проверяет leaf, но не подтверждает отдельный процесс | Стенд запускает `fulcio serve` отдельным процессом (pid виден в протоколе) и разбирает именно CSR-leaf. |
| 4 | patch добавляет main.go на 377 строк, зеркало — 398 (рецепт ≠ исходник) | Патч пересобран; `git apply` на e742ea2c даёт побайтно идентичные 6 файлов зеркала. |
| 5 | Убрать `os.Exit` до deferred cleanup (строка 201) | `main()` = `os.Exit(run())`; cleanup (kill child + удаление ключей) в defer внутри `run()`, выполняется на любом пути. |
| 6 | Проверить именно CSR-leaf и ожидаемые коды отказа; исключить транспорт из PASS | см. 1–2; в протоколе виден `code=InvalidArgument` для отказов. |
| 7 | Проверить отдельное несовпадение workflow_ref при правильном workflow | Добавлен негативный кейс `wrong workflow_ref (correct workflow)`. |
| 8 | Приложить свежий протокол из точного патча; поправить README (`-run ForgejoSubject` пропускает unit principal) | README исправлен: unit без фильтра + отдельно `-run TestForgejoSubject`. Протокол — `stand-protocol.txt` из чистой копии `git apply`. |

## Ключевые SHA

| Артефакт | SHA |
|---|---|
| Базовый commit Fulcio (v1.10.2) | `e742ea2c686a11848fde01e8294297989117d167` |
| Патч `forgejo-subject-fulcio.patch` (sha256) | `5d9a5cc489eda59eac28c0d323eb92ff78a667f6aef43fa1dc8b19bad103c713` |
| `hack/forgejo-stand/main.go` | `2d65aea7b8c00ba9576b6c73788bbff5196808a9f9cf011604046e97599446d1` |
| `hack/forgejo-stand/main_test.go` (новый) | `2cd8e63527035ce1db76b4976e89eb055fdb74aa89db2fb7e10ffa7ad1c58291` |
| `pkg/identity/forgejosubject/principal.go` | `8f1155674a0efa27ffc417d02c2a93c028475bd17728606e0692ca06abb37a56` |
| `pkg/identity/forgejosubject/issuer.go` | `6b17ad9dc45333e23e1890738f53a9e97be4d13e3e93132dea2d1d93c8ecabc0` |
| `pkg/identity/forgejosubject/principal_test.go` | `70381d917c5c5e4b28a1147b64241f9c1cb20a76462a2f6ff3642b55fc15e4af` |
| `pkg/server/forgejosubject_issuance_test.go` | `25f24fbc8f91922d83ffcb649d7dee720fa7f7f6a75ebdcaeca55b0a7086c7de` |

## Команды (воспроизводимо офлайн)

```bash
export PATH=$PATH:/usr/local/go/bin:/root/go/bin
git clone -b v1.10.2 https://github.com/sigstore/fulcio.git fulcio-v1.10.2
cd fulcio-v1.10.2 && git checkout e742ea2c686a11848fde01e8294297989117d167
git apply /path/to/portal/tools/forgejo-subject-fulcio/forgejo-subject-fulcio.patch

# побайтная сверка: 6 файлов зеркала == git apply (ALL IDENTICAL)
for f in hack/forgejo-stand/main.go hack/forgejo-stand/main_test.go \
         pkg/identity/forgejosubject/issuer.go pkg/identity/forgejosubject/principal.go \
         pkg/identity/forgejosubject/principal_test.go pkg/server/forgejosubject_issuance_test.go; do
  cmp -s "$f" "/path/to/portal/tools/forgejo-subject-fulcio/$f" && echo "IDENTICAL $f" || echo "DIFFER $f"
done

# юнит без фильтра (все principal/issuer/Embed/Name), exit 0
go test ./pkg/identity/forgejosubject/... -v

# стенд-юнит (classifyRefusal: отказ vs транспорт), exit 0
go test ./hack/forgejo-stand/ -v

# целевые интеграционные server-тесты, exit 0
go test ./pkg/server/ -run 'TestForgejoSubject' -v

# сборка + стенд в отдельном процессе
go build -o fulcio .
go build -o forgejo-stand ./hack/forgejo-stand
FULCIO_BIN=$PWD/fulcio STAND_OUT=/tmp/evidence ./forgejo-stand
```

## Коды выхода

| Прогон | Exit |
|---|---|
| `go test ./pkg/identity/forgejosubject/... -v` (unit, без фильтра) | 0 |
| `go test ./hack/forgejo-stand/ -v` (classifyRefusal) | 0 |
| `go test ./pkg/server/ -run 'TestForgejoSubject' -v` | 0 |
| Стенд (`forgejo-stand`, полный) | 0 (ALL PASS) |
| Стенд с принудительным отказом (openssl вне PATH) | 1 (SOME CHECKS FAILED), child killed, workdir удалён |

## Протокол стенда (полный, 11/11)

```
[PASS] positive issuance SAN == repo:aiopslab/otus-diplom:ref:refs/heads/main — OtherName SAN == ... (cryptoutils + openssl)
[PASS] REFUSE wrong signature — expected refusal: code=InvalidArgument
[PASS] REFUSE wrong iss — expected refusal: code=InvalidArgument
[PASS] REFUSE wrong aud — expected refusal: code=InvalidArgument
[PASS] REFUSE wrong sub — expected refusal: code=InvalidArgument
[PASS] REFUSE missing workflow — expected refusal: code=InvalidArgument
[PASS] REFUSE wrong workflow — expected refusal: code=InvalidArgument
[PASS] REFUSE missing workflow_ref — expected refusal: code=InvalidArgument
[PASS] REFUSE wrong workflow_ref (correct workflow) — expected refusal: code=InvalidArgument
[PASS] REFUSE same sub, different workflow — expected refusal: code=InvalidArgument
[PASS] body-override: CSR-leaf is single OtherName (no CN/DNS) — CSR-leaf: single OtherName SAN == ..., no CN/DNS/URI (cryptoutils + openssl)
```

CSR-leaf (`openssl-csr-leaf.txt`): `Subject:` пустой, единственный SAN —
`othername: 1.3.6.1.4.1.57264.1.7::repo:aiopslab/otus-diplom:ref:refs/heads/main`,
CN/DNS отсутствуют, строка `attacker` не встречается (0 вхождений).

## Демонстрация «на неуспехе завершить child и удалить ключи»

Принудительный отказ (openssl убран из PATH):
- exit code = 1 (`SOME CHECKS FAILED`),
- дочерний `fulcio serve` завершён (`ps` не находит pid),
- временный workdir с одноразовыми ключами удалён.

## Оставшиеся live-условия (НЕ в этом наряде)

1. Независимый CT log (SPKI/log ID, §41).
2. Live-выдача приватным Fulcio с реальным issuer + trust anchors #222.
3. Rekor/TUF + cosign bundle.
4. Правка deployment-манифеста (`Type: forgejo-subject`).
5. Live proof-run.

`oidc_trust_confirmed=false`. Гейт fail-closed; выдача только после sign-off на мутацию.
