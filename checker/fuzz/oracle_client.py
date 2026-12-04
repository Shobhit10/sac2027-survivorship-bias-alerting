"""Runs the Go oracle (oracle/oracle.exe) on a batch of cases (one process per batch, stdin/stdout JSONL)."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORACLE = HERE / "oracle" / ("oracle.exe" if os.name == "nt" else "oracle")
SERIES_KEYS = ("labels", "target", "synthetic", "start_ms", "stop_ms", "interval_ms", "v0", "slope", "pieces",
               "samples")


def series_spec(s):
    return {k: s[k] for k in SERIES_KEYS if k in s and s[k] is not None}


def case_json(case, exprs, subs=(), worlds=None, q_range=None, loss=True):
    d = {"id": case.id, "scrape_ms": case.scrape_ms, "eval_ms": case.eval_ms, "start_ms": 0,
         "end_ms": case.end_ms, "series": [series_spec(s) for s in case.series], "rec": case.rec_list(),
         "exprs": list(exprs), "sub": list(subs)}
    if loss:
        d["loss"] = case.loss
    if worlds:
        d["worlds"] = list(worlds)
    if q_range:
        d["q_start_ms"], d["q_end_ms"] = q_range
    return d


def run_batch(items, workers=None, timeout=900):
    """items: list of dicts (oracle case JSON). Returns the results in the same order."""
    if not items:
        return []
    data = ("\n".join(json.dumps(x, separators=(",", ":")) for x in items) + "\n").encode()
    cmd = [str(ORACLE)]
    if workers:
        cmd.append(f"-workers={workers}")
    p = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"oracle failed ({p.returncode}): {p.stderr.decode(errors='replace')[:2000]}")
    out = [json.loads(line) for line in p.stdout.decode().splitlines() if line.strip()]
    if len(out) != len(items):
        raise RuntimeError(f"oracle returned {len(out)} results for {len(items)} cases")
    return out


def fval(v):
    if isinstance(v, str):
        return {"NaN": float("nan"), "+Inf": float("inf"), "-Inf": float("-inf")}[v]
    return float(v)


def by_step(expr_res):
    """{step: [(labels_without_name(frozenset), labels(dict), value)]} from one oracle expression result."""
    out = {}
    for s in expr_res.get("r") or ():
        lab = s["l"]
        key = frozenset((k, v) for k, v in lab.items() if k != "__name__")
        for st, v in zip(s.get("s") or (), s.get("v") or ()):
            out.setdefault(st, []).append((key, lab, fval(v)))
    return out
