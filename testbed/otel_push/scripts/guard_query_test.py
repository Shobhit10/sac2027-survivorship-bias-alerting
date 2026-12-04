"""Read-only test of guard queries against the cluster monitoring Prometheus (run inside a ps-otel pod via stdin)."""
import json
import urllib.parse
import urllib.request

MON = "http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090"
Q = {
    "ws_approx_over_alloc": 'max by (nodename) ((node_memory_MemTotal_bytes - node_memory_MemFree_bytes - node_memory_Inactive_file_bytes) * on(instance) group_left(nodename) node_uname_info) / on(nodename) label_replace(max by (node) (kube_node_status_allocatable{resource="memory"}), "nodename", "$1", "node", "(.+)")',
    "ws_root_labels": 'topk(1, container_memory_working_set_bytes{id="/"})',
    "alloc_labels": 'topk(1, kube_node_status_allocatable{resource="memory"})',
    "ws_over_alloc": 'max by (node) (container_memory_working_set_bytes{id="/",node!=""}) / on(node) '
                     'max by (node) (kube_node_status_allocatable{resource="memory"})',
    "node_exporter": 'max by (nodename) ((1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) '
                     '* on(instance) group_left(nodename) node_uname_info)',
}
for k, e in Q.items():
    try:
        u = MON + "/api/v1/query?" + urllib.parse.urlencode({"query": e})
        r = json.load(urllib.request.urlopen(u, timeout=30))["data"]["result"]
        print(k, [(s["metric"], s["value"][1]) for s in r][:3] if k.endswith("labels") else {list(s["metric"].values())[0] if s["metric"] else "": round(float(s["value"][1]), 3) for s in r})
    except Exception as ex:  # noqa: BLE001
        print(k, "ERR", ex)
