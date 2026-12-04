"""Generate promtool unit tests for the C6 push-adapted rules (gaps, NOT staleness markers: OTLP ingestion writes no
markers). 4 replicas, 2 slow (all requests in the 2.5 s bucket), 2 fast; 5-s samples; the slow replicas' pushes stop
at 600 s and never return (persistent hidden loss); oracle keeps them Ready; client-side evidence keeps showing the
fault. Expected (Prometheus 3.13.2 / 3.15.0 promtool):
  9m      all six page rules firing; Suff 1 (no unknown / insufficient)
  10m30s  Suff 0 (freshness: age 30 s > 15 s) -> insufficient + unknown firing; condition still true
  12m30s  slow replicas' rate[2m] drained -> R-H3q-srv and R-H2 resolved (false resolution); kff, latch, hold, cli firing
  14m30s  gate_count 4 and present_count 4 (lost series persist in instant queries for the 5-min lookback)
  15m30s  gate_count 2, present_count 2
  16m     kff still firing (keep_firing_for 5m from the last true evaluation at 690 s)
  17m30s  kff resolved; latch, hold, unknown, insufficient, cli still firing
"""
import os
import sys

import yaml

PODS = ["shipping-abc12-0aaaa", "shipping-abc12-1aaaa", "shipping-abc12-2aaaa", "shipping-abc12-3aaaa"]
SLOW = PODS[:2]
LE = ["0.1", "0.25", "2.5", "+Inf"]
N = 240  # 20 min of 5-s samples
LOSS = 120  # samples 0..120 (0..600 s) then gaps


def vals(inc, slow):
    if slow:
        return f"0+{inc}x{LOSS} _x{N - LOSS}"
    return f"0+{inc}x{N}"


def main():
    out = sys.argv[1]
    series = []
    H = 'http_server_request_duration_seconds_bucket{{job="ps-otel/shipping",http_route="/get-quote",k8s_pod_name="{p}",le="{le}"}}'
    for p in PODS:
        slow = p in SLOW
        for le in LE:
            inc = (0 if le in ("0.1", "0.25") else 10) if slow else 20
            series.append({"series": H.format(p=p, le=le), "values": vals(inc, slow)})
        series.append({"series": f'target_info{{job="ps-otel/shipping",k8s_pod_name="{p}"}}',
                       "values": f"1x{LOSS} _x{N - LOSS}" if slow else f"1x{N}"})
        series.append({"series": f'kube_pod_status_ready{{namespace="ps-otel",pod="{p}",condition="true"}}',
                       "values": f"1x{N}"})
    series.append({"series": 'up{job="kube-state-metrics"}', "values": f"1x{N}"})
    C = 'http_client_request_duration_seconds_bucket{{job="ps-otel/loadgen",server_address="shipping",le="{le}"}}'
    for le, inc in (("0.1", 40), ("0.25", 40), ("2.5", 60), ("+Inf", 60)):
        series.append({"series": C.format(le=le), "values": f"0+{inc}x{N}"})

    def lab(name, rid, sev="none"):
        return {"exp_labels": {"severity": sev, "experiment": "paper-s-otel", "app": "otel-shipping", "rule_id": rid}}
    names = {"paperSO_H3q_srv": "R-H3q-srv", "paperSO_H3q_cli": "R-H3q-cli", "paperSO_H2_gate": "R-H2",
             "paperSO_kff5m": "R-kff", "paperSO_latch": "R-latch", "paperSO_latch_hold": "R-hold",
             "paperSO_unknown": "R-unk", "paperSO_insufficient": "R-insuff"}
    expect = {
        "9m": {"paperSO_H3q_srv", "paperSO_H3q_cli", "paperSO_H2_gate", "paperSO_kff5m", "paperSO_latch",
               "paperSO_latch_hold"},
        "10m30s": {"paperSO_H3q_srv", "paperSO_H3q_cli", "paperSO_H2_gate", "paperSO_kff5m", "paperSO_latch",
                   "paperSO_latch_hold", "paperSO_unknown", "paperSO_insufficient"},
        "12m30s": {"paperSO_H3q_cli", "paperSO_kff5m", "paperSO_latch", "paperSO_latch_hold", "paperSO_unknown",
                   "paperSO_insufficient"},
        "16m": {"paperSO_H3q_cli", "paperSO_kff5m", "paperSO_latch", "paperSO_latch_hold", "paperSO_unknown",
                "paperSO_insufficient"},
        "17m30s": {"paperSO_H3q_cli", "paperSO_latch", "paperSO_latch_hold", "paperSO_unknown",
                   "paperSO_insufficient"},
    }
    alert_tests = []
    for t, firing in expect.items():
        for an, rid in names.items():
            sev = "info" if rid in ("R-unk", "R-insuff") else "none"
            alert_tests.append({"eval_time": t, "alertname": an,
                                "exp_alerts": [lab(an, rid, sev)] if an in firing else []})
    prom_tests = []
    for t, e in (("9m", 1), ("10m30s", 0), ("12m30s", 0)):
        prom_tests.append({"expr": "paperSO:shipping_suff", "eval_time": t,
                           "exp_samples": [{"labels": "paperSO:shipping_suff", "value": e}]})
    for t, e in (("14m30s", 4), ("15m30s", 2)):
        for rec in ("gate_count", "present_count"):
            prom_tests.append({"expr": f"paperSO:shipping_{rec}", "eval_time": t,
                               "exp_samples": [{"labels": f"paperSO:shipping_{rec}", "value": e}]})
    for t, e in (("11m30s", 4), ("12m30s", 2)):
        prom_tests.append({"expr": "paperSO:shipping_rate_count", "eval_time": t,
                           "exp_samples": [{"labels": "paperSO:shipping_rate_count", "value": e}]})
    doc = {"rule_files": ["paper-s-otel.rules.yml"], "evaluation_interval": "30s",
           "tests": [{"name": "push hidden partial loss (gaps, no staleness markers)", "interval": "5s",
                      "input_series": series, "alert_rule_test": alert_tests, "promql_expr_test": prom_tests}]}
    with open(os.path.join(out, "tests_push.yml"), "w", newline="\n") as f:
        f.write("# generated by gen_tests_otel.py\n" + yaml.dump(doc, sort_keys=False, width=1000))
    print("written", len(alert_tests), "alert checks,", len(prom_tests), "expr checks")


if __name__ == "__main__":
    main()
