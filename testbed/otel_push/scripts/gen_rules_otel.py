"""C6 otel-stack rule generator (Paper S). Offline. OTel-name equivalents of the RQ4 v1.1 rules (testbed/main/gen_rules.py).

  python gen_rules_otel.py <out_dir> [THRESH_S]

Mapping to the main study (sock-shop catalogue, Istio sidecar metrics, 5-s scrape):
  R-H3q-dest -> R-H3q-srv : p99 of the SERVER-side OTel histogram http.server.request.duration (shipping, actix-web
                            RequestMetrics, OTLP push) over rate[2m] > THRESH, for 2m.
  R-H3q-src  -> R-H3q-cli : the same on CLIENT-side evidence http.client.request.duration pushed by the load generator
                            (independent-evidence / source-reported control; not on the failing replicas' path).
  R-H2       -> R-H2      : R-H3q-srv and on() (count(target_info{job="ps-otel/shipping"}) >= 3). Under OTLP push there
                            is no `up`; target_info (one series per pushing SDK resource) is the OTel analogue of a target.
  R-kff      -> R-kff     : R-H3q-srv with keep_firing_for: 5m.
  R-latch / R-hold / R-unk / R-insuff : same structure as v1.1. Identity sufficiency is PUSH-ADAPTED: the scrape-attempt
                            clause `up == 1` has no push counterpart, so it is replaced by a freshness bound on the pod's
                            own samples (max age over the pod's bucket series <= F_S = 15 s, i.e. three 5-s export
                            intervals); presence + usable rate + window coverage (min count_over_time[2m] >= 22 of 24) are
                            kept. Identity join: k8s_pod_name (promoted resource attribute set by the collector's
                            k8s_attributes processor) -> pod (oracle kube_pod_status_ready from a ps-otel kube-state-metrics).
Constants as v1.1: D = 30 s, for 2m, kff 5m, M = 3, W = 2m, gate >= 3, N_COV = 22.
"""
import os
import sys

import yaml

D, M, FOR, KFF, W, GATE_MIN, N_COV, F_S = 30, 3, "2m", "5m", "2m", 3, 22, 15
NS, WL = "ps-otel", "shipping"
POD_RE = "shipping-[0-9a-z]+-[0-9a-z]{5}"
P, R, GROUP = "paperSO", "paperSO:shipping", "paper-s-otel"


