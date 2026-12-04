"""Build and run the C4 promtool reconstructions (PROTOCOL_C4 §5, amendment A1).

    python -B promtool/build.py          -> promtool/<case>.rules.yml, <case>.test.yml, RESULTS.json, RESULTS.txt

Each case: the original rule text (attributed; Apache-2.0 sources only), series labelled the way the cited configuration
labels them after relabelling, and three worlds: healthy (alert silent), faulty without loss (alert fires and keeps
firing), faulty with loss of the faulty contributor's scrape (staleness marker) while the others keep reporting (the
alert must resolve although the fault persists). The burn-rate case's recording rules come from the kube-prometheus
manifest at the pinned commit (downloaded once to _scratch/; the generated rules file keeps them).
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common_v2 as C  # noqa: E402

KP = "https://github.com/prometheus-operator/kube-prometheus/blob/799f3d73b5adf5758c3119c9201d9f417accb6d0/manifests/"
AMM = "https://github.com/monitoring-mixins/website/blob/97c701c0918b211a1d33791cf9d70c4fdb57a2cb/assets/alertmanager/alerts.yaml"
END = 60


def S_(name, labels, values):
    lab = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    return {"series": f"{name}{{{lab}}}", "values": values}


def rule_record(key):
    r = C.rules()[key]
    return {"alert": r["alert_name"], "expr": r["expr"], "for": r["for"], "labels": r["labels"]}


def checks(alert, times, labels_list):
    return [{"eval_time": f"{t}m", "alertname": alert,
             "exp_alerts": [{"exp_labels": l} for l in labels_list]} for t in times]


def write_case(name, header, groups, tests):
    rules = HERE / f"{name}.rules.yml"
    rules.write_text(header + yaml.safe_dump({"groups": groups}, sort_keys=False, width=200), encoding="utf-8")
    t = {"rule_files": [rules.name], "evaluation_interval": "1m", "tests": tests}
    (HERE / f"{name}.test.yml").write_text(f"# promtool test rules {name}.test.yml\n" +
                                          yaml.safe_dump(t, sort_keys=False, width=200), encoding="utf-8")


def am_failed(name, key, base, pods, alert_labels, src):
    """AlertmanagerClusterFailedToSendAlerts. Replica 0 (peer position 0) sends first; with the fault every attempt of
    replica 0 fails (e.g. its egress to the receiver is broken) and replica 1 delivers after its peer wait; replica 2
    has nothing to send. Loss: replica 0's scrape fails from t=36 (staleness)."""
    r = rule_record(key)
    alert = r["alert"]
    hdr = (f"# Reconstruction {name}: {alert} as shipped at {src}\n"
           f"# Rule text: Apache-2.0 (Prometheus Alertmanager mixin authors / kube-prometheus); copied unchanged.\n")
    p0, p1, p2 = pods

    def world(fault, loss):
        tot0 = "0+6x35 stale" if loss else f"0+6x{END}"
        if fault:
            fail0 = "0x10 6+6x24 stale" if loss else f"0x10 6+6x{END - 11}"
            tot1 = f"0x10 6+6x{END - 11}"
        else:
            fail0, tot1 = f"0x{END}", f"0x{END}"
        return [S_("alertmanager_notifications_total", {**base, **p0}, tot0),
                S_("alertmanager_notifications_failed_total", {**base, **p0, "reason": "other"}, fail0),
                S_("alertmanager_notifications_total", {**base, **p1}, tot1),
                S_("alertmanager_notifications_failed_total", {**base, **p1, "reason": "other"}, f"0x{END}"),
                S_("alertmanager_notifications_total", {**base, **p2}, f"0x{END}"),
                S_("alertmanager_notifications_failed_total", {**base, **p2, "reason": "other"}, f"0x{END}")]
    lab = {**alert_labels, **r["labels"]}
    tests = [
        {"name": "healthy", "interval": "1m", "input_series": world(False, False),
         "alert_rule_test": checks(alert, (20, 30, 45, 55), [])},
        {"name": "faulty-no-loss", "interval": "1m", "input_series": world(True, False),
         "alert_rule_test": checks(alert, (20, 30, 45, 52, 55, 58), [lab])},
        {"name": "faulty-with-loss", "interval": "1m", "input_series": world(True, True),
         "alert_rule_test": checks(alert, (20, 30, 45), [lab]) + checks(alert, (52, 55, 58), []),
         "promql_expr_test": [{"expr": f'count(alertmanager_notifications_total{{job="{base["job"]}"}})',
                               "eval_time": "55m", "exp_samples": [{"labels": "{}", "value": 2}]}]},
    ]
    write_case(name, hdr, [{"name": name, "rules": [r]}], tests)


