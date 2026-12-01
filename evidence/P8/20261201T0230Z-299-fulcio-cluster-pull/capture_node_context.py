#!/usr/bin/env python3
"""Supplementary read-only capture for task #299 (no credential involved).

Collects: verification-context facts from the cluster node and proves that the
verification pull left nothing in the containerd image store / kubelet cache.
"""
import json
import subprocess
import sys

NODE = "root@192.168.194.38"

REMOTE = r"""
set -u
echo "=== NODE CONTEXT ==="
echo "hostname: $(hostname)"
echo "kernel: $(uname -r)"
echo "utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "containerd: $(containerd --version 2>/dev/null || echo n/a)"
echo "crictl: $(command -v crictl || echo absent)"
echo
echo "=== containerd image store, k8s.io namespace: fulcio/registry entries ==="
ctr -n k8s.io images ls 2>/dev/null | awk 'NR==1 || /fulcio|git.aiopslab.online/'
echo
echo "count of git.aiopslab.online images in k8s.io namespace: $(ctr -n k8s.io images ls 2>/dev/null | grep -c 'git\.aiopslab\.online' || true)"
echo "count of git.aiopslab.online images in any other namespace:"
for ns in $(ctr namespaces ls 2>/dev/null | awk '{print $2}'); do
  [ "$ns" = "k8s.io" ] && continue
  c=$(ctr -n "$ns" images ls 2>/dev/null | grep -c 'git\.aiopslab\.online' || true)
  echo "  $ns: $c"
done
echo
echo "=== registry endpoint reachability from this node (no auth, no credential) ==="
getent hosts git.aiopslab.online | head -1
curl -sS -o /dev/null -w "  /v2/ http=%{http_code} tls_verify_result=%{ssl_verify_result} connect=%{time_connect}s total=%{time_total}s ip=%{remote_ip}\n" --max-time 15 https://git.aiopslab.online/v2/
echo
echo "=== kube context used read-only for the mutation plan ==="
export KUBECONFIG=/etc/kubernetes/admin.conf
kubectl config current-context 2>/dev/null
kubectl version --short 2>/dev/null | tr '\n' ' ' ; echo
echo "--- sigstore/fulcio workload (unchanged) ---"
kubectl -n sigstore get deploy fulcio -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}{.spec.template.spec.containers[0].imagePullPolicy}{"\n"}{.spec.replicas}{"\n"}' 2>/dev/null
kubectl -n sigstore get pods -o wide --no-headers 2>/dev/null | awk '{print "  "$1, $2, $3, $4, $7, $6}'
echo "--- imagePullSecrets on the deployment ---"
kubectl -n sigstore get deploy fulcio -o jsonpath='{.spec.template.spec.imagePullSecrets}{"\n"}' 2>/dev/null
echo "--- cert-manager / trust anchors referencing fulcio ---"
kubectl -n sigstore get cm trust-anchors -o jsonpath='{.data}' 2>/dev/null | head -c 400; echo
kubectl get clusterissuer,certificate -A 2>/dev/null | head -12
echo
echo "=== node pull-config (does kubelet know the internal registry?) ==="
ls -1 /etc/containerd/certs.d/ 2>/dev/null || echo "  no /etc/containerd/certs.d"
grep -n "config_path" /etc/containerd/config.toml 2>/dev/null || echo "  registry config_path not set"
ls -1 /var/lib/kubelet/config.json 2>/dev/null || echo "  no /var/lib/kubelet/config.json (no node-level registry credential)"
"""


def main():
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", NODE, REMOTE],
                       capture_output=True, timeout=180)
    print(r.stdout.decode("utf-8", "replace"))
    if r.stderr.strip():
        print("--- stderr ---", file=sys.stderr)
        print(r.stderr.decode("utf-8", "replace")[:1500], file=sys.stderr)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
