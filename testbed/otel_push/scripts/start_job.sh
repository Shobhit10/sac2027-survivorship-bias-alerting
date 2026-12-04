#!/usr/bin/env bash
# Build the driver ConfigMap and start a driver Job in ps-otel.
# Usage: start_job.sh <plan.json> <tl_scale> <job_name> <results_subdir> <configmap_name> [clear_stop_note]
# clear_stop_note: only after the operator reviewed a recorded STOP (no | or " characters); empty otherwise.
set -euo pipefail
cd "$(dirname "$0")/.."
PLAN=${1:?plan}; SCALE=${2:?scale}; JOB=${3:?job}; SUB=${4:?subdir}; CM=${5:?configmap}; CLR=${6:-}
case "$CLR" in *"|"*|*\"*) echo "clear_stop_note must not contain | or \""; exit 2;; esac
kubectl create configmap "$CM" -n ps-otel --from-file=driver_otel.py=scripts/driver_otel.py \
  --from-file=analyze_otel.py=scripts/analyze_otel.py --from-file=inj_otel.sh=scripts/inj_otel.sh \
  --from-file=plan.json="$PLAN" --dry-run=client -o yaml \
  | kubectl label --local -f - app.kubernetes.io/part-of=paper-s-otel -o yaml | kubectl apply -f -
sed -e "s/__THRESH__/0.15/" -e "s/__TL_SCALE__/$SCALE/" -e "s|__CLEAR_STOP__|$CLR|" -e "s/name: ps-otel-driver, namespace/name: $JOB, namespace/" \
    -e "s#{name: RESULTS, value: /results}#{name: RESULTS, value: /results/$SUB}#" \
    -e "s/configMap: {name: ps-otel-driver}/configMap: {name: $CM}/" \
    manifests/60-driver-job.template.yaml > "logs/rendered_${JOB}.yaml"
grep -E "name: $JOB|RESULTS|TL_SCALE|THRESH|OWN_NODES|CLEAR_STOP|configMap" "logs/rendered_${JOB}.yaml"
kubectl apply -f "logs/rendered_${JOB}.yaml"
echo "started $JOB $(date -u +%FT%TZ)"