def am_members(name, key):
    """AlertmanagerMembersInconsistent. Fault from t=10: a network partition; replicas 0 and 1 see each other (2
    members), replica 2 is isolated (1 member). Prometheus is on replica 2's side, so replicas 0 and 1 cannot be
    scraped from t=36 (common cause)."""
    r = rule_record(key)
    alert = r["alert"]
    hdr = (f"# Reconstruction {name}: {alert} as rendered by the Alertmanager mixin ({AMM})\n"
           f"# Rule text: Apache-2.0 (Prometheus Alertmanager mixin authors); copied unchanged.\n"
           f"# Configuration shape: one job for all instances of the cluster (mixin README L6-L12), static targets.\n")
    inst = ["alertmanager-0:9093", "alertmanager-1:9093", "alertmanager-2:9093"]

    def world(fault, loss):
        out = []
        for i, ins in enumerate(inst):
            if not fault:
                v = f"3x{END}"
            elif i < 2:
                v = "3x9 2x25 stale" if loss else f"3x9 2x{END - 10}"
            else:
                v = f"3x9 1x{END - 10}"
            out.append(S_("alertmanager_cluster_members", {"job": "alertmanager", "instance": ins}, v))
        return out
    all3 = [{"instance": i, "job": "alertmanager", **r["labels"]} for i in inst]
    tests = [
        {"name": "healthy", "interval": "1m", "input_series": world(False, False),
         "alert_rule_test": checks(alert, (20, 35, 50, 58), [])},
        {"name": "faulty-no-loss", "interval": "1m", "input_series": world(True, False),
         "alert_rule_test": checks(alert, (33, 35, 45, 50, 58), all3)},
        {"name": "faulty-with-loss", "interval": "1m", "input_series": world(True, True),
         "alert_rule_test": checks(alert, (33, 35), all3) + checks(alert, (45, 50, 58), []),
         "promql_expr_test": [{"expr": 'alertmanager_cluster_members{job="alertmanager"}', "eval_time": "50m",
                               "exp_samples": [{"labels": 'alertmanager_cluster_members{instance="alertmanager-2:9093",'
                                                          'job="alertmanager"}', "value": 1}]}]},
    ]
    write_case(name, hdr, [{"name": name, "rules": [r]}], tests)


