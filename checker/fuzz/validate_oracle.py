"""Oracle validation against promtool 3.15.0.

Part A, existing scenarios (`../_discharge_tests/promtool/*.yml`: the 14 v1.2 adversarial scenarios plus the 12
discharge scenarios). Each test group is converted to an oracle case with the explicit samples promtool would
load (series notation expanded by repeated addition, `stale` = StaleNaN, `_` = no sample). The oracle evaluates
the rules; the alerting lifecycle of rules/alerting.go (for, keep_firing_for) is simulated on its output; the
alert sets at every `alert_rule_test` eval_time and the samples of every `promql_expr_test` are compared with
the expectations in the file (which promtool passes; checked here too).

Part B, generated cases: random fuzz cases (all three loss events, recording rules, hazards) are exported with
the oracle-predicted alert sets at t_pre and every evaluation after the loss, in both worlds, plus probes, and
run through promtool. A pass means that promtool agrees with the oracle on every asserted point.

    python validate_oracle.py [--random 200] [--seed-base 7000000]
Writes results/oracle_validation.json and the scenario files of part B under results/oracle_validation/.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import pipeline  # noqa: E402
import promtool_export as pe  # noqa: E402
from oracle_client import by_step, run_batch  # noqa: E402
from prop import Plan  # noqa: E402

DISCHARGE = HERE.parent / "_discharge_tests" / "promtool"
NUM = r"[-+]?(?:\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?|Inf|NaN)"
UNUM = r"(?:\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?)"
RE_EXP = re.compile(rf"^(?P<a>{NUM})(?:(?P<s>[-+])(?P<b>{UNUM}))?x(?P<n>\d+)$")
RE_VAL = re.compile(rf"^{NUM}$")


def dur_ms(s):
    s = str(s)
    tot = 0
    for v, u in re.findall(r"(\d+)(ms|s|m|h|d)", s):
        tot += int(v) * {"ms": 1, "s": 1000, "m": 60000, "h": 3600000, "d": 86400000}[u]
    return tot


def fparse(x):
    return {"Inf": math.inf, "+Inf": math.inf, "-Inf": -math.inf, "NaN": math.nan}.get(x, None) \
        if x in ("Inf", "+Inf", "-Inf", "NaN") else float(x)


def expand_values(text, interval_ms):
    """promtool series notation -> [(t_ms, value | 'stale')] (omitted points have no sample)."""
    out, k = [], 0
    for tok in str(text).split():
        if tok == "stale":
            out.append((k * interval_ms, "stale"))
            k += 1
            continue
        if tok == "_":
            k += 1
            continue
        m = re.match(r"^_x(\d+)$", tok)
        if m:
            k += int(m.group(1))
            continue
        m = RE_EXP.match(tok)
        if m:
            a = fparse(m.group("a"))
            b = 0.0 if m.group("b") is None else float(m.group("b")) * (-1 if m.group("s") == "-" else 1)
            for _ in range(int(m.group("n")) + 1):
                out.append((k * interval_ms, a))
                a += b
                k += 1
            continue
        if RE_VAL.match(tok):
            out.append((k * interval_ms, fparse(tok)))
            k += 1
            continue
        raise ValueError(f"unsupported series token {tok!r}")
    return out


def parse_series_name(s):
    m = re.match(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)?\{(.*)\}$", s.strip())
    if not m:
        return {"__name__": s.strip()}
    labels = {"__name__": m.group(1)} if m.group(1) else {}
    for k, v in re.findall(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*"((?:[^"\\]|\\.)*)"', m.group(2)):
        labels[k] = v
    return labels


def simulate_alerts(outputs, eval_ms, nsteps, hold_ms, keep_ms):
    """rules/alerting.go lifecycle. outputs: {step: set(frozenset labels)} -> {step: set(firing keys)}."""
    active, firing = {}, {}
    for st in range(nsteps):
        ts = st * eval_ms
        cur = outputs.get(st, set())
        for k in cur:
            a = active.get(k)
            if a is None or a["state"] == "inactive":
                active[k] = {"state": "pending", "activeAt": ts, "keepSince": None}
            else:
                a["keepSince"] = None
        for k, a in list(active.items()):
            if k in cur or a["state"] == "inactive":
                continue
            if a["state"] == "pending":
                del active[k]
                continue
            if keep_ms > 0:
                if a["keepSince"] is None:
                    a["keepSince"] = ts
                if ts - a["keepSince"] < keep_ms:
                    continue
            a["state"] = "inactive"
        for k, a in active.items():
            if a["state"] == "pending" and k in cur and ts - a["activeAt"] >= hold_ms:
                a["state"] = "firing"
        firing[st] = {k for k, a in active.items() if a["state"] == "firing"}
    return firing


def validate_file(path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    rdoc = yaml.safe_load((path.parent / doc["rule_files"][0]).read_text(encoding="utf-8"))
    eval_ms = dur_ms(doc.get("evaluation_interval", "1m"))
    recs, alerts = [], []
    for g in rdoc["groups"]:
        for r in g["rules"]:
            if "record" in r:
                recs.append({"record": r["record"], "expr": r["expr"], "labels": r.get("labels") or {}})
            else:
                alerts.append(r)
    res = {"file": path.name, "groups": [], "agree": True, "points": 0, "mismatches": []}
    for t in doc["tests"]:
        iv = dur_ms(t.get("interval", "1m"))
        series = []
        maxt = 0
        for s in t["input_series"]:
            smp = expand_values(s["values"], iv)
            maxt = max([maxt] + [x[0] for x in smp])
            series.append({"labels": parse_series_name(s["series"]), "target": "x",
                           "samples": [[t_, v if isinstance(v, str) or math.isfinite(v) else
                                        ("NaN" if math.isnan(v) else ("+Inf" if v > 0 else "-Inf"))]
                                       for t_, v in smp]})
        times = [dur_ms(a["eval_time"]) for a in t.get("alert_rule_test", [])] + \
                [dur_ms(p["eval_time"]) for p in t.get("promql_expr_test", [])]
        end = max([maxt] + times)
        end = ((end + eval_ms - 1) // eval_ms) * eval_ms
        probes = [p["expr"] for p in t.get("promql_expr_test", [])]
        case = {"id": f"{path.stem}:{t['name']}", "scrape_ms": iv, "eval_ms": eval_ms, "start_ms": 0, "end_ms": end,
                "series": series, "rec": recs, "exprs": [a["expr"] for a in alerts] + probes, "worlds": ["control"]}
        r = run_batch([case])[0]
        if r.get("err") or r["worlds"]["control"].get("rec_err"):
            res["agree"] = False
            res["mismatches"].append(f"{t['name']}: oracle error {r.get('err') or r['worlds']['control']['rec_err']}")
            continue
        W = r["worlds"]["control"]
        nsteps = end // eval_ms + 1
        fired = {}
        for i, a in enumerate(alerts):
            E = by_step(W["exprs"][i])
            outs = {}
            for st, els in E.items():
                outs[st] = set()
                for key, labs, v in els:
                    lab = dict(key)
                    lab.update({k: str(v2) for k, v2 in (a.get("labels") or {}).items()})
                    lab["alertname"] = a["alert"]
                    outs[st].add(frozenset(lab.items()))
            fired[a["alert"]] = simulate_alerts(outs, eval_ms, nsteps, dur_ms(a.get("for", "0s")),
                                                dur_ms(a.get("keep_firing_for", "0s")))
        for at in t.get("alert_rule_test", []):
            st = dur_ms(at["eval_time"]) // eval_ms
            got = fired.get(at["alertname"], {}).get(st, set())
            exp = set()
            for e in at.get("exp_alerts") or []:
                lab = {k: str(v) for k, v in (e.get("exp_labels") or {}).items()}
                lab["alertname"] = at["alertname"]
                exp.add(frozenset(lab.items()))
            res["points"] += 1
            if got != exp:
                res["agree"] = False
                res["mismatches"].append(f"{t['name']} {at['eval_time']} {at['alertname']}: exp {sorted(map(sorted, exp))} "
                                         f"got {sorted(map(sorted, got))}")
        for i, p in enumerate(t.get("promql_expr_test", [])):
            st = dur_ms(p["eval_time"]) // eval_ms
            els = by_step(W["exprs"][len(alerts) + i]).get(st, [])
            got = {(frozenset((k, v) for k, v in labs.items()), v) for key, labs, v in els}
            exp = set()
            for e in p.get("exp_samples") or []:
                lab = parse_series_name(e["labels"]) if e["labels"].strip() != "{}" else {}
                lab = {k: v for k, v in lab.items() if not (k == "__name__" and v is None)}
                exp.add((frozenset(lab.items()), float(e["value"])))
            res["points"] += 1
            if got != exp:
                res["agree"] = False
                res["mismatches"].append(f"{t['name']} probe {p['expr']} @ {p['eval_time']}: exp {sorted(exp, key=str)} "
                                         f"got {sorted(got, key=str)}")
        res["groups"].append(t["name"])
    code, out = pe.run_promtool(path)
    res["promtool_pass"] = code == 0
    return res


def part_b(n, seed_base, outdir):
    """Random fuzz cases exported with oracle-predicted alert sets; promtool must pass."""
    cases, _ = pipeline.make_cases(range(seed_base, seed_base + 6 * n))
    # stratify: every loss event, recording rules, and cases whose oracle shows a post-drain resolution
    from collections import Counter
    from adapter import Checker  # noqa: F401  (not needed: no checker in part B)
    picked, cnt = [], Counter()
    plans = {c.id: Plan(c) for c in cases}
    from oracle_client import case_json
    res = run_batch([case_json(c, plans[c.id].exprs, plans[c.id].subs) for c in cases])
    resd = {c.id: r for c, r in zip(cases, res)}
    for c in cases:
        r = resd[c.id]
        if r.get("err") or any(w.get("rec_err") or w["exprs"][0].get("err") for w in r["worlds"].values()):
            continue
        tags = [c.loss["event"]] + (["rec"] if c.recs else [])
        Ec = by_step(r["worlds"]["control"]["exprs"][0])
        El = by_step(r["worlds"]["loss"]["exprs"][0])
        if any(Ec.get(s) for s in Ec) and any({e[0] for e in Ec.get(s, ())} != {e[0] for e in El.get(s, ())} for s in Ec):
            tags.append("diverges")
        want = (cnt["rec"] < n // 5 and "rec" in tags) or (cnt["diverges"] < n // 2 and "diverges" in tags) or \
            cnt[c.loss["event"]] < n // 4
        if want and len(picked) < n:
            picked.append(c)
            cnt.update(tags)
    rows = []
    for c in picked:
        p = plans[c.id]
        sp = c.t_pre_ms // c.eval_ms
        last = c.end_ms // c.eval_ms
        steps = [sp] + [s for s in range(sp + 1, last + 1) if s * c.eval_ms > c.tau_ms]
        probes = [(p.leaves[0]["pre_text"], last)]
        path = pe.write_scenario(c, outdir, c.id, steps, probes,
                                 header=[f"oracle validation (part B), generator seed {c.seed}",
                                         f"loss: {c.loss}"])
        code, out = pe.run_promtool(path)
        rows.append({"id": c.id, "seed": c.seed, "event": c.loss["event"], "recs": len(c.recs),
                     "expr": c.expr_text(), "points": 2 * len(steps) + 1, "promtool_pass": code == 0,
                     "output": out[-1500:] if code else ""})
    return rows, dict(cnt)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--random", type=int, default=200)
    ap.add_argument("--seed-base", type=int, default=7000000)
    args = ap.parse_args(argv)
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    a = [validate_file(p) for p in sorted(DISCHARGE.glob("*.yml")) if not p.name.endswith(".rules.yml")]
    b, strata = part_b(args.random, args.seed_base, out / "oracle_validation")
    summ = {"part_a": {"files": len(a), "agree": sum(r["agree"] for r in a),
                       "promtool_pass": sum(r["promtool_pass"] for r in a), "points": sum(r["points"] for r in a),
                       "v12_files": sum(1 for r in a if r["file"].startswith("v12_")),
                       "v12_agree": sum(1 for r in a if r["file"].startswith("v12_") and r["agree"])},
            "part_b": {"cases": len(b), "promtool_pass": sum(r["promtool_pass"] for r in b),
                       "points": sum(r["points"] for r in b), "strata": strata, "seed_base": args.seed_base},
            "a": a, "b": b}
    (out / "oracle_validation.json").write_text(json.dumps(summ, indent=1), encoding="utf-8")
    print(json.dumps({k: summ[k] for k in ("part_a", "part_b")}, indent=1))
    for r in a:
        if not r["agree"]:
            print("A MISMATCH", r["file"], r["mismatches"][:3])
    for r in b:
        if not r["promtool_pass"]:
            print("B FAIL", r["id"], r["expr"], r["output"][:600])


if __name__ == "__main__":
    main()
