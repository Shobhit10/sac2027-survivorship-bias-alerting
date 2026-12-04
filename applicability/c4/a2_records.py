"""Amendment A2 evidence records (paced web inspection, 14 Oct 2026). Upserts into c4/evidence.jsonl via rec.py.
Every fact below was read from the cited file at the pinned commit (requests logged in c4/web_log.csv).
    python -B c4/a2_records.py"""
from __future__ import annotations

import csv
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
SMP = {r["sample_id"]: r for r in csv.DictReader(open(HERE / "sample.csv", encoding="utf-8"))}


def u(sid, path, lines=""):
    r = SMP[sid]
    return f"https://github.com/{r['repo']}/blob/{r['sha']}/{path}" + (f"#{lines}" if lines else "")


def ext(repo, sha, path, lines=""):
    return f"https://github.com/{repo}/blob/{sha}/{path}" + (f"#{lines}" if lines else "")


A2 = "A2 (paced web inspection)"
TWO_JOB = "the W-dup/W-diff world needs two jobs that share one instance value; only one job produces the families"


def contra_onejob(sid, refs, a, b, extra=""):
    return {"sample_id": sid, "tier": "B1", "refs": refs, "a": a, "b": b, "c": "no", "d": "n/a", "e": "none",
            "cls": "contradicted", "reason": TWO_JOB, "option": "no", "notes": (A2 + ("; " + extra if extra else ""))}


def single_target(sid, refs, a, b, recording="no", extra=""):
    return {"sample_id": sid, "tier": "B1", "refs": refs, "a": a, "b": b, "c": "no", "d": "n/a", "e": "none",
            "cls": "contradicted", "reason": "every series group of the rule comes from one scrape target in the shipped configuration",
            "option": "no", "recording": recording, "notes": (A2 + ("; " + extra if extra else ""))}


def unknown(sid, refs, reason, tier="B1", a="unknown", b="unknown", e="unknown", extra=""):
    return {"sample_id": sid, "tier": tier, "refs": refs, "a": a, "b": b, "c": "unknown", "d": "unknown", "e": e,
            "cls": "unknown", "reason": reason, "option": "n/a", "notes": (A2 + ("; " + extra if extra else ""))}


R = []
# ------------------------------------------------------------------ S1 (N2 additions)
R.append(contra_onejob("S1-01", [u("S1-01", "conf/prometheus/prometheus.yml", "L21-L26") + " — job node-exporter (dns_sd tasks.node-exporter:9100)",
                                 u("S1-01", "conf/prometheus/prometheus.yml", "L51-L66") + " — dockerswarm job keeps only services labelled prometheus_job",
                                 u("S1-01", "docker-compose-stack.yml", "L22-L38") + " — node-exporter: global service, no prometheus_job label"],
                       "one node-exporter task per Swarm node, one job", "job=node-exporter, instance=taskIP:9100"))
for sid in ("S1-02", "S1-24"):
    R.append(contra_onejob(sid, [u(sid, "k8s-manifests/monitoring/prometheus/prometheus.yml", "L15-L35") + " — one node-exporter job (endpoints SD, address podIP:9100); the other job is an application",
                                 u(sid, "k8s-manifests/monitoring/node-exporter/daemonset.yaml", "L2") + " — DaemonSet"],
                           "one pod per node, one job", "job=node-exporter, instance=podIP:9100"))
R.append(contra_onejob("S1-03", [u("S1-03", "monitoring/04-prometheus-configmap.yml", "L45-L60") + " — kubernetes-cadvisor job: role node, __address__ := kubernetes.default.svc:443 for every node",
                                 u("S1-03", "monitoring/04-prometheus-configmap.yml", "L29-L44") + " — kubernetes-nodes job (kubelet /metrics, no container_* families)"],
                       "one cAdvisor target per node, one job", "job=kubernetes-cadvisor, instance=kubernetes.default.svc:443 for ALL nodes (+ node labels via labelmap)",
                       "identity collapse: every node's cAdvisor target has the same instance value within one job; groups by (instance,name) stay separated by the container name"))
R.append(contra_onejob("S1-04", [u("S1-04", "ansible/monitoring/prometheus/conf/prometheus.yml", "L27-L39") + " — one cadvisor job and one node-exporter job (dns_sd tasks)"],
                       "one task per Swarm node, one job per exporter", "instance=taskIP:port"))
