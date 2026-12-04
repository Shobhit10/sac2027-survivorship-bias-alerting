r"""Lemma 1' engine check (PREREG_V2C.md section 3.6): offset invariance of rate/increase under obligation X, executed
in the Prometheus 3.15.0 engine library (checker\fuzz\oracle\oracle.exe, in-memory, no server).

Each case: one counter x with non-decreasing samples s (observed world, "loss") and s + c (complete world, "control"),
c >= 0; evaluated at one instant t: rate(x[2m]), increase(x[2m]) and the X violation expression.
Claim checked: X holds on s  =>  rate(s + c) == rate(s) up to float rounding of the shifted subtraction.
Also reported: model.extrapolated_rate agreement with the engine, and how conservative X is (X violated although the
exact zero-point clamp does not bind on s).
python -B lemma1_check.py [N]
"""
import sys

sys.dont_write_bytecode = True
import json  # noqa: E402
import math  # noqa: E402
import random  # noqa: E402
import subprocess  # noqa: E402

from model import clamp_binds, extrapolated_rate, x_ok  # noqa: E402
from repro_n1 import HERE, oracle  # noqa: E402

XEXPR = "(min_over_time(x[2m]) * (count_over_time(x[2m]) - 1)) < (1.1000001 * (max_over_time(x[2m]) - min_over_time(x[2m])))"
SEED = 1014


def gen(rng, i):
    s_ms = rng.choice([1000, 5000, 5000, 15000, 30000, 60000])
    jit = rng.choice([0.0, 0.1, 0.3])
    t_ms = 600000 + rng.randrange(0, 30000)
    ts, t = [], t_ms - 300000 + rng.randrange(0, s_ms)
    while t <= t_ms:
        tj = int(t + (rng.uniform(-jit, jit) * s_ms if jit else 0))
        if (not ts or tj > ts[-1]) and tj <= t_ms:
            ts.append(tj)
        t += s_ms
    v0 = rng.choice([0.0, rng.uniform(0, 1), rng.uniform(0, 100), 10 ** rng.uniform(2, 7)])
    mode = rng.choice(["zero", "steady", "sparse", "burst", "tail", "ramp"])
    scale = 10 ** rng.uniform(-2, 4)
    vals, v = [], v0
    for k, _ in enumerate(ts):
        vals.append(v)
        if mode == "steady":
            v += scale * rng.uniform(0.5, 1.5)
        elif mode == "sparse":
            v += rng.expovariate(1 / scale) if rng.random() < 0.2 else 0.0
        elif mode == "burst":
            v += scale * 100 if rng.random() < 0.05 else 0.0
        elif mode == "tail":
            v += scale * 100 if k == len(ts) - 2 else 0.0
        elif mode == "ramp":
            v += scale * k / len(ts)
    c = 0.0 if rng.random() < 0.1 else 10 ** rng.uniform(-3, 8)
    return {"id": str(i), "scrape_ms": 5000, "eval_ms": 30000, "start_ms": 0, "end_ms": t_ms, "q_start_ms": t_ms,
            "series": [{"labels": {"__name__": "x"}, "target": "x", "samples": [[a, b + c] for a, b in zip(ts, vals)]}],
            "loss_series": [{"labels": {"__name__": "x"}, "target": "x", "samples": [[a, b] for a, b in zip(ts, vals)]}],
            "exprs": ["rate(x[2m])", "increase(x[2m])", XEXPR], "worlds": ["control", "loss"],
            "_t": t_ms, "_c": c, "_mode": mode, "_s": s_ms}


def reviewer_case():
    """R1 review section 2.1: one counter, offsets 100 vs 0, 120 increments in the last interval."""
    ts = list(range(485000, 600001, 5000))
    vals = [0.0] * (len(ts) - 1) + [120.0]
    return {"id": "review", "scrape_ms": 5000, "eval_ms": 30000, "start_ms": 0, "end_ms": 600000,
            "q_start_ms": 600000,
            "series": [{"labels": {"__name__": "x"}, "target": "x", "samples": [[a, b + 100] for a, b in zip(ts, vals)]}],
            "loss_series": [{"labels": {"__name__": "x"}, "target": "x", "samples": [[a, b] for a, b in zip(ts, vals)]}],
            "exprs": ["rate(x[2m])", "increase(x[2m])", XEXPR], "worlds": ["control", "loss"],
            "_t": 600000, "_c": 100.0, "_mode": "review", "_s": 5000}


