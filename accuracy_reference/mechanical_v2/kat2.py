"""Known-answer tests for the two reference contracts (written before any sample rule was searched).

Expectations follow from PromQL semantics plus the contract alone (see PROTOCOL.md §5.4):
    python -B kat2.py [--workers 2]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import mech2 as X
import common as C   # ../mechanical/common.py (read-only), via mech2's sys.path

KAT = [
    # (id, expr, expected "original", expected "declared")
    ("k01_ratio", 'sum(rate(err_total[5m])) / sum(rate(req_total[5m])) > 0.1', "H", "H"),
    ("k02_l3b_count", 'count(up{job="a"} == 0) > 1', "H", "H"),
    ("k03_min_safe", 'min(x) > 5', "N", "N"),
    ("k04_per_instance", 'max by (instance) (x) > 3', "N", "H"),          # declared: instance pins only with job
    ("k05_count_present", 'count(x) > 0', "N", "N"),
    ("k06_avg_low", 'avg(x) < 2', "H", "H"),
    ("k07_absent", 'absent(x)', "N", "N"),
    ("k08_gate", 'sum(rate(err_total[5m])) > 1 and on() count(up == 1) >= 3', "H", "H"),
    ("k09_by_namespace", 'sum by (namespace) (kube_pod_status_phase{phase="Failed"}) > 0', "H", "H"),
    ("k10_by_node", 'sum by (node) (x) > 5', "N", "H"),                   # declared: node is a data label
    ("k11_hist", 'histogram_quantile(0.99, sum by (le) (rate(lat_bucket[5m]))) > 1', "H", "H"),
    ("k12_per_series", 'rate(x_total[5m]) > 1', "N", "N"),
    ("k13_max_without", 'max without (instance) (x) > 3', "H", "H"),
    ("k14_staleness_min", 'time() - min(last_ok_timestamp) > 300', "H", "H"),
    ("k15_unless_up", 'sum(rate(err_total[5m])) > 1 unless on() count(up == 0) > 0', "H", "H"),
    ("k16_staleness_max", 'time() - max(last_ok_timestamp) > 300', "N", "N"),
    # declared-contract specific
    ("k17_one_job_instance", 'max by (instance) (x{job="a"}) > 3', "N", "N"),   # one job value: instance pins alone
    ("k18_fixed_instance", 'avg(x{instance="h:9101"}) < 1', "N", "H"),        # E031 shape; two jobs, one endpoint
    ("k19_n2_cross_job", '(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)', "N", "H"),   # review R1 N2
    ("k20_by_job_instance", 'sum by (job, instance) (x) > 5', "N", "N"),       # the declared target key
    ("k21_by_pod", 'sum by (pod) (x) > 5', "N", "H"),                          # pod: data label when declared
    ("k22_one_job_join", '(x{job="a"} > 1) and on(instance) (y{job="a"} > 0)', "N", "N"),  # one job value
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--worlds", type=int, default=600)
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    out_dir = X.HERE / "_kat"
    out_dir.mkdir(exist_ok=True)
    res, bad = [], 0
    for kid, expr, exp_o, exp_d in KAT:
        if a.only and kid not in a.only.split(","):
            continue
        rule = {"rule_id": kid, "expr": expr, "source_key": "kat", "file_path": "kat.yml"}
        for contract, exp in (("original", exp_o), ("declared", exp_d)):
            spec = X.M.RuleSpec(rule, C.RecIndex([]))
            best, st = X.search(spec, a.worlds, contract, workers=a.workers)
            got = "H" if best is not None else "N"
            info = None
            if best is not None:
                info = X.export_witness(spec, best, out_dir, f"{kid}_{contract}", contract)
                okp, txt = X.replay(out_dir / info["file"])
                if not okp:
                    got += "(replay failed)"
            ok = got == exp
            bad += int(not ok)
            res.append({"id": kid, "expr": expr, "contract": contract, "expected": exp, "got": got, "ok": ok,
                        "worlds": st["worlds"], "tierA": st["tierA"], "tierB": st["tierB"], "seconds": st["seconds"],
                        "facts": (info or {}).get("facts")})
            print(f"{kid:22s} {contract:9s} expected {exp} got {got:3s} {'OK' if ok else 'FAIL'} "
                  f"(worlds {st['worlds']}, tierA {st['tierA']}, tierB {st['tierB']}, {st['seconds']}s)", flush=True)
    name = "kat_results.json" if not a.only else "kat_results_partial.json"
    (out_dir / name).write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(f"KAT failures: {bad}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