R.append(contra_onejob("S1-06", [u("S1-06", "templates/prometheus.yml.j2", "L31-L37") + " — one node job, one static target",
                                 u("S1-06", "templates/prometheus_production.yml.j2", "L31-L37") + " — same in production"],
                       "1 static target", "job=node, instance=<host>:9100"))
for sid in ("S1-07", "S1-15"):
    R.append(contra_onejob(sid, [u(sid, "Practice-4/Vo-Minh-Thien-Long/practice-4-ha-alertmanager/roles/prometheus/files/prometheus.yml", "L35-L42") + " — one node job, 5 static targets with distinct addresses"],
                           "5 hosts, one job", "job=node, instance=<ip>:9100 (unique)"))
R.append(contra_onejob("S1-08", [u("S1-08", "monitoring/prometheus/prometheus.yml", "L86-L88") + " — one node-exporter job, one target",
                                 u("S1-08", "monitoring/prometheus/prometheus.yml", "L97-L99") + " — otel-collector job (instance otel-collector:8889, no honor_labels)"],
                       "1", "job=node-exporter, instance=node-exporter:9100"))
R.append(contra_onejob("S1-09", [u("S1-09", "monitoring/prometheus/prometheus.yml", "L32-L36") + " — one node-exporter job, one target"], "1", "instance=node_exporter:9100"))
R.append(contra_onejob("S1-10", [u("S1-10", "infra/monitoring/prometheus.yml", "L37-L39") + " — one node-exporter job, one target"], "1", "instance=localhost:9100",
                       "infra/alloy.alloy not inspected"))
R.append(contra_onejob("S1-11", [u("S1-11", "roles/prometheus/templates/prometheus.yml.j2", "L40-L49") + " — one node_exporter job; targets from a list",
                                 u("S1-11", "roles/prometheus/defaults/main.yml", "L35") + " — default target list empty"],
                       "user-defined list, one job", "job=node_exporter, instance=<target>"))
R.append(contra_onejob("S1-12", [u("S1-12", "config/prometheus.yml", "L54-L56") + " — one node job, one target"], "1", "instance=node-exporter:9100"))
for sid in ("S1-13", "S1-18"):
    R.append(unknown(sid, [u(sid, "source/prometheus/prometheus.yml", "L56-L71") + " — file_sd job + consul_sd job (keep tag node, labelmap of service metadata)",
                           u(sid, "source/prometheus/targets.json", "L1-L20") + " — file_sd targets override job/instance per target (node1, node2)",
                           u(sid, "source/prometheus/docker-compose.yml") + " — no Consul or exporter services"],
                     "the second job's targets and labels come from external Consul registrations, not in the repository",
                     a="2 file_sd targets + external Consul targets", b="instance/job set per target or from Consul metadata"))
R.append(contra_onejob("S1-14", [u("S1-14", "monitoring/prometheus.yml", "L23-L25") + " — one node job, one target"], "1", "instance=node-exporter:9100"))
R.append(unknown("S1-17", [u("S1-17", "testing/monitoring/prometheus.yml", "L20-L47") + " — no job scrapes node-exporter"],
                 "the located configuration does not produce the rule's node_* families"))
R.append(unknown("S1-19", [u("S1-19", "templates/prometheus/consul.prometheus.yml", "L28-L52") + " — both Consul jobs set job := service and instance := Consul node name"],
                 "every service on a node shares one instance value (W-diff precondition present), but whether a second service exports node_disk_* is not established",
                 a="one target per registered service", b="instance = Consul node (shared across services), job = service"))
R.append(unknown("S1-20", [], "rule file in a notes repository; no scrape configuration is tied to it", tier="none",
                 extra="0 file reads (tree only)"))
R.append(contra_onejob("S1-21", [u("S1-21", "prometheus/prometheus.yml", "L16-L18") + " — one node_exporter job, one target"], "1", "instance=node_exporter:9100"))
R.append(unknown("S1-22", [u("S1-22", "roles/prometheus/templates/prometheus.j2", "L62-L88") + " — file_sd job bigbluebutton",
                           u("S1-22", "roles/prometheus/templates/prometheus.j2", "L119-L121") + " — instance := host part of the address (all exporters of a host share instance)"],
                 "the W-dup world needs one endpoint scraped by two jobs; not established (shared instance across exporters of one host noted)",
                 a="one target per registered exporter", b="instance = host (port stripped)"))
