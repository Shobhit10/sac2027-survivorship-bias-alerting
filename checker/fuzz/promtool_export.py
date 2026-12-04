"""Export a fuzz case to a promtool rule-unit-test scenario (rule file + test file) and run promtool.

The test file has two test groups: `control` (no loss) and `hazard` (the loss event), with the alert sets the
oracle predicts at the chosen evaluation times (for = 0, keep_firing_for = 0, so firing == active), plus
optional promql_expr_test probes (exact samples). A scenario that passes promtool shows that Prometheus
3.15.0's own rule engine agrees with the oracle on every asserted point.
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

import yaml

from oracle_client import by_step, case_json, run_batch
from promql_ast import render

PROMTOOL = Path(__import__("os").environ.get("SILENCECHECK_PROMTOOL", "promtool"))


def _num(v):
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(float(v))


def _dur(ms):
    s = ms // 1000
    if ms % 1000:
        return f"{ms}ms"
    if s % 60 == 0:
        return f"{s // 60}m"
    return f"{s}s"


def series_text(labels):
    name = labels["__name__"]
    body = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()) if k != "__name__")
    return f"{name}{{{body}}}"


def series_values(case, s, world):
    """promtool series notation for one series in one world (repeated addition, as the oracle does)."""
    iv = s.get("interval_ms") or case.scrape_ms
    times = list(range(s.get("start_ms", 0), case.end_ms + 1, iv))
    pieces = [(s.get("start_ms", 0), s["v0"], s["slope"])] + \
             [(p["at_ms"], p["v0"], p["slope"]) for p in (s.get("pieces") or [])]
    lost = world == "loss" and s["target"] in case.loss["targets"]
    ev = case.loss["event"]
    cut = len(times)
    if lost:
        cut = sum(1 for t in times if t < case.loss["at_ms"])
    toks = []
    # segments of the generator before the cut
    seg_starts = []
    for at, v0, sl in pieces:
        k = next((i for i, t in enumerate(times) if t >= at), len(times))
        seg_starts.append((k, v0, sl))
    for j, (k, v0, sl) in enumerate(seg_starts):
        k_end = seg_starts[j + 1][0] if j + 1 < len(seg_starts) else len(times)
        k_end = min(k_end, cut)
        n = k_end - k
        if n <= 0:
            continue
        inc = sl * (iv / 1000.0)
        if n == 1:
            toks.append(_num(v0))
        elif inc == 0:
            toks.append(f"{_num(v0)}x{n - 1}")
        else:
            toks.append(f"{_num(v0)}+{_num(inc)}x{n - 1}")
    if lost and cut < len(times):
        rest = len(times) - cut
        syn = s.get("synthetic") or ""
        if ev == "removal" or (ev == "scrape_failure" and syn not in ("up", "zero", "duration")):
            toks.append("stale")
        elif ev == "scrape_failure" and syn in ("up", "zero"):
            toks.append(f"0x{rest - 1}" if rest > 1 else "0")
        elif ev == "scrape_failure" and syn == "duration":
            raise NotImplementedError("scrape_duration_seconds is not generated")
        # gap: nothing more
    return " ".join(toks) if toks else "_"


def rules_doc(case, alert_expr=None):
    rules = []
    for r in case.recs.values():
        d = {"record": r.name, "expr": render(r.expr)}
        if r.labels:
            d["labels"] = dict(r.labels)
        rules.append(d)
    rules.append({"alert": "A", "expr": alert_expr or render(case.expr)})
    return {"groups": [{"name": "fuzz", "interval": _dur(case.eval_ms), "rules": rules}]}


def _alerts_at(E, step):
    out = []
    for key, labs, v in E.get(step, ()):
        d = {k: v2 for k, v2 in sorted(labs.items()) if k != "__name__"}
        out.append({"exp_labels": d})
    return sorted(out, key=lambda x: sorted(x["exp_labels"].items()))


def _samples(els):
    out = []
    for key, labs, v in els:
        if not math.isfinite(v):
            return None
        body = ",".join(f'{k}="{x}"' for k, x in sorted(labs.items()) if k != "__name__")
        out.append({"labels": labs.get("__name__", "") + "{" + body + "}", "value": v})
    return sorted(out, key=lambda x: x["labels"])


def build_test(case, steps, probes=(), oracle_res=None, title=""):
    """Test document asserting the oracle's alert sets at `steps` (indices of eval_ms) in both worlds.
    probes: [(expr text, step)] evaluated in the loss world and asserted with exact samples."""
    exprs = [render(case.expr)] + [p for p, st in probes]
    if oracle_res is None:
        oracle_res = run_batch([case_json(case, exprs)])[0]
    if oracle_res.get("err"):
        raise RuntimeError(oracle_res["err"])
    tests = []
    for world in ("control", "loss"):
        W = oracle_res["worlds"][world]
        E = by_step(W["exprs"][0])
        t = {"name": "control" if world == "control" else "hazard", "interval": _dur(case.scrape_ms),
             "input_series": [{"series": series_text(s["labels"]), "values": series_values(case, s, world)}
                              for s in case.series],
             "alert_rule_test": [{"eval_time": _dur(st * case.eval_ms), "alertname": "A",
                                  "exp_alerts": _alerts_at(E, st)} for st in steps]}
        if world == "loss" and probes:
            pt = []
            for i, (p, st) in enumerate(probes):
                smp = _samples(by_step(W["exprs"][1 + i]).get(st, ()))
                if smp is not None and len(smp) <= 30:
                    pt.append({"expr": p, "eval_time": _dur(st * case.eval_ms), "exp_samples": smp})
            if pt:
                t["promql_expr_test"] = pt
        tests.append(t)
    return tests


def write_scenario(case, outdir, name, steps, probes=(), header=(), oracle_res=None):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    rules_name = f"{name}.rules.yml"
    (outdir / rules_name).write_text(yaml.safe_dump(rules_doc(case), sort_keys=False, width=200), encoding="utf-8")
    doc = {"rule_files": [rules_name], "evaluation_interval": _dur(case.eval_ms),
           "tests": build_test(case, steps, probes, oracle_res)}
    text = "".join(f"# {h}\n" for h in header) + yaml.safe_dump(doc, sort_keys=False, width=200)
    (outdir / f"{name}.yml").write_text(text, encoding="utf-8")
    return outdir / f"{name}.yml"


def run_promtool(test_path, timeout=300):
    p = subprocess.run([str(PROMTOOL), "test", "rules", Path(test_path).name], cwd=str(Path(test_path).parent),
                       capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr)