def api_burn(name, key):
    """KubeAPIErrorBudgetBurn (long 1h, short 5m). Three kube-apiservers at equal load; fault from t=11: apiserver 0
    answers every write with 500. Loss: apiserver 0's scrape fails from t=36 (staleness)."""
    r = rule_record(key)
    alert = r["alert"]
    src = HERE.parent / "_scratch" / "kp" / "kubernetesControlPlane-prometheusRule.yaml"
    rec = []
    if src.exists():
        man = yaml.safe_load(src.read_text(encoding="utf-8"))
        for g in man["spec"]["groups"]:
            if g["name"] == "kube-apiserver-burnrate.rules":
                for x in g["rules"]:
                    if x.get("record") in ("cluster_verb:apiserver_request_sli_bad_events:rate5m",
                                           "cluster_verb:apiserver_request_sli_events:rate5m",
                                           "apiserver_request:burnrate5m", "apiserver_request:burnrate1h"):
                        rec.append({k: x[k] for k in ("expr", "labels", "record") if k in x})
    else:  # _scratch deleted after the run: reuse the recording rules already copied into the generated rules file
        old = yaml.safe_load((HERE / f"{name}.rules.yml").read_text(encoding="utf-8"))
        rec = old["groups"][0]["rules"]
    hdr = (f"# Reconstruction {name}: {alert} (long 1h / short 5m) with the recording rules of group\n"
           f"# kube-apiserver-burnrate.rules, all from {KP}kubernetesControlPlane-prometheusRule.yaml\n"
           f"# Rule text: Apache-2.0 (kube-prometheus / kubernetes-mixin authors); copied unchanged.\n"
           f"# Configuration shape: ServiceMonitor kube-apiserver scrapes every endpoint of default/kubernetes,\n"
           f"# jobLabel component -> job=apiserver ({KP}kubernetesControlPlane-serviceMonitorApiserver.yaml#L82-L94).\n")
    insts = ["192.0.2.11:6443", "192.0.2.12:6443", "192.0.2.13:6443"]

    def world(fault, loss):
        out = []
        for i, ins in enumerate(insts):
            base = {"job": "apiserver", "instance": ins, "verb": "POST", "resource": "pods", "scope": "namespace",
                    "service": "kubernetes", "namespace": "default", "endpoint": "https"}
            bad, lost = fault and i == 0, loss and i == 0
            n = 35 if lost else END
            st = " stale" if lost else ""
            ok = f"0+600x10 6000x{n - 11}{st}" if bad else f"0+600x{n}{st}"
            err = f"0x10 600+600x{n - 11}{st}" if bad else f"0x{n}{st}"
            sli = f"0+600x{n}{st}"
            out += [S_("apiserver_request_total", {**base, "code": "201"}, ok),
                    S_("apiserver_request_total", {**base, "code": "500"}, err),
                    S_("apiserver_request_sli_duration_seconds_count", base, sli),
                    S_("apiserver_request_sli_duration_seconds_bucket", {**base, "le": "1"}, sli)]
        return out
    lab = dict(r["labels"])
    tests = [
        {"name": "healthy", "interval": "1m", "input_series": world(False, False),
         "alert_rule_test": checks(alert, (20, 30, 45, 55), [])},
        {"name": "faulty-no-loss", "interval": "1m", "input_series": world(True, False),
         "alert_rule_test": checks(alert, (25, 30, 34, 45, 50, 55), [lab])},
        {"name": "faulty-with-loss", "interval": "1m", "input_series": world(True, True),
         "alert_rule_test": checks(alert, (25, 30, 34), [lab]) + checks(alert, (45, 50, 55), []),
         "promql_expr_test": [{"expr": 'count(count by (instance) (apiserver_request_total{job="apiserver"}))',
                               "eval_time": "50m", "exp_samples": [{"labels": "{}", "value": 2}]}]},
    ]
    write_case(name, hdr, [{"name": "kube-apiserver-burnrate.rules", "rules": rec}, {"name": name, "rules": [r]}],
               tests)


