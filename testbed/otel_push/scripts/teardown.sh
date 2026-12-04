#!/usr/bin/env bash
# C6 teardown (post-run): delete the ps-otel namespace (all C6 objects incl. the results PVC; PV reclaim = Delete) and
# verify it is gone. Touches nothing outside ps-otel.
cd "$(dirname "$0")/.."
{
echo "== $(date -u +%FT%TZ) kubectl delete namespace ps-otel"
kubectl delete namespace ps-otel --wait=true --timeout=15m
echo "rc=$? at $(date -u +%FT%TZ)"
kubectl get ns ps-otel 2>&1
kubectl get pv "${RESULTS_PV:?set RESULTS_PV to the name of the results volume}" 2>&1
} 2>&1 | tee logs/teardown.log
