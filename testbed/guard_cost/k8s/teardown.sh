#!/bin/bash
# C7 teardown (PROTOCOL.md 10): delete OUR namespace only, wait until it is gone, and confirm nothing of ours remains on
# the reserved node. Appends to ../logs/teardown.log
cd "$(dirname "$0")/.."
NODE=node-06
{
echo "=== $(date -u +%FT%TZ) teardown"
kubectl get namespace ps-bench --no-headers 2>&1
kubectl get pv -o wide 2>&1 | grep -E 'ps-bench|NAME' || true
kubectl delete namespace ps-bench --wait=true --timeout=600s 2>&1
echo "--- after delete $(date -u +%FT%TZ)"
kubectl get namespace ps-bench 2>&1
kubectl get pv 2>&1 | grep ps-bench || echo "no PV bound to ps-bench"
echo "--- pods on $NODE"
kubectl get pods -A -o wide --field-selector spec.nodeName=$NODE 2>&1
kubectl get pods -A -o wide --field-selector spec.nodeName=$NODE --no-headers 2>&1 | grep -c ps-bench || true
kubectl top node $NODE 2>&1
} | tee -a logs/teardown.log