# ------------------------------------------------------------------ S2 (GitHub, other)
R.append(unknown("S2-01", [u("S2-01", "config/monitoring/monitoring/prometheus/prometheus.yml", "L77-L98") + " — job fingerprint-api: role service, __address__ := localhost:9115 (blackbox-style), not the application's /metrics",
                           u("S2-01", "config/deployment/k8s/base/deployment.yaml", "L12") + " — replicas: 3",
                           u("S2-01", "config/deployment/k8s/base/hpa.yaml", "L13-L14") + " — HPA min 3 / max 10"],
                 "the rule's job does not scrape the application's histogram in the shipped configuration (3+ replicas exist)", a=">=3 replicas, but not scraped under the rule's job"))
R.append(unknown("S2-02", [u("S2-02", "configs/prometheus/prometheus.yml") + " — no job 'my-api' (template repository)"],
                 "the located configuration does not contain the rule's job"))
R.append(single_target("S2-03", [u("S2-03", "deploy/prometheus.yml", "L19-L23") + " — job macro-platform, one static target"], "1", "job=macro-platform, instance=api:8000"))
R.append(single_target("S2-04", [u("S2-04", "monitoring/prometheus/prometheus.yml", "L51-L55") + " — job paymentServiceMetrics, one target",
                                 u("S2-04", "monitoring/prometheus/prometheus.yml", "L19-L31") + " — replicas of another service are split into separate jobs"],
                       "1 per job", "job=paymentServiceMetrics"))
R.append(single_target("S2-28", [u("S2-28", "monitoring/prometheus/prometheus.yml", "L11-L15") + " — job customerCareMetrics, one target"], "1", "job=customerCareMetrics"))
R.append({"sample_id": "S2-05", "tier": "B1",
          "refs": [u("S2-05", "addons/loki/values.yaml", "L565-L567") + " — monitoring.serviceMonitor.enabled: true",
                   u("S2-05", "addons/loki/values.yaml", "L647-L648") + " — lokiCanary.enabled: true",
                   u("S2-05", "addons/loki/templates/loki-canary/daemonset.yaml") + " — the canary is a DaemonSet",
                   u("S2-05", "addons/loki/templates/monitoring/servicemonitor.yaml", "L23-L33") + " — ServiceMonitor selects Loki services, port http-metrics",
                   u("S2-05", "addons/loki/templates/loki-canary/service.yaml", "L26-L32") + " — canary Service with http-metrics port"],
          "a": "one canary pod per node (DaemonSet)", "b": "job = canary service, instance = podIP:3500, namespace; the rule groups by (le, namespace, job), pooling all canaries",
          "c": "yes", "d": "scrape failure or eviction of one node's canary pod while the others keep reporting", "e": "none",
          "cls": "supported", "reason": "a DaemonSet of canaries scraped per pod is pooled by (namespace, job)", "option": "n/a",
          "cluster_dependent": "yes", "notes": A2})
R.append(unknown("S2-06", [], "no scrape configuration in the repository (tree listing)", tier="none", extra="0 file reads"))
R.append(single_target("S2-07", [u("S2-07", "monitoring/prometheus.yml", "L9-L11") + " — job rag-api, one target",
                                 u("S2-07", "docker-compose.yml", "L2-L3") + " — one api service"], "1", "instance=api:8000"))
for sid in ("S2-08", "S2-18"):
    R.append(single_target(sid, [u(sid, "config/monitoring/prometheus.yml", "L24-L39") + " — admin-api from file_sd (keep sd_job=admin-api)",
                                 u(sid, "config/monitoring/discovery/targets.json", "L1-L46") + " — one target per sd_job (admin-api:8000, node-exporter, cadvisor, ...)"],
                           "1 (one host in the shipped discovery file)", "job=admin-api, node_id from host_id"))
R.append(single_target("S2-27", [u("S2-27", "config/monitoring/prometheus.yml", "L41-L56") + " — cadvisor from file_sd",
                                 u("S2-27", "config/monitoring/discovery/targets.json", "L20-L28") + " — one cadvisor target"],
                       "1 cAdvisor; group (id,name) is container-unique", "job=cadvisor"))