def otel_global_ratio(name, key):
    """HighErrorRate (S2-21): eight Spring services push OTLP to one collector whose prometheus exporter is scraped
    with honor_labels (job/instance = service.name/service.instance.id). Fault from t=11: catalog-service answers 25 %
    of its requests with 500. Loss: catalog-service's OTLP export fails at t=30; the exporter keeps its last values
    until metric_expiration (5 m, frozen samples t=31..35) and then drops them (stale at t=36)."""
    r = rule_record(key)
    alert = r["alert"]
    src = ("https://github.com/rajadilipkolli/spring-boot-microservices-series-v2/blob/"
           "5f5d6c221a94f0dc37162f7a6057373e4344689d/deployment/config/prometheus/config/alert-rules.yml")
    hdr = (f"# Reconstruction {name}: {alert} as shipped at {src}\n"
           f"# Rule text: MIT licence, (c) the repository's authors (rajadilipkolli/spring-boot-microservices-series-v2); copied unchanged.\n"
           f"# Configuration shape: prometheus.yml L10-L14 (job otel-collector, honor_labels) + otel-collector-config.yml L29-L43\n"
           f"# (OTLP -> prometheus exporter, metric_expiration default 5m).\n")
    svcs = [("catalog-service", "5b0d0c8e-catalog-0"), ("inventory-service", "a71f3c55-inventory-0"),
            ("order-service", "c3e9d210-order-0")]

    def world(fault, loss):
        out = []
        for i, (job, inst) in enumerate(svcs):
            base = {"job": job, "instance": inst, "method": "GET", "uri": "/api/items", "exception": "none"}
            if fault and i == 0:
                if loss:
                    ok, err = "0+600x10 6450+450x19 15000x4 stale", "0x10 150+150x19 3000x4 stale"
                else:
                    ok, err = f"0+600x10 6450+450x{END - 11}", f"0x10 150+150x{END - 11}"
            else:
                ok, err = f"0+600x{END}", f"0x{END}"
            out += [S_("http_server_requests_seconds_count", {**base, "status": "200", "outcome": "SUCCESS"}, ok),
                    S_("http_server_requests_seconds_count", {**base, "status": "500", "outcome": "SERVER_ERROR"}, err)]
        return out
    lab = dict(r["labels"])
    tests = [
        {"name": "healthy", "interval": "1m", "input_series": world(False, False),
         "alert_rule_test": checks(alert, (20, 30, 45, 55), [])},
        {"name": "faulty-no-loss", "interval": "1m", "input_series": world(True, False),
         "alert_rule_test": checks(alert, (20, 28, 40, 50, 58), [lab])},
        {"name": "faulty-with-loss", "interval": "1m", "input_series": world(True, True),
         "alert_rule_test": checks(alert, (20, 28), [lab]) + checks(alert, (40, 50, 58), []),
         "promql_expr_test": [{"expr": "count(count by (job) (http_server_requests_seconds_count))", "eval_time": "50m",
                               "exp_samples": [{"labels": "{}", "value": 2}]}]},
    ]
    write_case(name, hdr, [{"name": name, "rules": [r]}], tests)


def main():
    am_failed("R1_kubeprom_am_failed_to_send", "pilot/r5a465ae48b43acf",
              {"job": "alertmanager-main", "namespace": "monitoring", "service": "alertmanager-main",
               "container": "alertmanager", "endpoint": "web", "integration": "webhook"},
              [{"pod": f"alertmanager-main-{i}", "instance": f"198.51.100.{10 + i}:9093"} for i in range(3)],
              {"integration": "webhook", "namespace": "monitoring", "service": "alertmanager-main"},
              f"{KP}alertmanager-prometheusRule.yaml (3 replicas: {KP}alertmanager-alertmanager.yaml#L24)")
    am_failed("R2_mixin_am_failed_to_send", "pilot_mixins/r4b7ef3ac7b9ac46",
              {"job": "alertmanager", "integration": "email"},
              [{"instance": f"alertmanager-{i}:9093"} for i in range(3)],
              {"integration": "email", "job": "alertmanager"}, AMM + " (static targets, one job per cluster)")
    am_members("R3_mixin_am_members_inconsistent", "pilot_mixins/r495674070cdb578")
    api_burn("R4_kubeprom_apiserver_burnrate", "pilot/r4059116335587ee")
    otel_global_ratio("R5_otel_spring_high_error_rate", "github/r9ffb7b132dfb598")
    res, lines = {}, []
    for t in sorted(HERE.glob("*.test.yml")):
        p = subprocess.run([C.PROMTOOL, "test", "rules", t.name], cwd=HERE, capture_output=True, text=True)
        ok = p.returncode == 0 and "SUCCESS" in p.stdout
        res[t.name] = {"exit": p.returncode, "success": ok}
        lines.append(f"== {t.name}: exit {p.returncode}\n{p.stdout}{p.stderr}")
    (HERE / "RESULTS.json").write_text(json.dumps({"promtool": "3.15.0 (local Windows binary)", "results": res},
                                                  indent=1), encoding="utf-8")
    (HERE / "RESULTS.txt").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(res, indent=1))
    print("\n".join(lines)[-4000:])


if __name__ == "__main__":
    main()
