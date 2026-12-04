"""Multi-job witness builder (MJW, PREREG_V161 §5.3): promtool 3.15.0 scenarios in which one endpoint
(`instance="shared:80"`) is scraped by several jobs and one job's target is removed.

Phase W-dup: the endpoint exports one value per series and every job scrapes all of it (identical copies per job).
Phase W-diff (only if W-dup fails): each job's copy of a series may be absent or have its own value.
Search: candidates are pre-screened with the fuzz oracle (Prometheus engine, in memory; post-drain key loss while the
key carries no label of the removed job), up to N_ENGINE_KEEP engine-positive candidates per phase go to promtool.
Confirmation (frozen witness criteria, witness.evaluate, adapted): the control fires at every check minute; the hazard
world fires before the removal and is resolved from t_check on; a resolved alert instance carries no `job` label of the
removed target; plus a promql_expr_test that the surviving targets still report at t_check. Confirmed candidates are
written as <rule>.rules.yml/<rule>.yml and replayed (SUCCESS required).
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import subprocess

import yaml

from silencecheck.analyzer import CHECKER_FIXES, Analyzer
from silencecheck.api import recording_index
from silencecheck.config import HISTOGRAM_FNS, RANGE_COUNTER_FNS
from silencecheck.contract import def_config
from silencecheck.promtool_io import compress, duration_min, nonmatching, parse_failures, run_promtool, sample_regex
from silencecheck.tree import walk

EP = "shared:80"
GROUP = "g"
N_ENGINE = {"dup": 600, "diff": 1500}
N_ENGINE_KEEP = 12
FACTORS = (0.0, 0.5, 1.5, 2.0, 3.0, 10.0, None)
FRACTIONS = (0.01, 0.05, 0.1, 0.12, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99)
ORACLE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "fuzz", "oracle", "oracle.exe")
COUNTER_FNS = RANGE_COUNTER_FNS | {"resets", "deriv", "delta", "idelta", "predict_linear"}


class Unsupported(Exception):
    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail = reason, detail


def _kids(n):
    k = n.kind
    if k in ("paren", "neg", "subq"):
        return [n.expr]
    if k == "matrix":
        return [n.sel]
    if k == "agg":
        return ([n.param] if n.param is not None else []) + [n.expr]
    if k == "bin":
        return [n.lhs, n.rhs]
    if k == "call":
        return list(n.args)
    return []


def _tree(rule, index):
    d = def_config()
    an = Analyzer(d["identity"], index, nonpinning=d["nonpinning"], instance_relabelled=d["instance_relabelled"],
                  fixes=CHECKER_FIXES)
    an.last = None
    an.analyze_rule(rule)
    if an.last is None:
        raise Unsupported("parse")
    return an.last[0]


class Model:
    def __init__(self, rule, index):
        self.rule = rule
        self.root = _tree(rule, index)
        self.alert = "W" + re.sub(r"\W", "_", str(rule.get("rule_id") or "rule"))
        self.for_min = duration_min(rule.get("for")) or 0.0
        self.kff_min = duration_min(rule.get("keep_firing_for")) or 0.0
        self.leaves, self.rec_defs, self.ranges, self.offsets = [], [], [], [0.0]
        self.mentioned = set()
        self._visit(self.root, [], False)
        for n in walk(self.root):
            if n.kind == "agg" and n.grouping is not None:
                self.mentioned |= set(n.grouping[1])
            elif n.kind == "bin":
                if n.matching is not None:
                    self.mentioned |= set(n.matching[1])
                self.mentioned |= set(n.include or ())
            elif n.kind == "call" and n.fname in HISTOGRAM_FNS:
                raise Unsupported("histogram")
        self.mentioned -= {"__name__", "job", "instance", "le"}
        self.consts = sorted({float(n.val) for n in walk(self.root) if n.kind == "num" and n.val is not None
                              and math.isfinite(float(n.val))})
        cl = [abs(float(n.val)) for n in walk(self.root) if n.kind == "num" and n.val is not None
              and math.isfinite(float(n.val)) and float(n.val) not in (0.0, 1.0)][:6]
        prods = set()
        for i in range(len(cl)):
            for j in range(i + 1, len(cl)):
                prods.add(cl[i] * cl[j])
                for k in range(j + 1, len(cl)):
                    prods.add(cl[i] * cl[j] * cl[k])
        self.products = sorted(p for p in prods if p < 1e13)
        self.has_time = any(n.kind == "call" and n.fname in ("time", "timestamp") for n in walk(self.root))
        self._templates()
        w = max(self.ranges or [0.0]) + max(self.offsets)
        self.step_s = 15 if (self.ranges and min(self.ranges) < 2) else 60
        self.t_loss = int(max(30, math.ceil(self.for_min + w) + 12))
        self.t_check = int(self.t_loss + math.ceil(self.kff_min + w) + 6)
        self.t_end = self.t_check + 2
        if self.t_end > 3 * 1440:
            raise Unsupported("for_too_long")
        self.check = sorted(set(range(self.t_loss - 6, self.t_loss)) | {self.t_check, self.t_check + 1, self.t_end})

    def _visit(self, n, push, counter):
        k = n.kind
        if k == "sel":
            self.leaves.append((n, list(push), counter))
            self.offsets.append(float(getattr(n, "offset_s", 0.0) or 0.0) / 60.0)
            return
        if k == "rec":
            if not n.defs:
                raise Unsupported("unresolved_recording_rule")
            for d in n.defs:
                if d not in self.rec_defs:
                    self.rec_defs.append(d)
                extra = [(lab, op, v) for (lab, op, v) in n.sel.matchers if lab != "__name__" and lab not in d.labels]
                self._visit(d.node, push + extra, counter)
            return
        if k == "matrix":
            self.ranges.append(n.range_s / 60.0)
            self._visit(n.sel, push, counter)
            return
        if k == "subq":
            raise Unsupported("subquery")
        if k == "call":
            for a in n.args:
                self._visit(a, push, counter or n.fname in COUNTER_FNS)
            return
        for c in _kids(n):
            self._visit(c, push, counter)

    def _templates(self):
        self.templates, seen = [], {}
        for sel, push, counter in self.leaves:
            name = sel.name
            if not name:
                eq = [v for (lab, op, v) in sel.matchers if lab == "__name__" and op == "Equal"]
                rx = [v for (lab, op, v) in sel.matchers if lab == "__name__" and op == "Re"]
                name = eq[0] if eq else (sample_regex(rx[0]) if rx else None)
            if not name:
                raise Unsupported("regex", "no metric name")
            labs = {g: GROUP for g in self.mentioned}
            job = None
            for lab, op, v in list(sel.matchers) + push:
                if lab == "__name__":
                    continue
                if lab == "le":
                    raise Unsupported("histogram")
                if lab == "job":
                    if op == "Equal":
                        job = v
                    elif op == "Re":
                        job = sample_regex(v, avoid=("",))
                        if job is None:
                            raise Unsupported("regex", f"job=~{v}")
                    else:
                        raise Unsupported("job_negative_matcher", f"{op} {v}")
                    continue
                if lab == "instance":
                    raise Unsupported("instance_matcher", f"{op} {v}")
                cur = labs.get(lab)
                if op == "Equal":
                    if v == "":
                        labs.pop(lab, None)
                    else:
                        labs[lab] = v
                elif op == "NotEqual":
                    if cur is None or cur == v:
                        labs[lab] = "x1" if v != "x1" else "x2"
                elif op == "Re":
                    if cur is None or re.fullmatch(v, cur) is None:
                        s = sample_regex(v, avoid=("",))
                        if s is None:
                            raise Unsupported("regex", f"{lab}=~{v}")
                        labs[lab] = s
                elif op == "NotRe":
                    if cur is not None and re.fullmatch(v, cur) is None:
                        continue
                    s = nonmatching(v)
                    if s is None:
                        raise Unsupported("regex", f"{lab}!~{v}")
                    labs[lab] = s
            key = (name, tuple(sorted(labs.items())))
            if key in seen:
                t = seen[key]
                t["counter"] = t["counter"] or counter
                if job:
                    t["jobs"].add(job)
                continue
            t = {"tid": len(self.templates), "metric": name, "labels": labs,
                 "counter": counter or name.endswith("_total"), "jobs": {job} if job else set()}
            seen[key] = t
            self.templates.append(t)

    def jobs(self):
        js = sorted({j for t in self.templates for j in t["jobs"]})
        for extra in ("a", "b"):
            if len(js) >= 2:
                break
            if extra not in js:
                js.append(extra)
        return js[:3]

    def grid(self):
        g = {0.0, 1.0, 2.0, 5.0, 10.0, 100.0} | set(FRACTIONS)
        for c in self.consts:
            for v in (c - 1, c, c + 1, c / 2, 2 * c, c + 0.5, 1.5 * c, 0.5 * c + 0.25, c / 100, 1 - c / 100,
                      (c + 1) / 100, (c - 1) / 100, c / 60, 60 * c, c / 1000, c / 1024, c / 1024 ** 2, c / 1024 ** 3,
                      1.1 * c / 1024 ** 3, 0.9 * c, 1.1 * c):
                if v >= 0 and math.isfinite(v) and v < 1e13:
                    g.add(round(v, 9))
        for p in self.products:
            for f in (0.3, 0.6, 0.75, 0.9, 1.1, 1.5, 2.0):
                g.add(round(p * f, 9))
        return sorted(g)


def series_values(m, value, counter, deleted):
    n = int(m.t_end * 60 // m.step_s)
    loss_i = int(m.t_loss * 60 // m.step_s)
    out, c = [], 0.0
    for i in range(n + 1):
        if deleted and i == loss_i:
            out.append("stale")
            continue
        if deleted and i > loss_i:
            out.append(None)
            continue
        if counter:
            if i > 0:
                c += value * m.step_s
            out.append(c)
        else:
            out.append(value)
    return out


def world(m, cand, control):
    """cand: {"del": job, "vals": {(tid, job): value or None}}."""
    out = []
    for t in m.templates:
        for j in m.jobs():
            v = cand["vals"].get((t["tid"], j))
            if v is None:
                continue
            labs = dict(t["labels"], job=j, instance=EP)
            body = ",".join(f"{k}={json.dumps(x)}" for k, x in sorted(labs.items()))
            out.append({"series": f"{t['metric']}{{{body}}}",
                        "values": compress(series_values(m, v, t["counter"], (not control) and j == cand["del"]))})
    return out


def candidates(m, phase, rng, n):
    J, G = m.jobs(), m.grid()
    out, keys = [], set()
    for _ in range(n * 5):
        if len(out) >= n:
            break
        vals = {}
        for t in m.templates:
            base = rng.choice(G)
            if phase == "dup":
                for j in J:
                    vals[(t["tid"], j)] = base
            else:
                first = rng.randrange(len(J))
                for i, j in enumerate(J):
                    if i == first:
                        vals[(t["tid"], j)] = base if rng.random() < 0.85 else None
                    else:
                        f = rng.choice(FACTORS)
                        vals[(t["tid"], j)] = None if f is None else round(base * f, 9)
        cand = {"del": rng.choice(J), "vals": vals, "phase": phase}
        key = json.dumps([cand["del"], sorted((str(k), v) for k, v in vals.items())])
        if key not in keys:
            keys.add(key)
            out.append(cand)
    return out


def engine_case(m, c, i):
    series = []
    for t in m.templates:
        for j in m.jobs():
            v = c["vals"].get((t["tid"], j))
            if v is None:
                continue
            series.append({"labels": dict(t["labels"], __name__=t["metric"], job=j, instance=EP), "target": j,
                           "interval_ms": m.step_s * 1000, "v0": 0.0 if t["counter"] else v,
                           "slope": v if t["counter"] else 0.0})
    return {"id": f"c{i}", "scrape_ms": m.step_s * 1000, "eval_ms": 60000, "start_ms": 0,
            "end_ms": m.t_end * 60000, "q_start_ms": m.t_check * 60000, "series": series,
            "rec": [{"record": d.record, "expr": d.expr, **({"labels": {k: str(v) for k, v in d.labels.items()}}
                                                            if d.labels else {})} for d in m.rec_defs],
            "loss": {"targets": [c["del"]], "event": "removal", "at_ms": m.t_loss * 60000},
            "exprs": [m.rule["expr"]], "worlds": ["control", "loss"]}


def engine_filter(m, cands):
    """Engine-positive candidates: a key present at every post-drain step in the control, absent at every step after
    the removal, and not carrying the removed job. None if the engine rejects the rule."""
    lines = "\n".join(json.dumps(engine_case(m, c, i)) for i, c in enumerate(cands)) + "\n"
    p = subprocess.run([ORACLE, "-workers", "4"], input=lines, text=True, capture_output=True, timeout=1800)
    if p.returncode != 0:
        return None
    nq = len(range(m.t_check, m.t_end + 1))
    pos, errs, n = [], 0, 0
    for line in p.stdout.splitlines():
        if not line.strip():
            continue
        o = json.loads(line)
        n += 1
        w = o.get("worlds") or {}
        if o.get("err") or any(x.get("rec_err") or any(e.get("err") for e in x.get("exprs", [])) for x in w.values()):
            errs += 1           # e.g. a join made many-to-many by the duplicated job copies: this world is invalid
            continue
        i = int(o["id"][1:])
        ctl = {json.dumps(r["l"], sort_keys=True): (r["l"], len(r["s"])) for r in w["control"]["exprs"][0]["r"]}
        loss = {json.dumps(r["l"], sort_keys=True) for r in w["loss"]["exprs"][0]["r"]}
        if any(cnt == nq and k not in loss and lab.get("job") != cands[i]["del"] for k, (lab, cnt) in ctl.items()):
            pos.append(cands[i])
    return None if (n and errs == n) else pos


def rules_doc(m):
    rules = []
    for d in m.rec_defs:
        r = {"record": d.record, "expr": d.expr}
        if d.labels:
            r["labels"] = {k: str(v) for k, v in d.labels.items()}
        rules.append(r)
    a = {"alert": m.alert, "expr": m.rule["expr"]}
    for f in ("for", "keep_firing_for"):
        if m.rule.get(f):
            a[f] = str(m.rule[f])
    rules.append(a)
    return {"groups": [{"name": "mjw", "rules": rules}]}


def dump(doc, path):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        yaml.safe_dump(doc, fh, sort_keys=False, default_flow_style=False, width=10 ** 9, allow_unicode=True)


def evaluate(m, cand, st_c, st_h):
    if not all(st_c[t] for t in m.check):
        return None
    pre = st_h.get(m.t_loss - 1) or []
    if not pre or any(st_h[t] for t in m.check if t >= m.t_check):
        return None
    l3 = [labs for labs in pre if labs.get("job") != cand["del"]]
    return l3[0] if l3 else None


def finalize(m, c, st_c, st_h, work, outdir, rid):
    surv = [j for j in m.jobs() if j != c["del"] and any(c["vals"].get((t["tid"], j)) is not None
                                                         for t in m.templates)]
    if not surv:
        return None
    nsurv = sum(1 for t in m.templates for j in surv if c["vals"].get((t["tid"], j)) is not None)
    jre = "|".join(re.escape(j) for j in surv)
    nre = "|".join(sorted({re.escape(t["metric"]) for t in m.templates}))

    def checks(st):
        return [{"eval_time": f"{t}m", "alertname": m.alert,
                 "exp_alerts": [{"exp_labels": {k: v for k, v in sorted(lab.items()) if k != "alertname"}}
                                for lab in st[t]]} for t in m.check]
    haz = {"name": "hazard", "interval": f"{m.step_s}s", "input_series": world(m, c, False),
           "alert_rule_test": checks(st_h),
           "promql_expr_test": [{"expr": f'count({{__name__=~"{nre}", instance="{EP}", job=~"{jre}"}})',
                                 "eval_time": f"{m.t_check}m", "exp_samples": [{"labels": "{}", "value": nsurv}]}]}
    ctl = {"name": "control", "interval": f"{m.step_s}s", "input_series": world(m, c, True),
           "alert_rule_test": checks(st_c)}
    dump({"rule_files": ["rules.yml"], "evaluation_interval": "1m", "tests": [ctl, haz]},
         os.path.join(work, "witness.yml"))
    code, out = run_promtool("witness.yml", work)
    if code != 0 or "SUCCESS" not in out:
        return None
    os.makedirs(outdir, exist_ok=True)
    shutil.copy(os.path.join(work, "rules.yml"), os.path.join(outdir, f"{rid}.rules.yml"))
    txt = open(os.path.join(work, "witness.yml"), encoding="utf-8").read().replace(
        "- rules.yml", f"- {rid}.rules.yml")
    open(os.path.join(outdir, f"{rid}.yml"), "w", encoding="utf-8", newline="\n").write(txt)
    return f"{rid}.yml"


def witness(rule, index, workdir, outdir):
    rid = re.sub(r"\W", "_", str(rule.get("rule_id") or "rule"))
    res = {"confirmed": False, "phase": None, "reason_unconfirmed": None, "detail": None, "file": None}
    try:
        m = Model(rule, index)
    except Unsupported as u:
        res.update(reason_unconfirmed=u.reason, detail=u.detail)
        return res
    except Exception as exc:  # pragma: no cover
        res.update(reason_unconfirmed="parse", detail=f"{type(exc).__name__}: {exc}")
        return res
    res["time_function"] = m.has_time
    work = os.path.join(workdir, rid)
    os.makedirs(work, exist_ok=True)
    dump(rules_doc(m), os.path.join(work, "rules.yml"))
    rng = random.Random(f"mjw:{rid}")
    res["engine_positive"] = {}
    try:
        for phase in ("dup", "diff"):
            pos = engine_filter(m, candidates(m, phase, rng, N_ENGINE[phase]))
            if pos is None:             # every candidate of this phase is an invalid world (engine error)
                res["engine_positive"][phase] = "all candidates: engine error"
                continue
            res["engine_positive"][phase] = len(pos)
            cands = pos[:N_ENGINE_KEEP]
            if not cands:
                continue
            tests = []
            for i, c in enumerate(cands):
                for control in (True, False):
                    tests.append({"name": f"c{i}_{'ctl' if control else 'haz'}", "interval": f"{m.step_s}s",
                                  "input_series": world(m, c, control),
                                  "alert_rule_test": [{"eval_time": f"{t}m", "alertname": m.alert, "exp_alerts": []}
                                                      for t in m.check]})
            dump({"rule_files": ["rules.yml"], "evaluation_interval": "1m", "tests": tests},
                 os.path.join(work, "search.yml"))
            code, out = run_promtool("search.yml", work)
            if code not in (0, 1):
                res.update(reason_unconfirmed="promtool", detail=out[-300:])
                return res
            alerts, _e, other = parse_failures(out)
            if not alerts and code == 1:
                res.update(reason_unconfirmed="promtool_load", detail=" | ".join(other[:2])[:300])
                return res
            for i, c in enumerate(cands):
                st_c = {t: alerts.get((f"c{i}_ctl", m.alert, t), []) for t in m.check}
                st_h = {t: alerts.get((f"c{i}_haz", m.alert, t), []) for t in m.check}
                inst = evaluate(m, c, st_c, st_h)
                if inst is None:
                    continue
                f = finalize(m, c, st_c, st_h, work, outdir, rid)
                if f:
                    res.update(confirmed=True, phase=phase, file=f, l3_instance=inst, deleted_job=c["del"],
                               jobs=m.jobs(), t_loss=m.t_loss, t_check=m.t_check)
                    return res
        ep = list(res["engine_positive"].values())
        res.update(reason_unconfirmed="engine_error" if all(isinstance(v, str) for v in ep)
                   else "search_exhausted" if not any(isinstance(v, int) and v for v in ep)
                   else "promtool_not_confirmed",
                   detail=f"engine candidates {N_ENGINE}")
        return res
    finally:
        shutil.rmtree(work, ignore_errors=True)


def index_for(rule, recs):
    return recording_index(recs, {f: rule.get(f) for f in ("source_key", "source_repo", "file_path")})
