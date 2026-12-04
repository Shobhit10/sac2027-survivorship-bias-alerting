#!/usr/bin/env bash
# Load the generated rule file into ps-otel/prometheus-rules and reload the ps-otel Prometheus (own Prometheus only;
# reload over the localhost port-forward 127.0.0.1:19090). Usage: load_rules.sh <rules.yml> <expected_rule_count>
set -euo pipefail
cd "$(dirname "$0")/.."
R=${1:?rules file}; N=${2:?expected rule count}
kubectl create configmap prometheus-rules -n ps-otel --from-file=paper-s-otel.yml="$R" --dry-run=client -o yaml \
  | kubectl label --local -f - app.kubernetes.io/part-of=paper-s-otel -o yaml | kubectl apply -f -
P=$(kubectl get pods -n ps-otel -l app=prometheus -o jsonpath='{.items[0].metadata.name}')
echo "waiting for the ConfigMap to reach the pod volume (promtool inside the Prometheus image)"
for i in $(seq 1 40); do
  out=$(kubectl exec -n ps-otel "$P" -- promtool check rules /etc/prometheus/rules/paper-s-otel.yml 2>&1 || true)
  if echo "$out" | grep -q "SUCCESS: $N rules found"; then echo "$out"; echo "synced (~$((i*5)) s)"; break; fi
  sleep 5
done
curl -s -X POST http://127.0.0.1:19090/-/reload && echo "reload requested"
sleep 5
curl -s http://127.0.0.1:19090/api/v1/rules | python3 -c 'import json,sys; d=json.load(sys.stdin)["data"]["groups"]; print([(g["name"], len(g["rules"]), sum(r["health"]=="ok" for r in g["rules"])) for g in d])'
