#!/bin/sh
# ЕДИНСТВЕННЫЙ исполняемый источник инвентаризации отката приватного Sigstore.
#
# Роль: engineer. Наряд #192 (rework #184 по review-191.md). Подключается через
# `.` (source) ДВУМЯ потребителями — инвентаризацией rollback.md §3 и
# каноническим скриптом rollback-residue-check.sh (§7). Списки НЕ дублируются
# нигде больше (review-191: «один исполняемый источник inventory»).
#
# Задаёт ТОЛЬКО переменные; прямого вывода и `exit` нет, поэтому безопасен для
# source. При исполнении напрямую (`sh rollback-inventory.sh`) просто задаёт
# переменные и завершается — как источник inventory он НЕ выполняет проверок.

RELEASE="${RELEASE:-sigstore}"
NS="${NS:-sigstore}"
KUBECTL="${KUBECTL:-kubectl}"
LABEL="app.kubernetes.io/instance=${RELEASE}"

# ИМЕНОВАННЫЕ объекты (bootstrap.md §4/§5): Secret — с типом `secret/`, иначе
# `kubectl get "$obj"` трактует голое имя как ТИП ресурса (review-189 п.3).
NAMED_SECRETS="secret/fulcio-server-secret secret/fulcio-root-key secret/rekor-signer"
NAMED_OBJECTS="deploy/fulcio deploy/rekor svc/fulcio svc/rekor svc/trillian-logserver svc/trillian-logsigner svc/trillian-mysql"
# Типы ресурсов для label-выборки — ОБЩИЕ для §3 и §7 (НЕ переопределять ниже).
INVENTORY_KINDS="deploy statefulset svc ingress secret configmap pvc job sa role rolebinding"
