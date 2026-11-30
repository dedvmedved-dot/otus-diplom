# P8C #281 — офлайн-передача точного OCI-кандидата Fulcio издателю (Tier 1)

Проверка, что точный OCI-кандидат Fulcio можно передать издателю **без пересборки**:
найден исходный OCI layout/archive, на локальной копии **без сети** подтверждён
digest манифеста и замыкание ссылок на config/layers по digest и размеру.

Это НЕ повтор проверки маршрута #275 и НЕ повтор листа допуска #279. Без registry
push, dispatch, apply, замены или live-выдачи. `oidc_trust_confirmed=false`.

## Входные данные наряда

| Артефакт | Значение |
|---|---|
| Кандидат (наряд/PR #255) | commit `55747eb7909bd6a87ec0aa76756bedbc4ad7ce6b` (rework #254, воспроизводимый manifest) |
| Принятый лист допуска #261 | commit `ba561a00be3e5677724fccc9e53d4c4e26530e7b` |
| Требуемый digest манифеста | `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` |

## Источник OCI layout/archive

Исходный OCI-архив кандидата — это тар-архив OCI layout, полученный сборкой
`buildctl … --output type=oci,dest=…` из наряда #257 (рецепт из коммита `55747eb`).
Он лежит на локальной ФС узла сборки (НЕ в git — слои не коммитятся):

| Файл | sha256 | Размер |
|---|---|---|
| `/tmp/fulcio-257/build-1.tar` | `c43b543d7a7eb26ee02a60fda214f1c88a255f4a94c0bec7877dc3933da722c6` | 25394688 |
| `/tmp/fulcio-257/build-2.tar` | `c43b543d7a7eb26ee02a60fda214f1c88a255f4a94c0bec7877dc3933da722c6` | 25394688 |

`build-1.tar` == `build-2.tar` (байт-в-байт, одинаковый sha256) — две независимые
чистые сборки дали один архив, т.е. кандидат воспроизводим.

Для контраста: `/tmp/fulcio-candidate-oci.tar` (`c4860561…`) — **ЗАМЕНЁННЫЙ**
не-воспроизводимый образ (`b50e6ce8…`, незакреплённое время), не является
кандидатом.

## Проверка на локальной копии БЕЗ сети

Все команды — чистые локальные операции над файлами (tar / sha256sum /
`python3 hashlib`), без registry и сетевых обращений. Структура архива
(полный вывод в `artifacts.txt`):

```
oci-layout                          {"imageLayoutVersion":"1.0.0"}
index.json                          manifest digest=sha256:f268bfac… size=4130 platform=linux/amd64
blobs/sha256/<manifest>             f268bfac… (4130 байт)
blobs/sha256/<config>               2db217da… (3023 байта)
blobs/sha256/<layer0..13>           14 слоёв (от 77 байт до 24 494 895 байт)
```

Команда проверки (скрипт закоммичен как `verify_oci.py`, прогоны — в
`verify-build1.txt` / `verify-build2.txt`):

```bash
tar xf /tmp/fulcio-257/build-1.tar -C b1
python3 verify_oci.py b1   # 47 проверок, все PASS, exit=0
```

## Результат (47 проверок, exit=0 на ОБОИХ архивах)

| Проверка | Результат |
|---|---|
| `oci-layout` version | `1.0.0` — PASS |
| index.json → manifest descriptor (digest+size) | `f268bfac…`, 4130 — PASS |
| **digest манифеста (пересчитан)** | `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` — **СОВПАДАЕТ** |
| размер манифеста == descriptor | 4130 == 4130 — PASS |
| config closure (digest+size) | `2db217da…`, 3023 — PASS |
| layer closure (14 слоёв, digest+size) | 14/14 — PASS |
| diff_ids closure (uncompressed == config.rootfs.diff_ids) | 14/14 — PASS |
| платформа | linux/amd64 — PASS |
| entrypoint | `/usr/local/bin/fulcio-server` — PASS |

Сводка прогонов: `TOTAL_CHECKS=47 FAILED=0 ALL_PASS=True`,
`MANIFEST_DIGEST_VERIFIED=True`, `CONFIG_CLOSURE_VERIFIED=True`,
`LAYER_CLOSURE_VERIFIED=True`, `DIFF_ID_CLOSURE_VERIFIED=True`, exit=0 (build-1 и build-2).

Дополнительное подтверждение «точного кандидата»: бинарь, извлечённый из
финального COPY-слоя архива, имеет sha256
`e4c88e6cd641ddc7f54af9d10f9c9b021515065533f12cff54506779d12faa72` — **совпадает**
с зафиксированным в evidence кандидата (`smoke/binary-sha256.txt`, коммит `55747eb`).

## Вердикт

**ПЕРЕДАЧА ВОЗМОЖНА.** Исходный OCI layout/archive кандидата доступен локально,
самодостаточен (`oci-layout` + `index.json` + все 16 blobs), digest манифеста
совпадает с требуемым `sha256:f268bfac…`, замыкание ссылок на config и все 14
слоёв по digest и размеру (и по uncompressed diff_id) замкнуто. Точный кандидат
можно передать издателю (напр. `skopeo copy oci-archive:/tmp/fulcio-257/build-1.tar`
в целевой registry) **без пересборки**.

## Границы наряда (соблюдены)

- Нет registry push / mirror / dispatch / apply / замены / live-выдачи.
- Слои и приватные ключи НЕ коммитятся — в репозиторий попали только текстовые
  evidence и скрипт-проверятель (`verify_oci.py`, только stdlib).
- `oidc_trust_confirmed=false` (живая выдача — отдельный sign-off).

## Свидетельства в этом каталоге

- `result.md` — этот файл.
- `verify_oci.py` — воспроизводимый проверятель (stdlib hashlib/json/gzip/tarfile).
- `verify-build1.txt`, `verify-build2.txt` — полные протоколы прогонов (exit=0).
- `artifacts.txt` — источник архива (пути, sha256, размеры), `tar tf`, `oci-layout`,
  `index.json`, сверка бинаря.

## NEW SHA

`NEW SHA: EXTERNAL_POST_COMMIT_VALUE — VERIFY BY CONNECTOR`
(значение фиксируется после коммита внешним отчётом).