R.append(single_target("S2-09", [u("S2-09", "homework34/monitoring/prometheus/prometheus.yml", "L19-L22") + " — job dialogs-service, one target dialogs-nginx:80"], "1", "instance=dialogs-nginx:80"))
R.append(single_target("S2-10", [u("S2-10", "backend/monitoring/prometheus.yml", "L18-L48") + " — each job one static target"], "1 per job (stddev/avg by job over one series)", "job per service"))
R.append(unknown("S2-11", [u("S2-11", "kcm-church-infra/observability/prometheus-stack.yaml", "L76-L94") + " — node-exporter DaemonSet",
                           u("S2-11", "kcm-church-infra/observability/prometheus-stack.yaml", "L22-L25") + " — Prometheus reads /etc/prometheus/prometheus.yml (not in the repository)",
                           u("S2-11", "platform/helm/charts/prometheus/values.yaml", "L10") + " — Prometheus CR selects ServiceMonitors; no node-exporter ServiceMonitor located"],
                 "how node-exporter is scraped is not in the repository", a="one per node (DaemonSet)"))
R.append(single_target("S2-12", [u("S2-12", "monitoring/prometheus.yml", "L34-L37") + " — job agentcore-api, one target"], "1", "instance=agentcore-api:8001"))
R.append(single_target("S2-14", [u("S2-14", "day 04/prometheus.yml", "L18-L24") + " — node_exporter and demo_app jobs, one target each"], "1", "instance=demo_app:4000"))
R.append(unknown("S2-15", [u("S2-15", "orchestrator/infra/monitoring/prometheus/prometheus.yml", "L65-L76") + " — validator-nodes from file_sd validators.json; region from target labels"],
                 "the validator target file is not in the repository; relevant loss path would be discovery removal (up series vanish)",
                 a="validators per region: not in repository"))
R.append(unknown("S2-19", [], "no scrape configuration in the repository (tree listing)", tier="none", extra="0 file reads"))
R.append(unknown("S2-20", [u("S2-20", "helm/demo-devops-app/values.yaml", "L1") + " — replicaCount: 2",
                           u("S2-20", "helm/demo-devops-app/values.yaml", "L70-L73") + " — HPA min 2 / max 10",
                           u("S2-20", "gitops/environments/prod/demo-devops-app/values.yaml", "L25-L26") + " — prod HPA min 3",
                           u("S2-20", "monitoring/otel-collector/config.yaml", "L58-L59") + " — OTLP metrics remote-written to Mimir",
                           u("S2-20", "monitoring/otel-collector/config.yaml", "L87-L90") + " — metrics pipeline otlp -> prometheusremotewrite"],
                 "replicas >= 2 push OTLP; whether their series stay distinct depends on service.instance.id, which the shipped configuration does not set",
                 a=">=2 replicas (push)"))
R.append({"sample_id": "S2-21", "tier": "B1",
          "refs": [u("S2-21", "deployment/config/prometheus/config/prometheus.yml", "L10-L14") + " — job otel-collector, honor_labels: true, target otel-collector:8889",
                   u("S2-21", "deployment/config/otel-collector-config.yml", "L29-L30") + " — prometheus exporter on :8889",
                   u("S2-21", "deployment/config/otel-collector-config.yml", "L40-L43") + " — metrics pipeline otlp -> prometheus",
                   u("S2-21", "deployment/docker-compose.yml", "L226-L434") + " — eight services export OTLP to the collector",
                   ext("open-telemetry/opentelemetry-collector-contrib", "v0.162.0", "exporter/prometheusexporter/README.md", "L29") + " — metric_expiration default 5m (collector image 0.162.0)"],
          "a": "8 services pushing through one collector", "b": "job/instance from service.name/service.instance.id kept by honor_labels; the rule sums over all services",
          "c": "yes", "d": "a failing service's OTLP export fails; its series expire from the exporter after 5 m and vanish while the other services keep reporting", "e": "none",
          "cls": "supported", "reason": "the global ratio pools several independently pushed services; a per-service push failure removes a strict subset",
          "option": "n/a", "notes": A2 + "; push path (OTLP), not scrape"})