def build(thresh):
    T = thresh
    hist = f'http_server_request_duration_seconds_bucket{{job="{NS}/{WL}",http_route="/get-quote"}}'
    chist = 'http_client_request_duration_seconds_bucket{job="ps-otel/loadgen",server_address="shipping"}'
    pod_hist = (f'http_server_request_duration_seconds_bucket{{job="{NS}/{WL}",http_route="/get-quote",'
                f'k8s_pod_name=~"{POD_RE}"}}')
    tinfo = f'target_info{{job="{NS}/{WL}"}}'
    expected = f'kube_pod_status_ready{{namespace="{NS}",pod=~"{POD_RE}",condition="true"}} == 1'
    ev_pod = (f'(max by (k8s_pod_name) (time() - timestamp({pod_hist})) <= {F_S})\n'
              f'      and on(k8s_pod_name) group by (k8s_pod_name) (rate({pod_hist}[{W}]))\n'
              f'      and on(k8s_pod_name) (min by (k8s_pod_name) (count_over_time({pod_hist}[{W}])) >= {N_COV})')
    evidence = f'label_replace(\n      {ev_pod},\n      "pod", "$1", "k8s_pod_name", "(.+)")'
    p99 = lambda sel: f'histogram_quantile(0.99, sum by (le) (rate({sel}[{W}])))'
    cond = f"{p99(hist)} > {T}"
    suff = (f'(\n  absent(\n    ({expected})\n    unless on(pod) (\n    {evidence}\n    )\n  )\n'
            f'  and on() (count({expected}) >= 1)\n  and on() (count(up{{job="kube-state-metrics"}} == 1) >= 1)\n)\n'
            f'or on() vector(0)')
    lab = lambda rid, sev="none": {"severity": sev, "experiment": "paper-s-otel", "app": "otel-shipping", "rule_id": rid}
    win = f"{M * D}s"
    rules = [
        {"record": f"{P}:eval_tick", "expr": "vector(1)"},
        {"record": f"{R}_p99_srv_s", "expr": p99(hist)},
        {"record": f"{R}_p99_cli_s", "expr": p99(chist)},
        {"record": f"{R}_gate_count", "expr": f"count({tinfo}) or on() vector(0)"},
        {"record": f"{R}_present_count", "expr": f"count(count by (k8s_pod_name) ({pod_hist})) or on() vector(0)"},
        {"record": f"{R}_rate_count",
         "expr": f"count(count by (k8s_pod_name) (rate({pod_hist}[{W}]))) or on() vector(0)"},
        {"record": f"{R}_expected_count", "expr": f"count({expected}) or on() vector(0)"},
        {"record": f"{R}_coverage_min", "expr": f"min by (k8s_pod_name) (count_over_time({pod_hist}[{W}]))"},
        {"record": f"{R}_age_max_s", "expr": f"max by (k8s_pod_name) (time() - timestamp({pod_hist}))"},
        {"record": f"{R}_missing_count",
         "expr": f"count(({expected}) unless on(pod) (\n    {evidence}\n)) or on() vector(0)"},
        {"record": f"{R}_suff", "expr": suff},
        {"record": f"{R}_ok_suff",
         "expr": f"(({R}_suff == 1) and on() ({R}_p99_srv_s <= {T}))\nor on() (0 * {R}_suff)"},
        {"alert": f"{P}_H3q_srv", "expr": cond, "for": FOR, "labels": lab("R-H3q-srv")},
        {"alert": f"{P}_H3q_cli", "expr": f"{p99(chist)} > {T}", "for": FOR, "labels": lab("R-H3q-cli")},
        {"alert": f"{P}_H2_gate", "expr": f"({cond})\nand on() (count({tinfo}) >= {GATE_MIN})", "for": FOR,
         "labels": lab("R-H2")},
        {"alert": f"{P}_kff5m", "expr": cond, "for": FOR, "keep_firing_for": KFF, "labels": lab("R-kff")},
        {"alert": f"{P}_latch",
         "expr": (f"({cond})\nor on() (\n  max(ALERTS{{alertname=\"{P}_latch\",alertstate=\"firing\"}})\n"
                  f"  unless on() ({R}_suff == 1)\n)"), "for": FOR, "labels": lab("R-latch")},
        {"alert": f"{P}_latch_hold",
         "expr": (f"({cond})\nor on() (\n  max(ALERTS{{alertname=\"{P}_latch_hold\",alertstate=\"firing\"}})\n"
                  f"  unless on() (count_over_time({R}_ok_suff[{win}]) == {M}"
                  f" and on() min_over_time({R}_ok_suff[{win}]) == 1)\n)"), "for": FOR, "labels": lab("R-hold")},
        {"alert": f"{P}_unknown",
         "expr": f'max(ALERTS{{alertname="{P}_latch",alertstate="firing"}})\nunless on() ({R}_suff == 1)',
         "labels": lab("R-unk", "info")},
        {"alert": f"{P}_insufficient", "expr": f"{R}_suff == 0", "labels": lab("R-insuff", "info")},
    ]
    return {"groups": [{"name": GROUP, "interval": f"{D}s", "rules": rules}]}


class Lit(str):
    pass


yaml.add_representer(Lit, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))


def main():
    out = sys.argv[1]
    thresh = float(sys.argv[2]) if len(sys.argv) > 2 else 0.15
    os.makedirs(out, exist_ok=True)
    doc = build(thresh)
    for r in doc["groups"][0]["rules"]:
        r["expr"] = Lit(r["expr"])
    hdr = (f"# C6 otel-stack rules (gen_rules_otel.py): THRESH={thresh} s, D={D}s, M={M}, for={FOR}, kff={KFF}, "
           f"coverage N={N_COV} of 24 samples per 2m window (5-s OTLP export), freshness F={F_S}s\n")
    path = os.path.join(out, f"{GROUP}.rules.yml")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(hdr + yaml.dump(doc, sort_keys=False, width=1000))
    print("written", path, "rules:", len(doc["groups"][0]["rules"]))


if __name__ == "__main__":
    main()
