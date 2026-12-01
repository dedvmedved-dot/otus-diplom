#!/bin/bash
# Task #304 rollback (< 2 min target). Prepared BEFORE the mutation, executed
# only on a rollback trigger. Removes only what this order created.
export KUBECONFIG=/etc/kubernetes/admin.conf
set -u
T0=$(date +%s)
echo "=== ROLLBACK START $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

echo "--- 1. rollout undo deployment/fulcio ---"
if kubectl -n sigstore rollout undo deployment/fulcio; then
  echo "undo: submitted"
else
  echo "undo: FAILED -> applying saved pre-manifest /root/299-mut/fulcio-deploy-pre.yaml"
  kubectl -n sigstore apply -f /root/299-mut/fulcio-deploy-pre.yaml || echo "apply-fallback: FAILED"
fi

echo "--- 2. wait for rollback rollout ---"
kubectl -n sigstore rollout status deployment/fulcio --timeout=300s
RS=$?

echo "--- 3. delete only the Secret created by this order ---"
kubectl -n sigstore delete secret fulcio-registry-pull --ignore-not-found

echo "--- 4. confirm pre-state ---"
kubectl -n sigstore get deploy fulcio -o jsonpath='revision={.metadata.annotations.deployment\.kubernetes\.io/revision}{"\n"}'
kubectl -n sigstore get deploy fulcio -o jsonpath='image={.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n sigstore get deploy fulcio -o jsonpath='imagePullSecrets=[{.spec.template.spec.imagePullSecrets[*].name}]{.spec.template.spec.imagePullSecrets}{"\n"}'
kubectl -n sigstore get pods -l app.kubernetes.io/name=fulcio -o wide --no-headers
kubectl -n sigstore get pod -l app.kubernetes.io/name=fulcio -o jsonpath='imageID={..imageID}{"\n"}'
kubectl -n sigstore get secret fulcio-registry-pull 2>&1 | head -1

T1=$(date +%s)
echo "=== ROLLBACK END $(date -u +%Y-%m-%dT%H:%M:%SZ) duration=$((T1-T0))s rollout_rc=$RS ==="
