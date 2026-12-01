#!/usr/bin/env python3
"""Produce the two minimal patches for P8C #320 from the approved baseline.

Baseline: manifests/sigstore/values.yaml of commit 2dcc9dd (blob 37ad5534…,
sha256 4a9106a4…) — the approved sigstore spec (#188/#190/#225).
Outputs unified diffs with repo-relative a/ b/ labels, applyable with
`git apply` on a worktree that carries the baseline file.
"""
import subprocess, sys, pathlib

BASE = "manifests/sigstore/values.yaml"
src = pathlib.Path(sys.argv[1]).read_text()
outdir = pathlib.Path(sys.argv[2])
outdir.mkdir(parents=True, exist_ok=True)


def sub(text, old, new, what):
    if old not in text:
        sys.exit(f"baseline does not contain the expected block for {what}:\n{old}")
    if text.count(old) != 1:
        sys.exit(f"block for {what} is not unique ({text.count(old)} occurrences)")
    return text.replace(old, new)


# ---------------------------------------------------------------- patch A: CT
ct_fulcio_old = """  # Внутренний CT log Fulcio отключён (приватный контур без CT).
  ctlog:
    enabled: false
"""
ct_fulcio_new = """  # Внутренний CT log Fulcio ВКЛЮЧЁН (P8C #320, patch 320a): Fulcio обязан
  # получать SCT — без него штатная keyless-верификация cosign v3.1.3
  # (IgnoreSCT=false) отказывает. Имена ниже собираются в --ct-log-url
  # (helper fulcio.ctlog.url) и должны совпадать с log-prefix createctconfig.
  ctlog:
    name: ctlog
    namespace:
      name: sigstore
    createctconfig:
      logPrefix: sigstorescaffolding
"""

ct_args_old = """    args:
      certificateAuthority: fileca
      # Без CT: Fulcio НЕ отправляет сертификаты в CT log (private contour).
      disable_ct_log: true
"""
ct_args_new = """    args:
      certificateAuthority: fileca
      # CT ВКЛЮЧЁН (P8C #320, patch 320a): сертификат обязан нести SCT.
      # Пустой --ct-log-url (текущее состояние контура) оставлял сертификат
      # без SCT, что делает keyless-verify невозможным.
      disable_ct_log: false
"""

# the fulcio subchart reads init from the top of the fulcio block, right after
# `createcerts`; insert an explicit `init.enabled: true` before `ctlog:`
ct_init_anchor_old = """  createcerts:
    # review-187 п.3: createcerts генерирует СВОЙ одноуровневый CA и перезаписал бы
"""
ct_init_block_new = """  # health-gate перед стартом Fulcio: curl ЖДЁТ доступности CT log, поэтому
  # rollout не поднимется с непустым --ct-log-url и мёртвым CT (fail-closed).
  # Образ curl закреплён digest'ом в chart default (curlimages/curl@sha256:935d9100…).
  init:
    enabled: true
  createcerts:
    # review-187 п.3: createcerts генерирует СВОЙ одноуровневый CA и перезаписал бы
"""

ct_top_old = """ctlog:
  enabled: false
"""
ct_top_new = """# CT log (ctfe) — отдельный сервис в том же namespace sigstore (единый NS
# контура, см. комментарий выше). createctconfig создаёт дерево в ОБЩЕМ
# Trillian и ключ журнала; публичный SPKI попадает в Secret `ctlog-public-key`
# и должен быть опубликован как роль `ctlog` в anchors (см. README, шаг 4).
ctlog:
  enabled: true
  namespace:
    create: false
    name: sigstore
  forceNamespace: sigstore
  trillian:
    namespace: sigstore
    logServer:
      name: trillian-logserver
      portRPC: 8091
  createctconfig:
    fulcioURL: "http://fulcio.sigstore.svc"
"""

a = src
a = sub(a, ct_fulcio_old, ct_fulcio_new, "fulcio.ctlog")
a = sub(a, ct_init_anchor_old, ct_init_block_new, "fulcio.init")
a = sub(a, ct_args_old, ct_args_new, "fulcio.server.args.disable_ct_log")
a = sub(a, ct_top_old, ct_top_new, "top-level ctlog")

# ------------------------------------------- patch B: forgejo-subject issuer
san_old = """      OIDCIssuers:
        "https://git.aiopslab.online/api/actions":
          IssuerURL: "https://git.aiopslab.online/api/actions"
          ClientID: "sigstore"
          Type: "github-workflow"
"""
san_new = """      OIDCIssuers:
        "https://git.aiopslab.online/api/actions":
          IssuerURL: "https://git.aiopslab.online/api/actions"
          ClientID: "sigstore"
          # P8C #320, patch 320b: выдача на provider `forgejo-subject`
          # (реализован в образе Fulcio @sha256:f268bfac…, см. #248/#255/#304).
          # `github-workflow` не принимает Forgejo-токен (нет job_workflow_ref)
          # и не выдаёт требуемый SAN. Три пина ниже — подписанные claims
          # id_token Forgejo Actions, проверяемые точным равенством.
          Type: "forgejo-subject"
          Subject: "repo:aiopslab/otus-diplom:ref:refs/heads/main"
          Workflow: "p8c-portal-forgejo-release.yml"
          WorkflowRef: "aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main"
"""

b = sub(src, san_old, san_new, "fulcio.config.contents issuer") if False else sub(src, san_old, san_new, "fulcio.config.contents issuer")

for name, content in (("320a-ct-enable.patch", a), ("320b-fulcio-forgejo-subject.patch", b)):
    tmp = pathlib.Path("/tmp") / (name + ".new")
    tmp.write_text(content)
    diff = subprocess.run(
        ["diff", "-u", "--label", "a/" + BASE, "--label", "b/" + BASE, sys.argv[1], str(tmp)],
        capture_output=True, text=True).stdout
    (outdir / name).write_text(diff)
    print(f"{name}: {len(diff.splitlines())} diff lines")