R.append(unknown("S2-22", [], "no scrape configuration in the repository (tree listing)", tier="none", extra="0 file reads"))
R.append({"sample_id": "S2-23", "tier": "B1",
          "refs": [u("S2-23", "deploy/helm/guardrail-platform/values.yaml", "L62-L65") + " — gateway replicas: 2",
                   u("S2-23", "deploy/helm/guardrail-platform/values.yaml", "L127-L130") + " — gateway HPA min 2 / max 6",
                   u("S2-23", "deploy/helm/guardrail-platform/values.yaml", "L271-L274") + " — pod annotations for annotation-based scraping (ServiceMonitor optional)",
                   u("S2-23", "services/guardrail-gateway/app/observability.py", "L34-L38") + " — guardrail_decisions_total / guardrail_errors_total with label id, in the gateway"],
          "a": ">=2 gateway pods", "b": "per-pod targets (annotation scrape or ServiceMonitor); the rule groups by id across pods",
          "c": "yes", "d": "scrape failure or eviction of one gateway pod", "e": "none", "cls": "supported",
          "reason": "a horizontally scaled gateway scraped per pod is pooled by guardrail id", "option": "n/a",
          "notes": A2 + "; the annotation-based scrape job itself is outside the chart"})
R.append({"sample_id": "S2-29", "tier": "B1",
          "refs": [u("S2-29", ".nais/config.yml", "L23-L25") + " — NAIS Application: prometheus.enabled true, path /metrics",
                   u("S2-29", ".nais/hpa/hpa-prod.yml", "L13-L14") + " — prod HPA min 2 / max 40"],
          "a": ">=2 pods in production", "b": "per-pod scrape declared by the Application spec; the rule sums by result across pods (namespace, app)",
          "c": "yes", "d": "scrape failure or termination of one pod", "e": "none", "cls": "supported",
          "reason": "an autoscaled application with per-pod scraping is pooled by result", "option": "n/a",
          "notes": A2 + "; the platform's scrape configuration itself is not in the repository"})
R.append(single_target("S2-30", [u("S2-30", "monitor/prometheus/render-and-run.sh", "L18-L31") + " — each job one target from an environment variable",
                                 u("S2-30", "monitor/docker-compose.yml", "L2-L14") + " — one postgres-exporter container"], "1", "job=postgres"))
R.append(unknown("S2-32", [u("S2-32", "docker/database/tidb/config/prometheus.yml", "L5-L9") + " — one job scraping the Pushgateway, honor_labels",
                           u("S2-32", "docker/database/tidb/compose/values.yaml", "L18-L19") + " — 3 TiKV"],
                 "pushed path: the Pushgateway keeps the last group of a TiKV that stops pushing (values freeze, rate -> 0) instead of removing it; strict-subset removal needs group deletion or a Pushgateway restart",
                 a="3 TiKV push to one Pushgateway", b="job/instance from the push (honor_labels)",
                 extra="analogous false resolution via frozen pushed counters is possible but is not the witness's deletion world"))
R.append(single_target("S2-33", [u("S2-33", "monitoring/prometheus.prod.yml", "L9-L19") + " — each job one static target"], "1", "job=consumer"))
R.append(single_target("S2-34", [u("S2-34", "ops/prometheus/prometheus.yml", "L14-L17") + " — job openmiura, one target"], "1", "instance=openmiura:8081"))
R.append(single_target("S2-35", [u("S2-35", "prometheus/prometheus.yml", "L11-L16") + " — job bacp, one target"], "1", "instance=bacp:8080"))
R.append(unknown("S2-36", [], "no deployment or scrape configuration for the component in the repository (tree listing)", tier="none", extra="0 file reads"))
R.append({"sample_id": "S2-37", "tier": "B1", "refs": [u("S2-37", "mimir-distributed/mimir-distributed/values.yaml", "L1302-L1310") + " — ruler enabled, replicas: 1"],
          "a": "1 ruler (chart default)", "b": "groups by (cluster,namespace,job)", "c": "no", "d": "n/a", "e": "none",
          "cls": "contradicted", "reason": "one ruler replica at the shipped default", "option": "yes", "notes": A2 + "; replicas is a chart value"})
R.append({"sample_id": "S2-40", "tier": "B1", "refs": [u("S2-40", "mimir-distributed/mimir-distributed/values.yaml", "L2349-L2357") + " — compactor replicas: 1"],
          "a": "1 compactor", "b": "groups by (cluster,namespace,pod): pod is single-owner", "c": "no", "d": "n/a", "e": "none",
          "cls": "contradicted", "reason": "the instance-only world needs several targets per pod; one compactor pod", "option": "no", "notes": A2})
