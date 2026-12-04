"""Deterministic topology-plausibility rubric for automatic witnesses (Task G-mech, gap #10). PREREG.md §4.

grade(witness_row, rule_expr) -> (grade, reasons). Grades:
  PLAUSIBLE    every evidence family comes from a replicated producer (per pod/replica, per node, per instance,
               per probe target, scraper `up`), so several targets naturally report the pooled group and losing a
               strict subset of them (scrape failure or discovery removal of some pods/nodes) is physically
               realisable; and the resolved alert key carries no single-owner object label.
  CONDITIONAL  realisable only under an extra deployment condition: a family comes from a singleton producer
               (kube-state-metrics, a cloud/API exporter, the rule engine) - several targets then require a
               sharded or HA exporter - or the resolved key is a node-local single-owner object (a PVC, a
               container id) that two targets report only during migration or for shared volumes.
  UNKNOWN      a family's producer cannot be classified from its name or the rule's job matcher.
The rubric reads only the metric names, the rule's `job` matchers and the witness's resolved key labels.
"""
from __future__ import annotations

import re

# (class, producer, regex on the metric family name); first match wins
NAME_RULES = [
    ("SINGLETON", "rule-engine", r"^(ALERTS|ALERTS_FOR_STATE)$"),
    ("REPLICATED", "scraper", r"^(up|scrape_.*)$"),
    ("REPLICATED", "kubelet/cAdvisor (per node)", r"^(container_|machine_|kubelet_|cadvisor_)"),
    ("REPLICATED", "node agent (per node)", r"^(node_|windows_|wmi_|nvidia_|DCGM_|dcgm_|smartctl_|ipmi_|"
                                            r"hwmon_|apcupsd_|network_ups_tools_|nut_)"),
    ("REPLICATED", "control plane / network (per replica or node)",
     r"^(etcd_|apiserver_|kube_apiserver_|kube_proxy|kubeproxy_|scheduler_|workqueue_|rest_client_|coredns_|"
     r"cilium_|calico_|felix_|istio_|envoy_|nginx_ingress_|traefik_|haproxy_|nginx_|kong_|linkerd_|"
     r"controller_runtime_|leader_election_|storage_operation_|volume_manager_|kubernetes_build_info|"
     r"aggregator_|authentication_|code_resource:|cluster_quantile:)"),
    ("SINGLETON", "kube-state-metrics (object state)", r"^kube_"),
    ("SINGLETON", "cloud/API exporter", r"^(stackdriver_|aws_|azure_|cloudwatch_|gcp_|google_|aliyun_|alibaba_|"
                                        r"digitalocean_|hcloud_|openstack_|vsphere_|vmware_|firehose_|"
                                        r"github_|gitlab_ci_|jira_|pagerduty_|ssl_certificate_|x509_cert)"),
    ("REPLICATED", "probe (per probe target)", r"^probe_"),
    ("REPLICATED", "monitoring stack (per replica)",
     r"^(prometheus_|alertmanager_|thanos_|cortex_|mimir_|loki_|tempo_|promtail_|grafana_|otelcol_|vector_|"
     r"fluentbit_|fluentd_|vm_|vmagent_|victoriametrics_|pushgateway_|jaeger_|opentelemetry_|"
     r"blackbox_exporter_|net_conntrack_)"),
    ("REPLICATED", "runtime (per process)", r"^(process_|go_|jvm_|python_|nodejs_|dotnet_|ruby_|erlang_|php_|"
                                           r"rust_|hikaricp_|tomcat_|jetty_|executor_|logback_|spring_)"),
    ("REPLICATED", "application RPC (per replica)", r"^(http_|grpc_|rpc_|requests?_|graphql_|api_)"),
    ("REPLICATED", "data-store exporter (per instance)",
     r"^(pg_|postgres|patroni_|pgbouncer_|mysql_|mysqld_|mariadb_|redis_|mongodb_|elasticsearch_|opensearch_|"
     r"cassandra_|kafka_|rabbitmq_|zookeeper_|memcached_|minio_|ceph_|consul_|vault_|nats_|clickhouse_|"
     r"couchdb_|influxdb_|nomad_|jenkins_|argocd_|flux_|gotk_|cockroach|tidb_|tikv_|pd_|scylla_|solr_|"
     r"mssql_|oracledb_|sql_|keycloak_|harbor_|longhorn_|velero_|cert_manager_|certmanager_|ingress_|"
     r"rook_|openebs_|dragonfly_|garnet_|valkey_|meilisearch_|qdrant_|milvus_|weaviate_|neo4j_|janus|"
     r"hbase_|hadoop_|hdfs_|yarn_|spark_|flink_|airflow_|celery_|sidekiq_|resque_|beanstalkd_|"
     r"activemq_|artemis_|pulsar_|emqx_|mosquitto_|vernemq_)"),
]
JOB_RULES = [
    ("SINGLETON", "kube-state-metrics (job)", r"kube-state-metrics|kube_state_metrics|ksm"),
    ("REPLICATED", "node agent (job)", r"node(-|_)?exporter|^node$|kubelet|cadvisor"),
]
SINGLE_OWNER = {"persistentvolumeclaim", "persistentvolume", "pvc", "volumename", "uid", "container_id", "job_name"}
SINGLE_OWNER_CADVISOR = {"id", "name", "image"}


