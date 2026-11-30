# P8C #257 — воспроизводимый OCI manifest Fulcio (rework #254 в PR #255)

Исправление замечаний архитектурного ревью #256 к PR #255: закреплены staging,
путь context, платформа, параметры экспортера и время экспорта; показано
совпадение digest двух чистых сборок; экстрактор переписан на проверку хешей и
точного entrypoint в конечном COPY-слое. Без registry push, deploy/apply,
правки production values/lock и dispatch. oidc_trust_confirmed=false.

## Итог (одной строкой)

Две независимые чистые сборки (`--no-cache`, без общего кеша) дали **один и тот
же** manifest digest `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168`;
smoke-тест бинаря из образа — **11/11 PASS, exit=0**. Рецепт воспроизводим.

## ЗАМЕНА КАНДИДАТА (digest изменился)

| | Значение | Статус |
|---|---|---|
| Старый manifest (PR #255, без закреплённого времени) | `sha256:b50e6ce847b28e9dc5df331e9833560ff535933624b6372209ad4768b3bd5f70` | **ЗАМЕНЁН — НЕ воспроизводимый** (config.created/history = время сборки) |
| Новый manifest (этот PR, время закреплено) | `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` | **Кандидат — воспроизводимый** |

`config.created` старого образа был `2026-11-30T10:07:49.786940699Z` (момент
сборки) и совпадал с `history[].created` — детерминизма не было. Новый образ
закрепляет `SOURCE_DATE_EPOCH=1795372193` (время коммита `e742ea2c`), поэтому
`config.created` и `history[].created` всех buildkit-шагов == `2026-11-22T18:29:53Z`.
Бинарь при этом **не изменился** (SHA `e4c88e6c…`, см. ниже) — изменились только
метаданные времени. Старый digest больше не является кандидатом воспроизводимого
рецепта.

## Закреплённые входные данные

| Артефакт | Значение |
|---|---|
| Ветка-база наряда | `engineer/248-forgejo-subject-fulcio` (`d846a1f3…`) |
| Исходники Fulcio (tag/commit) | `v1.10.2` / `e742ea2c686a11848fde01e8294297989117d167` |
| Принятый патч (staged-diff SHA) | `5d9a5cc489eda59eac28c0d323eb92ff78a667f6aef43fa1dc8b19bad103c713` |
| Builder-образ | `golang:1.27.3-trixie@sha256:af1bfc2614ebb1dbd31af514b78740fd678850e76498762b425ecee4c5c6ea80` |
| Runtime-образ | `gcr.io/distroless/static-debian13:nonroot@sha256:aafe993665bf6200db38a02c11a9351e782a84b6a45e7f33b6695638c88e3931` |
| Платформа | `linux/amd64` |
| Frontend | `dockerfile.v0` (buildkitd v0.34.0) |
| Экспортер | `type=oci` + `rewrite-timestamp=true` |
| `SOURCE_DATE_EPOCH` | `1795372193` (= `2026-11-22T18:29:53Z`, время коммита `e742ea2c`) |

## Провенанс (исправленный staging)

```bash
git clone -b v1.10.2 https://github.com/sigstore/fulcio.git fulcio-src
cd fulcio-src && git checkout e742ea2c686a11848fde01e8294297989117d167
git apply --index /path/to/forgejo-subject-fulcio.patch   # НЕ `git apply` без --index

# проверка провенанса: индекс НЕ пуст
git rev-parse HEAD                                        # == e742ea2c…
git diff --cached | sha256sum                             # == 5d9a5cc4…
```

`git apply` без `--index` оставлял индекс пустым (`git diff --cached` ==
`e3b0c44…`, хеш пустого ввода), что ломало проверку провенанса. `--index`
стейджит патч, и `git diff --cached` даёт закреплённый хеш `5d9a5cc4…`.

## Сборка (воспроизводимая, две чистые сборки)

```bash
# из корня fulcio-src (context = '.', НЕ 'fulcio-src')
buildctl build \
  --frontend dockerfile.v0 \
  --local context=. \
  --local dockerfile=<repo>/portal/tools/forgejo-subject-fulcio \
  --opt filename=Containerfile \
  --opt target=deploy \
  --opt platform=linux/amd64 \
  --opt build-arg:SOURCE_DATE_EPOCH=1795372193 \
  --output type=oci,dest=fulcio-candidate-oci.tar,rewrite-timestamp=true \
  --metadata-file=build-meta.json \
  --progress=plain \
  --no-cache
```

## Доказательство воспроизводимости (две чистые сборки)

| | Build 1 | Build 2 |
|---|---|---|
| manifest digest | `sha256:f268bfac…bd45168` | `sha256:f268bfac…bd45168` |
| config digest | `sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3` | `sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3` |
| config.created | `2026-11-22T18:29:53Z` | `2026-11-22T18:29:53Z` |
| history[].created set | `{1970-01-01T00:00:00Z, 2026-11-22T18:29:53Z}` | idem |

**`DIGESTS MATCH: reproducible`** — см. `build/digest-comparison.txt`,
`build/build-1-meta.json`, `build/build-2-meta.json` (обе metadata сохранены),
`build/build-{1,2}-manifest.json` / `-config.json` / `-index.json`.

## Результат сборки (новый кандидат)

| Артефакт | Значение |
|---|---|
| Image digest (manifest) | `sha256:f268bfac475259d2fcfc120eca9b0c775522c139e39a623ba8eda1856bd45168` |
| Config digest | `sha256:2db217daab5c16b926ef389b0bdad1ded813008f66e3a6624fca81a94c3260b3` |
| Бинарь `fulcio-server` SHA | `e4c88e6cd641ddc7f54af9d10f9c9b021515065533f12cff54506779d12faa72` (не изменился) |
| Бинарь (file) | ELF 64-bit, statically linked, GoVersion go1.27.3, linux/amd64 |
| Платформа | linux/amd64 |

## Экстрактор (исправленный)

`extract-fulcio-binary.py` больше не доверяет digest из JSON и не берёт первое
suffix-совпадение от базы. Теперь он:
- пересчитывает sha256 manifest/config/каждого слоя и сверяет с заявленными;
- проверяет платформу (index.json + config: linux/amd64);
- берёт entrypoint из config и требует точный регулярный файл в **конечном**
  COPY-слое (последний слой deploy-стадии); entrypoint в нескольких слоях или
  отсутствующий → ошибка (exit ≠ 0).

Прогон на новом образе: `digests_verified=true`, `binary_layer_index=13` (последний
из 14 слоёв), платформа linux/amd64. См. `smoke/extract.json`.

## Smoke-тест бинаря из образа (новый кандидат)

```bash
./portal/tools/forgejo-subject-fulcio/smoke-test.sh \
    /tmp/fulcio-257/build-1.tar \
    /root/fulcio-v1.10.2 \
    evidence/P8/<ts>-p8c-257-fulcio-reproducible/smoke
```

Протокол (`smoke/stand-stdout.txt`, `stand-exit.txt` = `exit=0`):
```
  [PASS] positive issuance SAN == repo:aiopslab/otus-diplom:ref:refs/heads/main
  [PASS] REFUSE wrong signature
  [PASS] REFUSE wrong iss
  [PASS] REFUSE wrong aud
  [PASS] REFUSE wrong sub
  [PASS] REFUSE missing workflow
  [PASS] REFUSE wrong workflow
  [PASS] REFUSE missing workflow_ref
  [PASS] REFUSE wrong workflow_ref (correct workflow)
  [PASS] REFUSE same sub, different workflow
  [PASS] body-override: CSR-leaf is single OtherName (no CN/DNS)
===============
ALL PASS (11/11)
```

## Что НЕ сделано (границы наряда)

- Нет registry push / mirror (образ только локально).
- Нет deploy/apply, правки production values.lock / images.lock / lock-файлов.
- Нет рабочего issuer и dispatch; OIDC issuer в smoke-тесте — одноразовый
  in-process (127.0.0.1).
- Слои и приватные ключи НЕ коммитятся (только сертификаты, логи, метаданные).
- oidc_trust_confirmed=false (живая выдача — отдельный sign-off).

## Свидетельства в этом каталоге

- `result.md` — этот файл.
- `build/provenance.txt`, `build/digest-comparison.txt` — провенанс и сравнение.
- `build/build-{1,2}-meta.json` — metadata ОБЕИХ чистых сборок.
- `build/build-{1,2}-{manifest,config,index}.json` — манифесты/конфиги/индексы.
- `smoke/` — протокол smoke-теста на новом кандидате (stand-stdout.txt,
  extract.json, binary-*.txt, config.json, issued-leaf*.pem, openssl-*.txt,
  stand-exit.txt — только сертификаты и логи, без приватных ключей).
- Исправленные рецепт/скрипты: `portal/tools/forgejo-subject-fulcio/` —
  `Containerfile`, `extract-fulcio-binary.py`, `README.md`, `repro-build.sh`.
