"""E3 known-answer tests (PROTOCOL.md Section 6) plus a parser self-test of the oracle on real promtool output.

Each KAT is a tiny synthetic rule (not from the corpus), run through exactly the code path of run_e3.py
(prepare_bundle.build_records -> run_e3.process_rule). Results: results/KAT_RESULTS.json.

  python kat_e3.py --promtool <promtool> --selx selx\\selx.exe [--K 150] [--batch 10]
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
E3 = os.path.dirname(HERE)

import oracle_e3  # noqa: E402
import prepare_bundle  # noqa: E402
import run_e3  # noqa: E402

KATS = [
    ("k1", 'histogram_quantile(0.99, sum by (le) (rate(http_request_duration_seconds_bucket[2m]))) > 0.15', {"H"}),
    ("k2", "max by (instance) (node_load1) > 3", {"N"}),
    ("k3", "sum(rate(http_requests_errors_total[5m])) / sum(rate(http_requests_total[5m])) > 0.05", {"H"}),
    ("k4", "avg(queue_depth) > 5", {"H"}),
    ("k5", "sum(rate(http_requests_total[5m])) < 1", {"N", "V"}),
    ("k6", 'absent(up{job="app"})', {"N", "V"}),
    ("k7", "node_memory_free_bytes < 100", {"N"}),
    ("k8", "sum by (node) (container_restarts_total) > 5", {"H"}),
]

# Oracle parser self-test: a fixed rule/test pair whose promtool output is known exactly.
PROBE_RULES = """groups:
  - name: probe
    rules:
      - alert: E3_ALERT
        expr: "avg by (job) (queue_depth) > 5"
        labels:
          severity: "crit\\"ical \\\\ x\\nnew é"
      - alert: E3_ERR
        expr: "a / on(job) b"
"""
PROBE_TEST = """rule_files:
  - "rules.yml"
evaluation_interval: 30s
tests:
  - name: "g0"
    interval: 30s
    input_series:
      - series: 'queue_depth{job="app", instance="i0"}'
        values: "1+0x3 10+0x6"
      - series: 'queue_depth{job="web", instance="i1"}'
        values: "1+0x3 10+0x2 stale"
    alert_rule_test:
      - eval_time: 60s
        alertname: E3_ALERT
        exp_alerts: []
      - eval_time: 2m
        alertname: E3_ALERT
        exp_alerts: []
      - eval_time: 3m30s
        alertname: E3_ALERT
        exp_alerts: []
  - name: "g1"
    interval: 30s
    input_series:
      - series: 'a{job="x", instance="1"}'
        values: "1+0x5"
      - series: 'b{job="x", instance="1"}'
        values: "1+0x5"
      - series: 'b{job="x", instance="2"}'
        values: "1+0x5"
    alert_rule_test:
      - eval_time: 60s
        alertname: E3_ERR
        exp_alerts: []
  - name: "g2"
    interval: 30s
    input_series:
      - series: 'queue_depth{job="app", instance="i0"}'
        values: "1+0x5"
    alert_rule_test:
      - eval_time: 60s
        alertname: E3_ALERT
        exp_alerts: []