def families_of(witness_row):
    fams = []
    for v in witness_row.get("values") or ():
        m = re.match(r"\s*([A-Za-z_:][A-Za-z0-9_:]*)", str(v))
        if m and m.group(1) not in fams:
            fams.append(m.group(1))
    return fams


def job_matchers(expr):
    return re.findall(r'\bjob\s*=~?\s*"([^"]*)"', expr or "")


def classify(fam, jobs):
    for cls, prod, rx in NAME_RULES:
        if re.search(rx, fam):
            if cls == "REPLICATED" or not jobs:
                return cls, prod
            break
    for j in jobs:
        for cls, prod, rx in JOB_RULES:
            if re.search(rx, j):
                return cls, prod
    for cls, prod, rx in NAME_RULES:
        if re.search(rx, fam):
            return cls, prod
    return "UNKNOWN", "unclassified name"


def grade(witness_row, expr=None):
    expr = expr if expr is not None else witness_row.get("expr", "")
    fams = families_of(witness_row)
    if not fams:
        return "UNKNOWN", ["no evidence family in the witness"]
    jobs = job_matchers(expr)
    reasons, classes = [], []
    for f in fams:
        cls, prod = classify(f, jobs)
        classes.append(cls)
        reasons.append(f"{f}: {cls} ({prod})")
    key = witness_row.get("l3_instance") or {}
    if isinstance(key, str):
        key = {}
    owner = sorted(set(key) & SINGLE_OWNER)
    if any(re.match(r"^(container_|machine_)", f) for f in fams):
        owner += sorted(set(key) & SINGLE_OWNER_CADVISOR)
    if "SINGLETON" in classes:
        return "CONDITIONAL", reasons + ["a singleton producer: several targets need a sharded or HA exporter"]
    if owner:
        return "CONDITIONAL", reasons + [f"resolved key is a single-owner object: {owner}"]
    if "UNKNOWN" in classes:
        return "UNKNOWN", reasons
    return "PLAUSIBLE", reasons


def stratum(source_key, expr):
    src = "catalogue" if source_key in ("awesome-prometheus-alerts", "kube-prometheus") else \
        ("mixins" if source_key == "monitoring-mixins-site" else "github")
    e = expr or ""
    if "histogram_quantile" in e:
        shape = "histogram"
    elif re.search(r"\b(and|unless)\b|\bon\s*\(|\bignoring\s*\(|group_(left|right)", e):
        shape = "gate_or_join"
    else:
        shape = "plain"
    return f"{src}/{shape}"
