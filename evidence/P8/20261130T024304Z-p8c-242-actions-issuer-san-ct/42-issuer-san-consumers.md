# 42 — Issuer/SAN во всех потребителях (P8C #242, п.2)

Роль: engineer. Согласованное изменение workflow, шаблона и verifier на точный
Actions issuer и буквальный SAN. Никакого regex, никакой диагностической ветки,
никакого ослабления гейта.

## Три потребителя и их состояние

| Потребитель | Файл | До | После (этот PR) |
|---|---|---|---|
| workflow | `.forgejo/workflows/p8c-portal-forgejo-release.yml` | issuer `https://git.aiopslab.online`; identity URI `…/.forgejo/workflows/…@refs/heads/main`; tools `32a38ea…` | issuer `https://git.aiopslab.online/api/actions`; identity `repo:aiopslab/otus-diplom:ref:refs/heads/main`; tools `365464c3…` |
| шаблон | `portal/tools/p8c-portal-forgejo-release.yml.template` (tools #179) | уже точный issuer/SAN (со #165/#169) | без изменений (закреплён tools pin) |
| verifier | `portal/tools/forgejo_lock_gate.py` (tools #179) | уже точный issuer/SAN (со #165/#169) | без изменений (закреплён tools pin) |

Шаблон и verifier уже несли точные значения в отревизованной ветке #165–#179
(`architect/180-review`, head `b2463d5`); этот PR переносит отревизованный workflow
в активную ветку и закрепляет его на tools pin `365464c3…` (не на устаревший
`32a38ea…`).

## Что изменено в workflow (относительно базы #239)

Принята отревизованная структура workflow #165–#179 (admission barrier,
`keyless-trust-check`, `--signing-config`/`--trusted-root`, observed workflow blob),
с наложением принятых pins #239:

| Поле | Значение |
|---|---|
| `OIDC_ISSUER` | `https://git.aiopslab.online/api/actions` |
| `WORKFLOW_IDENTITY` | `repo:aiopslab/otus-diplom:ref:refs/heads/main` |
| `OIDC_AUDIENCE` | `sigstore` |
| `PINNED_SOURCE_SHA` | `18d15a28ee3d9102e3611a6b540953059d2363d5` |
| `PINNED_TOOLS_SHA` | `365464c39e9244414a01ce9dd8d1beefd6cadf46` |
| `PINNED_SOURCE_TREE_SHA256` | `a77b600b34ebe567164eafb58d26c9fd95024f216e06687179c7ee651d9a6d18` |
| checkout (8 вхождений) | `https://data.forgejo.org/actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683` |
| `GO_VERSION` / `GO_SHA256` | `1.27.4` / `7226736c2339719cda28fbf3a54d71aa63bcefe376e98cef00034268dab24840` |

В workflow закреплены буквальные проверки:
`[[ ${{ env.WORKFLOW_IDENTITY }} == "repo:aiopslab/otus-diplom:ref:refs/heads/main" ]]`
и `[[ ${{ env.OIDC_AUDIENCE }} == "sigstore" ]]` (STOP до push/sign при несовпадении).
Owner-supplied placeholders (`FULCIO_URL`, `REKOR_URL`, `PRIVATE_TRUST_ROOT_SHA256`,
`PRIVATE_SIGNING_CONFIG_SHA256`) остаются `<…_OWNER_SUPPLIED>` — не выдумываются.

## Синтаксис workflow (офлайн-проверка)

YAML разобран; 109 выражений `${{ }}` сбалансированы; 4 jobs (`admission`,
`preflight`, `release`, `test`); release-permissions `contents:read`,
`packages:write`, `id-token:write` (OIDC только у release). Триггер `on` читается
PyYAML 1.1 как bool — известная причуда, не дефект.

## Пересчёт зависимых pins (п.2)

Изменение blob workflow меняет защищённый policy pin (repo secret
`POLICY_WORKFLOW_SHA`). Новые значения workflow blob:

| Величина | Значение |
|---|---|
| Workflow blob (git `hash-object`) | `2739e2eebe5651ddafaa0049f9766e91fb687350` |
| Workflow file sha256 | `937c69e807db97d1c662385426e1645e1acb17fefc71761aa1b4343385e288d8` |

`POLICY_WORKFLOW_SHA` обновляется ВЛАДЕЛЬЦЕМ (repo secret, не в Git) и только для
этого согласованного workflow, после слияния PR. Tools pin и source/tree pins —
закреплены в blob (пересчитаны выше); независимого изменения policy pin в обход
workflow не выполняется.

## Вердикт п.2 (частично)

Issuer/SAN во всех потребителях — согласованы и офлайн-проверены. Выдача точного
SAN приватным Fulcio (custom identity provider) — подготовлена как конфигурация в
§43, реализация выдачи — на live-этапе.