R.append(single_target("S2-38", [u("S2-38", "monitoring/prometheus/prometheus.yml", "L7-L19") + " — every job one static target"], "1", "job=beyvra-backend"))
for sid, fam_line in (("S2-41", "L35"), ("S2-44", "L38")):
    R.append({"sample_id": sid, "tier": "B1",
              "refs": [u(sid, "infra/kubernetes/apps/backend/hpa.yaml", "L16-L17") + " — backend HPA min 3 / max 10",
                       u(sid, "apps/backend/src/observability/reliabilityMetrics.js", "L1-L5") + " — DB-derived gauges refreshed by a periodic in-process collector",
                       u(sid, "apps/backend/src/observability/reliabilityMetrics.js", fam_line) + " — the gauge counts rows of an outbox table",
                       u(sid, "apps/backend/src/observability/reliabilityMetrics.js", "L403-L424") + " — collector queries the shared table"],
              "a": ">=3 replicas", "b": "every replica exports the same DB-derived count", "c": "no", "d": "n/a",
              "e": "database view (identical values on every replica)", "cls": "contradicted",
              "reason": "replicas report identical table counts, so losing one cannot change max(); the witness needs contributors with different values",
              "option": "no", "notes": A2})
R.append(single_target("S2-42", [u("S2-42", "prometheus/prometheus.yml", "L14-L16") + " — job fund-transfer-service, one target"], "1", "instance=fund-transfer-service:8080", recording="yes"))
R.append(single_target("S2-45", [u("S2-45", "hermes/observability/prometheus.yml", "L9-L12") + " — job hermes, one target"], "1", "instance=metrics-provider:9100", recording="yes"))
R.append(unknown("S2-46", [], "no deployment or scrape configuration for the workload in the repository (scenario files only)", tier="none", extra="0 file reads"))
R.append(single_target("S2-25", [u("S2-25", "monitoring/prometheus.yml", "L25-L27") + " — job systalk-tests, one target"], "1", "instance=localhost:9464"))
R.append({"sample_id": "S2-26", "tier": "B1", "refs": [u("S2-26", "exports/monitoring/apps.StatefulSet.yaml", "L26-L34") + " — Alertmanager StatefulSet replicas: 1 (kube-prometheus-stack export)"],
          "a": "1 Alertmanager", "b": "job prometheus-kube-prometheus-alertmanager", "c": "no", "d": "n/a", "e": "none",
          "cls": "contradicted", "reason": "a one-replica Alertmanager has no peers to pool", "option": "yes", "notes": A2 + "; replicas is a chart value"})
# ------------------------------------------------------------------ S3 (awesome-prometheus-alerts; official charts/docs)
R.append({"sample_id": "S3-04", "tier": "B2", "refs": [ext("traefik/traefik-helm-chart", "ba0a4d58b4831c1945f52a1b2fafd7669efd3299", "traefik/values.yaml", "L21-L28") + " — Deployment, replicas: 1"],
          "a": "1 (official chart default)", "b": "per-pod targets; groups by service", "c": "no", "d": "n/a", "e": "none",
          "cls": "contradicted", "reason": "one Traefik replica at the official chart default", "option": "yes", "notes": A2 + "; kind/replicas are chart values"})
for sid in ("S3-06", "S3-07"):
    R.append({"sample_id": sid, "tier": "B2",
              "refs": [ext("haproxytech/helm-charts", "833722bf85f0ef01d55f9f3f601e5d96032b9628", "haproxy/values.yaml", "L85-L86") + " — kind Deployment, replicaCount: 1",
                       ext("haproxytech/helm-charts", "833722bf85f0ef01d55f9f3f601e5d96032b9628", "haproxy/values.yaml", "L432-L433") + " — autoscaling disabled"],
              "a": "1 (official chart default)", "b": "groups by backend/server", "c": "no", "d": "n/a", "e": "none",
              "cls": "contradicted", "reason": "one HAProxy replica at the official chart default", "option": "yes",
              "notes": A2 + "; DaemonSet kind and replicaCount are chart values"})
R.append(unknown("S3-08", [ext("prometheus-community/elasticsearch_exporter", "62d041c950e5ec3ad10d5f23035d41dae22f9b56", "README.md", "L66") + " — es.all: stats of all nodes from one exporter, or only of the connected node"],
                 "the exporter can be a per-node sidecar (several sources) or one cluster view (one target); the deployment is user-defined", tier="B3"))
