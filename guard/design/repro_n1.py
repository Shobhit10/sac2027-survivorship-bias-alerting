r"""Step 1: reproduce the review witness N1 (from an internal review round, Appendix B) verbatim.

The case construction below is the reviewer's Appendix-B code, unchanged except that it is wrapped in functions so
that v2c_*.py can reuse it, and that the raw oracle answer is written to results\n1_repro.json.
Engine: checker\fuzz\oracle\oracle.exe = github.com/prometheus/prometheus v0.315.0 (Prometheus 3.15.0, rev 5241a27).
python -B repro_n1.py [rules.yml ...]   (default: the shipped v2b rules)
"""
import json
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
R = HERE.parents[1]  # repository root (path adapted to the public repository layout)
oracle = R / "checker" / "fuzz" / "oracle" / ("oracle.exe" if sys.platform == "win32" else "oracle")
V2B = R / "guard" / "rules" / "v2b.sock-shop.rules.yml"


def evaluate(case):
    p = subprocess.run(
        [str(oracle), "-workers", "1"],
        input=json.dumps(case) + "\n",
        text=True, capture_output=True, check=True,
    )
    out = json.loads(p.stdout)
    assert not out.get("err"), out
    for world in out["worlds"].values():
        assert not world.get("rec_err"), world
        assert all(not e.get("err") for e in world["exprs"]), world
    return out["worlds"]


def n1_series():
    # B. Actual v2b guard, old detectable reset and burst.  (reviewer's code, verbatim)
    les = ["1", "5", "10", "25", "50", "100", "250",
           "500", "1000", "2500", "5000", "10000", "+Inf"]
    complete, observed = [], []
    for who in ("a1aaa", "b2bbb"):
        pod = "catalogue-aaaaaa-" + who
        labs = {"namespace": "sock-shop", "pod": pod,
                "job": "istio-pods-by-annotation", "instance": who + ":15020"}
        for le in les:
            labels = {
                "__name__": "istio_request_duration_milliseconds_bucket",
                **labs, "le": le, "destination_workload": "catalogue",
                "destination_workload_namespace": "sock-shop",
                "reporter": "destination", "source_workload": "front-end",
            }
            ctl, obs = [], []
            for t in range(0, 601, 5):
                if who == "a1aaa":
                    inc = max(0, t - 480) * 10000 / 120 if float(le) >= 100 else 0
                else:
                    inc = 148 if t == 600 and float(le) >= 250 else 0
                ctl.append([t * 1000, 10000 + inc])
                base = 0 if who == "b2bbb" and t >= 450 else 10000
                obs.append([t * 1000, base + inc])
            complete.append({"labels": labels, "target": who, "samples": ctl})
            observed.append({"labels": labels, "target": who, "samples": obs})
        for name, labels in (
            ("up", labs),
            ("kube_pod_status_ready",
             {"namespace": "sock-shop", "pod": pod, "job": "kube-state-metrics",
              "instance": "ksm:8080", "condition": "true"}),
        ):
            s = {"labels": {"__name__": name, **labels},
                 "target": who if name == "up" else "ksm",
                 "interval_ms": 5000, "v0": 1}
            complete.append(s)
            observed.append(s)
    s = {"labels": {"__name__": "up", "job": "kube-state-metrics",
                    "instance": "ksm:8080"},
         "target": "ksm", "interval_ms": 5000, "v0": 1}
    complete.append(s)
    observed.append(s)
    return complete, observed


QUERIES = [
    "paperS:catalogue_suff",
    "paperS:catalogue_p99_dest_ms",
    "paperS:catalogue_p99_dest_ms > 150",
    "max(resets(istio_request_duration_milliseconds_bucket[2m15s]))",
    "min(count_over_time(istio_request_duration_milliseconds_bucket[2m]))",
]


def records(path):
    rules = yaml.safe_load(Path(path).read_text(encoding="utf-8"))["groups"][0]["rules"]
    return [{"record": x["record"], "expr": x["expr"]} for x in rules if "record" in x]


def run_n1(path, start_ms=0, q_start_ms=600000):
    complete, observed = n1_series()
    return evaluate({
        "id": "review-v2b-old-reset-burst",
        "scrape_ms": 5000, "eval_ms": 30000,
        "start_ms": start_ms, "end_ms": 600000, "q_start_ms": q_start_ms,
        "series": complete, "loss_series": observed,
        "rec": records(path), "exprs": QUERIES, "worlds": ["control", "loss"],
    })


def first_values(worlds):
    """-> {world: [value at the last step of each query or None]}"""
    out = {}
    for w, res in worlds.items():
        row = []
        for e in res["exprs"]:
            vals = [s["v"][-1] for s in e["r"]] if e["r"] else []
            row.append(vals[0] if len(vals) == 1 else (vals or None))
        out[w] = row
    return out


if __name__ == "__main__":
    paths = sys.argv[1:] or [str(V2B)]
    ver = subprocess.run([str(oracle), "-version"], capture_output=True, text=True).stdout.strip()
    rep = {"engine": ver, "queries": QUERIES, "runs": {}}
    for p in paths:
        w = run_n1(p)
        rep["runs"][Path(p).name] = {"summary": first_values(w), "raw": w}
        print(Path(p).name)
        for world, row in first_values(w).items():
            print(" ", world, row)
    print("engine:", ver)
    (HERE / "results").mkdir(exist_ok=True)
    tag = "n1_repro.json" if paths == [str(V2B)] else "n1_repro_" + "_".join(Path(p).stem for p in paths) + ".json"
    (HERE / "results" / tag).write_text(json.dumps(rep, indent=1), encoding="utf-8")
