#!/bin/bash
# C7 launch (run from WSL): record what runs on the reserved node, (re)create the harness ConfigMap and start a Job.
#   bash launch.sh <job-name> <plan-file> <deadline-seconds>
set -euo pipefail
cd "$(dirname "$0")"
JOB=$1; PLAN=$2; DEADLINE=$3
NODE=node-06
TS=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p ../logs
kubectl get pods -A -o wide --field-selector spec.nodeName=$NODE > ../logs/node_pods_${TS}_${JOB}.txt
kubectl top node $NODE > ../logs/node_top_${TS}_${JOB}.txt 2>&1 || true
kubectl -n ps-bench create configmap c7-harness \
  --from-file=../harness/gen_rules.py --from-file=../harness/exporter.py --from-file=../harness/supervisor.py \
  --from-file=../harness/plan_p0.json --from-file=../harness/plan_main.json \
  --from-file=../src_rules/v2c_paper-s-rq4.rules.yml --from-file=../src_rules/locked_v1.1_paper-s-rq4.rules.yml \
  --dry-run=client -o yaml | kubectl apply -f -
PROMS=""
port=19500
for i in A0 A B C D; do
  l=$(echo $i | tr 'A-Z' 'a-z')
  PROMS+="      - name: prom-$l
        image: quay.io/prometheus/prometheus:v3.13.2-distroless@sha256:64f71bb84e03c855948418b0fc5dea53e9543d8e3fc9931598f583805507f05e
        args: [\"--config.file=/shared/$i/prometheus.yml\", \"--storage.tsdb.path=/shared/$i/data\", \"--storage.tsdb.retention.time=2d\", \"--web.listen-address=:$port\", \"--web.enable-lifecycle\"]
        volumeMounts: [{name: shared, mountPath: /shared}]
        resources: {requests: {cpu: 100m, memory: 150Mi}}
        securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [\"ALL\"]}}
"
  port=$((port+1))
done
python3 - "$JOB" "$PLAN" "$DEADLINE" "$PROMS" > ../logs/job_${JOB}.yaml <<'EOF'
import sys
t = open("03-job.yaml").read()
job, plan, dl, proms = sys.argv[1:5]
print(t.replace("__JOB__", job).replace("__PLAN__", plan).replace("__DEADLINE__", dl).replace("__PROMS__\n", proms), end="")
EOF
kubectl apply -f ../logs/job_${JOB}.yaml
sleep 5
kubectl -n ps-bench get pods -o wide
