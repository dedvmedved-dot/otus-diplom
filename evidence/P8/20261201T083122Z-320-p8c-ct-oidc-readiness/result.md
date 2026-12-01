# P8C #320 — evidence: готовность CT/SCT и OIDC к первой подписи Portal MVP

UTC runid `20261201T083122Z`. Роль: engineer. Наряд #319 (commit `e13c3f0`), задача #320.

## Границы (что читалось и что нет)

| Действие | Статус |
|---|---|
| Чтение Deployment/ConfigMap/Service/Pod/Gateway/HTTPRoute/SecurityPolicy (sigstore, все ns — инвентарь) | выполнено, read-only |
| Чтение Secret (любых) | **НЕ выполнялось**; из Secret взято только имя `ctlog-public-key`/`ctlog-secret` из рендера chart'а |
| Выдача сертификата, `cosign sign`, `cosign attest` | **НЕ выполнялось** |
| Запуск workflow, dispatch, push образа, deploy/apply/helm upgrade | **НЕ выполнялось** |
| Применение подготовленного diff | **НЕ выполнялось** |
| Слияние #308, изменение защиты `main`, прав | **НЕ выполнялось** (405 из #317 не пересматривался) |

## Файлы

| Файл | Содержимое |
|---|---|
| `10-live-contour.txt` | сводка по живым объектам: образ/args/revision Fulcio, поды, Rekor, CM `fulcio-config`, инвентарь 25 workload'ов (нет ctlog), Service'ы, CM `trust-anchors` с ролями и сверкой sha256 байт↔манифест, openssl по опубликованным CA |
| `11-live-https-oidc-registry.txt` | Gateway/HTTPRoute/listeners, имена TLS-Secret (только имена), OIDC discovery, анонимные запросы к registry |
| `12-live-https-probe.txt` | `GET /healthz` через HTTPS-маршрут с node-01 → 403 RBAC для fulcio/rekor/trust |
| `13-repo-pins.txt` | зафиксированные SHA репозитория, digest Portal из evidence #231, identity/issuer в `main` vs принятый контракт, происхождение патча `forgejo-subject`, база патчей |
| `14-portal-namespace.txt` | инвентарь ns `portal`: приложения Portal нет, живёт только кластер CNPG `portal-db` |
| `20-offline-render-verify.txt` | офлайн-проверка подготовленного diff и отката: `RESULT=PASS checks=32 failed=0` |
| `raw/p8c320/*.json` | сырые `kubectl -o json` снимки центральных объектов (Fulcio/Rekor Deployment, CM `fulcio-config`, CM `trust-anchors`) — без Secret |
| `raw/p8c320/inventory-compact.txt` | компактный вид инвентаря (workload'ы/pods/services/namespaces); полные JSON-дампы этих четырёх объектов не коммитились — они воспроизводятся `harness/capture-live-10.sh`, а их полное содержимое отражено в `10-live-contour.txt` |
| `21-fresh-clone-verify.txt` | проверка из чистого single-branch клона ветки тем же harness'ом: `RESULT=PASS checks=32 failed=0` |
| `harness/*` | скрипты сбора и проверки (воспроизводимость) |

## Как воспроизвести

```bash
# живые снимки (нужен доступ к кластеру; читает только несекретное)
scp harness/capture-live-10.sh root@<node>:/tmp/ && ssh root@<node> 'bash /tmp/capture-live-10.sh'
python3 harness/summarize_live.py <raw-dir>            # → 10-live-contour.txt
bash harness/probe-https-registry-11.sh                # → 11/12
bash harness/capture-repo-pins-13.sh                   # → 13

# офлайн-проверка подготовленного diff (кластер не нужен)
bash manifests/sigstore/ct-enable/verify_ct_enable.sh  # → 20, RESULT=PASS
```

## Результат

- Вердикт: **NOT_READY** (B1 — нет CT/SCT; B2 — не активирован `forgejo-subject`,
  требуется SAN выдачи), digest Portal — **NOT_VERIFIED**.
- Готово: OIDC issuer, Fulcio/Rekor/Trillian, публикация якорей (3/3 MATCH),
  HTTPS-маршруты, образ Fulcio с провайдером `forgejo-subject`.
- Подготовлено и офлайн-проверено (не применено): `320a` (CT) и `320b` (SAN),
  откат обоих проверен обратным применением.
- Найдено дополнительно: sigstore origins отдают 403 вне `10.244.0.0/16`
  (политика default Deny) — позиция подписывающей стороны должна быть допущена
  отдельно; в кластере нет pod'а Forgejo-runner'а, поэтому позиция не наблюдаема.

Подробности — `docs/p8/320-ct-oidc-readiness.md`.