def val(world, k):
    r = world["exprs"][k]["r"]
    return float(r[0]["v"][0]) if r else None


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
    rng = random.Random(SEED)
    cases = [reviewer_case()] + [gen(rng, i) for i in range(n)]
    lines = "\n".join(json.dumps({k: v for k, v in c.items() if not k.startswith("_")}) for c in cases) + "\n"
    p = subprocess.run([str(oracle), "-workers", "8"], input=lines, text=True, capture_output=True, check=True)
    outs = {}
    for ln in p.stdout.splitlines():
        o = json.loads(ln)
        outs[o["id"]] = o
    st = {"cases": len(cases), "x_held": 0, "x_held_mismatch": 0, "x_violated": 0, "x_violated_mismatch": 0,
          "x_violated_clamp_not_binding": 0, "rate_absent": 0, "model_engine_max_rel_diff": 0.0,
          "x_engine_vs_model_disagree": 0, "max_rel_dev_x_held": 0.0, "by_mode": {}}
    examples = []
    for c in cases:
        o = outs[c["id"]]
        assert not o.get("err"), o
        ctl, los = o["worlds"]["control"], o["worlds"]["loss"]
        r_c, r_o = val(ctl, 0), val(los, 0)
        x_viol_engine = bool(los["exprs"][2]["r"])
        s = [(a, b) for a, b in c["loss_series"][0]["samples"]]
        m = extrapolated_rate(s, c["_t"], 120000)
        if (m is None) != (r_o is None) or (m is not None and abs(m - r_o) > 1e-12 * max(1.0, abs(r_o))):
            st["model_engine_max_rel_diff"] = max(st["model_engine_max_rel_diff"], math.inf if m is None or r_o is None
                                                  else abs(m - r_o) / max(1.0, abs(r_o)))
        if x_ok(s, c["_t"], 120000) == x_viol_engine:
            st["x_engine_vs_model_disagree"] += 1
        bm = st["by_mode"].setdefault(c["_mode"], [0, 0, 0])
        bm[0] += 1
        if r_o is None:
            st["rate_absent"] += 1
            continue
        vn = max(b for _, b in s if c["_t"] - 120000 < _ <= c["_t"])
        tol = 1e-12 * max(1.0, abs(r_o)) + 1e-15 * (abs(vn) + c["_c"])
        mism = abs(r_c - r_o) > tol
        if not x_viol_engine:
            st["x_held"] += 1
            st["max_rel_dev_x_held"] = max(st["max_rel_dev_x_held"], abs(r_c - r_o) / max(1e-300, abs(r_o)) if r_o else 0.0)
            if mism:
                st["x_held_mismatch"] += 1
                examples.append({"id": c["id"], "rate_obs": r_o, "rate_complete": r_c, "c": c["_c"]})
        else:
            st["x_violated"] += 1
            bm[1] += 1
            st["x_violated_mismatch"] += mism
            bm[2] += mism
            if not clamp_binds(s, c["_t"], 120000):
                st["x_violated_clamp_not_binding"] += 1
    rv = outs["review"]
    st["review_case"] = {"rate_offset0": val(rv["worlds"]["loss"], 0), "rate_offset100": val(rv["worlds"]["control"], 0),
                         "x_violated_on_offset0": bool(rv["worlds"]["loss"]["exprs"][2]["r"])}
    st["examples_x_held_mismatch"] = examples[:10]
    st["by_mode_note"] = "mode: [cases, X violated, X violated with rate(s+c) != rate(s)]"
    (HERE / "results" / "lemma1_check.json").write_text(json.dumps(st, indent=1), encoding="utf-8")
    print(json.dumps(st, indent=1))


if __name__ == "__main__":
    main()
