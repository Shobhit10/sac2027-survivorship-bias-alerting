#!/usr/bin/env bash
# Attach a long-lived injector ephemeral container `paper-inj` (netshoot, NET_ADMIN+NET_RAW via --profile=netadmin)
# to every shipping replica that lacks a running one. It shares the pod's network namespace only (no host access,
# not privileged). Ephemeral containers cannot be removed; they disappear with the pod (namespace deletion at the end).
set -euo pipefail
NS=ps-otel
IMG=docker.io/nicolaka/netshoot@sha256:b09d9b21381f47a79b3cbcb30da25266dc17186ea00ae65e99fdc51396f48e70
for p in $(kubectl get pods -n $NS -l app=shipping -o jsonpath='{.items[*].metadata.name}'); do
  st=$(kubectl get pod -n $NS "$p" -o jsonpath='{.status.ephemeralContainerStatuses[?(@.name=="paper-inj")].state.running.startedAt}')
  if [ -n "$st" ]; then echo "$p: paper-inj running since $st"; continue; fi
  kubectl debug -n $NS "pod/$p" --image="$IMG" --image-pull-policy=IfNotPresent --container=paper-inj --profile=netadmin \
    -- sh -c 'trap "exit 0" TERM INT; while true; do sleep 3600 & wait $!; done'
  for i in $(seq 1 30); do
    st=$(kubectl get pod -n $NS "$p" -o jsonpath='{.status.ephemeralContainerStatuses[?(@.name=="paper-inj")].state.running.startedAt}')
    [ -n "$st" ] && break; sleep 2
  done
  echo "$p: paper-inj started $st"
done
