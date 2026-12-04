#!/usr/bin/env bash
# Deploy the C6 otel stack into ps-otel (the only namespace this study modifies).
# Fail-closed pre-checks: reserved-node/placement rule and node memory.
set -euo pipefail
cd "$(dirname "$0")/.."
LOG=logs/deploy_$(date -u +%Y%m%dT%H%M%SZ).log
exec > >(tee -a "$LOG") 2>&1
echo "## deploy start $(date -u +%FT%TZ)"
MY_NODES="node-08"
echo "## placement check: sock-shop catalogue / boutique productcatalogservice nodes"
BAD=$( { kubectl get pods -n sock-shop --no-headers -o custom-columns=N:.metadata.name,NODE:.spec.nodeName | awk '$1 ~ /^catalogue-[0-9a-z]+-[0-9a-z]{5}$/ {print $2}';
         kubectl get pods -n boutique --no-headers -o custom-columns=N:.metadata.name,NODE:.spec.nodeName | awk '$1 ~ /^productcatalogservice-/ {print $2}'; } | sort -u)
echo "nodes hosting reserved workloads: $BAD"
for n in $MY_NODES; do
  if echo "$BAD" | grep -qx "$n"; then echo "STOP: $n hosts a reserved workload"; exit 2; fi
done
echo "## node memory"
kubectl top nodes --no-headers | tee /dev/stderr | awk -v mine="$MY_NODES" '
  BEGIN {n=split(mine, a, " "); for (i=1;i<=n;i++) m[a[i]]=1}
  {gsub("%","",$5); lim = ($1 in m) ? 87 : 90; if ($5+0 >= lim) {print "STOP: node " $1 " memory " $5 "%"; bad=1}}
  END {exit bad}'
kubectl apply -f manifests/00-ns-rbac.yaml
kubectl create configmap prometheus-rules -n ps-otel --from-file=paper-s-otel.yml=locked/paper-s-otel.rules.yml --dry-run=client -o yaml \
  | kubectl label --local -f - app.kubernetes.io/part-of=paper-s-otel -o yaml | kubectl apply -f -
kubectl apply -f manifests/30-prometheus-ksm.yaml
kubectl apply -f manifests/20-collector.yaml
kubectl apply -f manifests/10-app.yaml
kubectl create configmap loadgen-script -n ps-otel --from-file=loadgen.py=manifests/loadgen.py \
  --from-file=loadgen-requirements.txt=manifests/loadgen-requirements.txt --dry-run=client -o yaml \
  | kubectl label --local -f - app.kubernetes.io/part-of=paper-s-otel -o yaml | kubectl apply -f -
kubectl delete pod -n ps-otel paper-s-prober --ignore-not-found --wait=true
kubectl apply -f manifests/40-load-prober.yaml
echo "## deploy applied $(date -u +%FT%TZ)"