R.append(unknown("S3-09", [ext("istio/istio", "896a0f9db3910a2139fdafd514492060255b51a1", "manifests/charts/istio-control/istio-discovery/values.yaml", "L4-L8") + " — istiod autoscaling on, min 1 / max 5, replicaCount 1"],
                 "multiplicity is load-dependent under the shipped HPA (1 at rest)", tier="B2", a="1-5 (HPA)"))
for sid in ("S3-02", "S3-10", "S3-12"):
    R.append(unknown(sid, [], "official deployment reference not read (budget kept for repository units)", tier="none",
                     extra="not inspected in A2"))
# ------------------------------------------------------------------ priority 2: re-checks of the 14 post-A1 offline classifications
RECHECK = {
    "S2-13": ("B1", [u("S2-13", "exports/monitoring/apps.Deployment.yaml", "L665-L669") + " — prometheus-kube-prometheus-operator Deployment replicas: 1"]),
    "S2-16": ("B1", [u("S2-16", "kubernetes/ceph/base/ceph-cluster.yaml", "L76-L80") + " — Rook mgr count: 2 (active + standby; module served by the active one)"]),
    "S2-24": ("B1", [u("S2-24", "cyber-stack/base/telemetry/kube-state-metrics.yaml", "L52-L62") + " — KSM Deployment replicas: 1",
                     u("S2-24", "cyber-stack/base/telemetry/config/prometheus/prometheus.yml", "L122-L125") + " — KSM scraped as one static target"]),
    "S2-31": ("B1", [u("S2-31", "infra/ansible/roles/strimzi_kafka/templates/kafka.yaml.j2", "L32-L34") + " — Strimzi Kafka CR with one kafkaExporter for the cluster"]),
    "S2-39": ("B1", [u("S2-39", "k8s/capi-staging/kube-prometheus/kube-state-metrics-deployment.yaml", "L12") + " — KSM replicas: 1"]),
    "S2-43": ("B1", [u("S2-43", "k8s/capi-staging/kube-prometheus/kube-state-metrics-deployment.yaml", "L12") + " — KSM replicas: 1"]),
    "S3-03": ("B2", [ext("thanos-io/kube-thanos", "a9a40253ea65587355a72dbdec574639bf4998be", "jsonnet/kube-thanos/kube-thanos-compact.libsonnet", "L11") + " — compact replicas can only be 0 or 1",
                     ext("thanos-io/kube-thanos", "a9a40253ea65587355a72dbdec574639bf4998be", "jsonnet/kube-thanos/kube-thanos-compact.libsonnet", "L134-L141") + " — StatefulSet replicas: 1"]),
}
CONCRETE_ALREADY = {"S1-05", "S1-16", "S1-23", "S3-01", "S3-05", "S3-11"}
NO_DEPLOYMENT = {"S2-17": "repository holds rule files only (49 files); no operator deployment to inspect"}


def main():
    cur = {json.loads(l)["sample_id"]: json.loads(l) for l in open(HERE / "evidence.jsonl", encoding="utf-8") if l.strip()}
    out = [dict(r) for r in R]
    for sid, (tier, refs) in RECHECK.items():
        r = dict(cur[sid])
        assert r["cls"] == "contradicted"
        r["tier"] = tier
        r["refs"] = refs + r["refs"]
        r["notes"] = (r.get("notes", "") + "; A2 re-check: concrete deployment evidence, class unchanged").lstrip("; ")
        out.append(r)
    for sid in CONCRETE_ALREADY:
        r = dict(cur[sid])
        r["notes"] = (r.get("notes", "") + "; A2 re-check: evidence already a concrete configuration, class unchanged").lstrip("; ")
        out.append(r)
    for sid, why in NO_DEPLOYMENT.items():
        r = dict(cur[sid])
        r["notes"] = (r.get("notes", "") + f"; A2 re-check: {why}; class unchanged (KB only)").lstrip("; ")
        out.append(r)
    for r in out:
        r.setdefault("option", "n/a")
    p = subprocess.run([sys.executable, "-B", str(HERE / "rec.py")], input=json.dumps(out), text=True, capture_output=True)
    print(p.stdout, p.stderr[-800:])
    print("A2 records:", len(R), "re-checks:", len(RECHECK) + len(CONCRETE_ALREADY) + len(NO_DEPLOYMENT))


if __name__ == "__main__":
    main()
