"""Prometheus configuration generator for the C5 common-cause study (ps-cc). Imported by the driver; also run locally
to render the initial ConfigMap:  python promcfg.py > ../k8s/prometheus.initial.yml

Scrape settings of every Istio pool MIRROR the original job `istio-pods-by-annotation` of the shared Prometheus
(testbed\\main\\setup_sock-shop\\env_20261014T015631Z\\prom_config.json): kubernetes_sd role pod, keep
prometheus.io/scrape=true, path/port from the annotations (15020 /stats/prometheus), labelmap of all pod labels,
namespace and pod labels, interval 5 s, timeout 5 s, metric_relabel keep istio_.*.
Only differences (PROTOCOL.md s.3): namespace restricted to ps-cc; the catalogue pods form their own pool (the
per-workload monitor that carries `sample_limit`), every other annotated pod is in `istio-other` without a limit.
`sample_limit` counts samples AFTER metric relabelling; if a scrape exceeds it the whole scrape fails (up = 0).
"""
import json
import sys

NS = "ps-cc"
MAIN_JOB = "istio-pods-by-annotation"


def istio_job(name, keep_catalogue, sample_limit=0, interval="5s"):
    sel = {"source_labels": ["__meta_kubernetes_pod_label_name"], "regex": "catalogue",
           "action": "keep" if keep_catalogue else "drop"}
    j = {
        "job_name": name,
        "scrape_interval": interval,
        "scrape_timeout": "5s",
        "metrics_path": "/metrics",
        "scheme": "http",
        "kubernetes_sd_configs": [{"role": "pod", "namespaces": {"names": [NS]}}],
        "relabel_configs": [
            {"source_labels": ["__meta_kubernetes_pod_annotation_prometheus_io_scrape"], "regex": "true",
             "action": "keep"},
            sel,
            {"source_labels": ["__meta_kubernetes_pod_annotation_prometheus_io_path"], "regex": "(.+)",
             "target_label": "__metrics_path__", "replacement": "$1", "action": "replace"},
            {"source_labels": ["__address__", "__meta_kubernetes_pod_annotation_prometheus_io_port"],
             "regex": "([^:]+)(?::\\d+)?;(\\d+)", "target_label": "__address__", "replacement": "$1:$2",
             "action": "replace"},
            {"regex": "__meta_kubernetes_pod_label_(.+)", "replacement": "$1", "action": "labelmap"},
            {"source_labels": ["__meta_kubernetes_namespace"], "target_label": "namespace", "action": "replace"},
            {"source_labels": ["__meta_kubernetes_pod_name"], "target_label": "pod", "action": "replace"},
        ],
        "metric_relabel_configs": [{"source_labels": ["__name__"], "regex": "istio_.*", "action": "keep"}],
    }
    if sample_limit:
        j["sample_limit"] = int(sample_limit)
    return j


def build(main_limit=0, cal_limits=None, rev="0"):
    """main_limit: sample_limit of the catalogue pool (0 = none). cal_limits: {job_name: limit} parallel catalogue pools
    (calibration only; each applies its own limit to the same targets)."""
    jobs = [istio_job(MAIN_JOB, True, main_limit), istio_job("istio-other", False, 0)]
    for name, lim in sorted((cal_limits or {}).items()):
        jobs.append(istio_job(name, True, lim))
    jobs += [
        {"job_name": "kube-state-metrics", "scrape_interval": "30s", "honor_labels": True,
         "static_configs": [{"targets": [f"kube-state-metrics.{NS}.svc.cluster.local:8080"]}]},
        {"job_name": "prometheus", "scrape_interval": "15s", "static_configs": [{"targets": ["localhost:9090"]}]},
    ]
    return {
        "global": {"scrape_interval": "30s", "scrape_timeout": "10s", "evaluation_interval": "30s",
                   "external_labels": {"cc_config_rev": str(rev)}},
        "rule_files": ["/etc/prometheus/rules/*.yml"],
        "scrape_configs": jobs,
    }


def render(**kw):
    """JSON (a subset of YAML) so the driver needs only the standard library."""
    return json.dumps(build(**kw), indent=1) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