"""


def oracle_selftest(promtool, workdir):
    d = os.path.join(workdir, "probe")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "rules.yml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(PROBE_RULES)
    with open(os.path.join(d, "test.yml"), "w", encoding="utf-8", newline="\n") as f:
        f.write(PROBE_TEST)
    pr = oracle_e3.run_promtool(promtool, os.path.join(d, "test.yml"))
    sev = 'crit"ical \\ x\nnew é'
    k_app = (("alertname", "E3_ALERT"), ("job", "app"), ("severity", sev))
    k_web = (("alertname", "E3_ALERT"), ("job", "web"), ("severity", sev))
    checks = {
        "exit_code_1": pr.exit_code == 1,
        "t60_empty": pr.firing("g0", 60) == set(),
        "t120_two_keys": pr.firing("g0", 120) == {k_app, k_web},
        "t210_stale_key_gone": pr.firing("g0", 210) == {k_app},
        "g1_eval_error": bool(pr.groups.get("g1", {}).get("eval_errors"))
                         and "many-to-many" in pr.groups["g1"]["eval_errors"][0],
        "g2_no_failure": "g2" in pr.groups and pr.group_error("g2") is None and pr.firing("g2", 60) == set(),
        "stderr_crosscheck": pr.crosscheck_ok is True,
        "no_file_errors": not pr.file_errors,
    }
    return {"ok": all(checks.values()), "checks": checks, "promtool_seconds": round(pr.seconds, 3)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--promtool", required=True)
    ap.add_argument("--selx", required=True)
    ap.add_argument("--K", type=int, default=run_e3.K_DEFAULT)
    ap.add_argument("--batch", type=int, default=run_e3.BATCH_DEFAULT)
    ap.add_argument("--only", default=None, help="comma-separated KAT ids")
    ap.add_argument("--out", default=os.path.join(E3, "results", "KAT_RESULTS.json"))
    ap.add_argument("--run-dir", default=os.path.join(E3, "runs", "kat"))
    a = ap.parse_args(argv)
    a.run_dir = os.path.abspath(a.run_dir)
    a.out = os.path.abspath(a.out)
    t0 = time.time()
    tmp = tempfile.mkdtemp(prefix="sacx_e3_kat_")
    try:
        selftest = oracle_selftest(a.promtool, tmp)
        print("oracle self-test:", json.dumps(selftest), flush=True)
        kats = [k for k in KATS if not a.only or k[0] in a.only.split(",")]
        specs = [{"rule_id": f"kat_{kid}", "key": f"kat/{kid}", "corpus": None, "expr": expr, "for_seconds": 0,
                  "keep_firing_for": None, "labels": {}} for kid, expr, _ in kats]
        recs = prepare_bundle.build_records(specs, a.selx)
        wdir = os.path.join(a.run_dir, "witnesses")
        for kid, _, _ in kats:  # fresh witnesses for the KATs of this invocation only
            shutil.rmtree(os.path.join(wdir, f"kat_{kid}"), ignore_errors=True)
        opts = {"promtool": a.promtool, "K": a.K, "batch": a.batch, "promtool_timeout": 600,
                "max_mode_seconds": run_e3.MODE_CAP_DEFAULT,
                "witness_dir": wdir, "witness_root_rel": a.run_dir, "tmp_dir": tmp, "keep_tmp": False,
                "promtool_version": run_e3.promtool_version(a.promtool)}
        os.makedirs(a.run_dir, exist_ok=True)
        rows = []
        for (kid, expr, expected), rec in zip(kats, recs):
            res = run_e3.process_rule(rec, opts)
            with open(os.path.join(a.run_dir, f"kat_{kid}.json"), "w", encoding="utf-8", newline="\n") as fo:
                json.dump(res, fo, indent=1, sort_keys=True, default=list)
            worlds = sum(m["worlds_run"] for m in res["modes"].values())
            calls = sum(m["promtool_calls"] for m in res["modes"].values())
            psec = sum(m["promtool_seconds"] for m in res["modes"].values())
            row = {"kat": kid, "expr": expr, "expected": sorted(expected), "label": res["label"],
                   "pass": res["label"] in expected, "reason": res.get("reason"),
                   "modes": {m: {k: v[k] for k in ("label", "scenarios", "na", "valid", "control_invalid",
                                                   "control_errors", "loss_errors",
                                                   "owned_resolution_scenarios", "pre_loss_mismatch",
                                                   "crosscheck_fail", "replay_failed", "promtool_calls",
                                                   "worlds_run", "promtool_seconds", "seconds", "na_reasons",
                                                   "truncated", "scenarios_tried")}
                             | {"hazard": ({"j": v["hazard"]["j"], "key": v["hazard"]["key"],
                                            "first_missing_t": v["hazard"]["first_missing_t"],
                                            "not_firing_at_T_end": v["hazard"]["not_firing_at_T_end"],
                                            "witness": v["hazard"]["witness"]} if v["hazard"] else None),
                                "first_owned": v["first_owned"]}
                             for m, v in res["modes"].items()},
                   "timeline": res.get("timeline"), "seconds": res["seconds"],
                   "worlds_run": worlds, "promtool_calls": calls, "promtool_seconds": round(psec, 3)}
            rows.append(row)
            print(f"{kid}: {res['label']} (expected {'/'.join(sorted(expected))}) "
                  f"{'PASS' if row['pass'] else 'FAIL'} {res['seconds']:.1f}s "
                  + " ".join(f"{m}={v['label']}[{v['scenarios']}sc,{v['valid']}v]" for m, v in res["modes"].items()),
                  flush=True)
        tot_worlds = sum(r["worlds_run"] for r in rows)
        tot_psec = sum(r["promtool_seconds"] for r in rows)
        invocation = {"kats": [r["kat"] for r in rows], "K": a.K, "batch": a.batch,
                      "seconds": round(time.time() - t0, 1), "oracle_selftest_ok": selftest["ok"],
                      "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        invocations = [invocation]
        if a.only and os.path.exists(a.out):  # merge with the KATs of earlier invocations (same K required)
            with open(a.out, encoding="utf-8") as f:
                old = json.load(f)
            if old.get("K") == a.K and old.get("batch") == a.batch:
                have = {r["kat"] for r in rows}
                rows = sorted([r for r in old["kats"] if r["kat"] not in have] + rows, key=lambda r: r["kat"])
                invocations = old.get("invocations", []) + invocations
                selftest = selftest if not old.get("oracle_selftest") else {
                    "ok": selftest["ok"] and old["oracle_selftest"]["ok"], "checks": selftest["checks"],
                    "promtool_seconds": selftest["promtool_seconds"], "runs": len(invocations)}
            tot_worlds = sum(r["worlds_run"] for r in rows)
            tot_psec = sum(r["promtool_seconds"] for r in rows)
        out = {"protocol": "E3 PROTOCOL.md Section 6", "harness_version": run_e3.HARNESS_VERSION,
               "promtool": opts["promtool_version"], "selx": recs[0]["selx_version"] if recs else None,
               "K": a.K, "K_protocol": run_e3.K_DEFAULT, "batch": a.batch, "oracle_selftest": selftest,
               "all_pass": selftest["ok"] and len(rows) == len(KATS) and all(r["pass"] for r in rows),
               "kats": rows, "invocations": invocations,
               "timing": {"kat_seconds_sum": round(sum(r["seconds"] for r in rows), 1), "worlds_run": tot_worlds,
                          "promtool_seconds": round(tot_psec, 2),
                          "promtool_seconds_per_world": round(tot_psec / tot_worlds, 4) if tot_worlds else None,
                          "promtool_calls": sum(r["promtool_calls"] for r in rows)},
               "platform": sys.platform}
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, sort_keys=False, default=list)
        print(json.dumps({"all_pass": out["all_pass"], "timing": out["timing"]}), flush=True)
        return 0 if out["all_pass"] else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
