"""Step 1: reproduce review R1 finding N2 (REVIEW_R1_FINAL Appendix A) on the FROZEN v1.6 bytes.

    python -B repro_n2.py [--checker v16|v161]     # writes repro/N2_<checker>.json

Classification of `(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)` under the shipped default and under the
explicit composite `(job, instance)` identity, plus the engine (fuzz oracle = Prometheus engine, in memory): two
targets under jobs a and b share `instance="shared:80"`; target b is removed at 60 s.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ORACLE = ROOT / "checker" / "fuzz" / "oracle" / "oracle.exe"
EXPR = '(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)'


def evaluate(case):
    p = subprocess.run([str(ORACLE), "-workers", "1"], input=json.dumps(case) + "\n", text=True,
                       capture_output=True, check=True)
    out = json.loads(p.stdout)
    assert not out.get("err"), out
    for world in out["worlds"].values():
        assert not world.get("rec_err"), world
        assert all(not e.get("err") for e in world["exprs"]), world
    return out["worlds"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--checker", default="v16", choices=("v16", "v161"))
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT / "checker" / a.checker))
    from silencecheck import __version__
    from silencecheck.api import classify
    res = {"checker": a.checker, "version": __version__, "expr": EXPR, "classification": []}
    for name, identity in (("shipped default", None),
                           ("explicit composite (job, instance)",
                            {"identity": ["instance", "job"], "nonpinning": ["job"], "instance_relabelled": True})):
        row = classify(EXPR, identity=identity)
        res["classification"].append({"config": name, "level": row["level"], "warn_pairs": row["warn_pairs"],
                                      "identity_config": row["identity_config"],
                                      **({"assurance": row["assurance"], "conditions": row.get("conditions")}
                                         if "assurance" in row else {})})
    series = [{"labels": {"__name__": n, "job": j, "instance": "shared:80"}, "target": j, "interval_ms": 5000,
               "v0": v} for n, j, v in (("x", "a", 2), ("y", "b", 1))]
    worlds = evaluate({"id": "review-cross-job", "scrape_ms": 5000, "eval_ms": 30000, "start_ms": 0,
                       "end_ms": 600000, "q_start_ms": 540000, "series": series,
                       "loss": {"targets": ["b"], "event": "removal", "at_ms": 60000},
                       "exprs": [EXPR, 'x{job="a"}'], "worlds": ["control", "loss"]})
    eng = {}
    for w, body in worlds.items():
        eng[w] = [{"expr": e.get("expr", i), "result": e.get("result", e.get("samples", e))}
                  for i, e in enumerate(body["exprs"])]
    res["engine"] = eng
    res["engine_raw"] = worlds
    out = HERE / f"N2_{a.checker}.json"
    out.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    for c in res["classification"]:
        print(c["config"], c["level"], c["warn_pairs"], "instance_relabelled=",
              c["identity_config"]["instance_relabelled"], c.get("assurance", ""))
    print(json.dumps(worlds)[:1500])


if __name__ == "__main__":
    main()
