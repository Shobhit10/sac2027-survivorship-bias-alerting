"""Shared pipeline: generate -> data thresholds (oracle pass 1) -> oracle pass 2 -> checker -> property check."""
from __future__ import annotations

import base64
import math
import pickle
import random

import gen
from gen import fill_thresholds, gen_case, placeholders
from oracle_client import by_step, case_json, run_batch
from promql_ast import render, walk
from prop import Plan, check, finalize


def _has_ph(n, recs, seen=None):
    seen = set() if seen is None else seen
    for x in walk(n):
        if x.kind == "num" and math.isnan(x.v):
            return True
        if x.kind == "rec" and x.name in recs and x.name not in seen:
            seen.add(x.name)
            if _has_ph(recs[x.name].expr, recs, seen):
                return True
    return False


def pass1(cases, workers=2, rounds=4):
    """Pick data-driven thresholds: evaluate each placeholder's comparand at t_pre in the control world.
    Placeholders whose comparand still contains a placeholder (nested filters) wait for a later round."""
    for rnd in range(rounds):
        items, owners = [], []
        for c in cases:
            ph = [(comp, op) for comp, op in placeholders(c) if not _has_ph(comp, c.recs)]
            if not ph:
                continue
            exprs = list(dict.fromkeys(render(comp) for comp, op in ph))
            items.append(case_json(c, exprs, (), worlds=["control"], q_range=(c.t_pre_ms, c.t_pre_ms), loss=False))
            owners.append((c, exprs))
        if not items:
            break
        res = run_batch(items, workers=workers)
        for (c, exprs), r in zip(owners, res):
            values = {t: [] for t in exprs}
            if not r.get("err") and "control" in r.get("worlds", {}):
                w = r["worlds"]["control"]
                for t, er in zip(exprs, w.get("exprs") or []):
                    if not er.get("err"):
                        values[t] = [e[2] for e in by_step(er).get(0, ())]
            fill_thresholds(c, values, random.Random(c.seed * 7919 + 17 + rnd), only=set(exprs))
    for c in cases:                     # leftovers (pass 1 failed or too deep): scale-set constants
        if _has_ph(c.expr, c.recs) or any(_has_ph(d.expr, c.recs) for d in c.recs.values()):
            fill_thresholds(c, {}, random.Random(c.seed * 7919 + 17))


def evaluate(cases, checker, workers=2, warn_cache=None):
    """Pass 2 + checker + property check + pass 3 (exact class of every hazard, attrib.py).
    Returns [(verdict, plan, oracle result, warn)]."""
    plans = [Plan(c) for c in cases]
    res = run_batch([case_json(c, p.exprs, p.subs) for c, p in zip(cases, plans)], workers=workers)
    out = []
    for c, p, r in zip(cases, plans, res):
        key = (c.expr_text(), tuple((x["record"], x["expr"], tuple(sorted(x["labels"].items())))
                                     for x in c.rec_list()), tuple(c.identity()["identity"]))
        w = warn_cache.get(key) if warn_cache is not None else None
        if w is None:
            try:
                w = checker.warn(c.expr_text(), c.rec_list(), c.identity())
            except Exception as exc:     # a checker crash is reported, not hidden
                w = {"level": "checker_error", "classes": [], "subtype": None, "manifestations": [],
                     "pairs": set(), "pairs_row": set(), "per_hazard": False, "version": checker.version,
                     "unsupported": [f"{type(exc).__name__}: {exc}"]}
            if warn_cache is not None:
                warn_cache[key] = w
        v = check(c, p, r, w)
        out.append((v, p, r, w))
    import attrib
    attrib.attribute(cases, [o[0] for o in out], workers=workers)
    for v, _p, _r, w in out:
        finalize(v, w)
    return out


def make_cases(seeds, workers=2, core=False, hunt=False):
    cases, errors = [], []
    for s in seeds:
        try:
            cases.append(gen_case(s, core=core, hunt=hunt))
        except Exception as exc:  # generator bug: counted, never silently dropped
            errors.append((s, f"{type(exc).__name__}: {exc}"))
    pass1(cases, workers=workers)
    return cases, errors


def dump_case(c):
    return base64.b64encode(pickle.dumps(c, protocol=4)).decode()


def load_case(s):
    return pickle.loads(base64.b64decode(s))


# ======================================================================================== coverage ===
def core_tags(c):
    """(construct tags of silencecheck/core.py, out-of-core tags) of a case; the vocabulary of F_CORE.md."""
    import fcore
    try:
        return fcore.case_tags(c)
    except Exception:
        return set(), ["fcore_error"]


def constructs(c):
    """Constructs exercised by a case (alert expression and recording rules)."""
    out = set()
    roots = [c.expr] + [d.expr for d in c.recs.values()]
    for root in roots:
        for x in walk(root):
            k = x.kind
            if k == "agg":
                out.add(f"agg:{x.op}")
                if x.grouping:
                    out.add(f"grouping:{x.grouping}")
            elif k == "call":
                out.add(f"fn:{x.fn}")
            elif k == "bin":
                vv = gen.typ(x.lhs) == "vector" and gen.typ(x.rhs) == "vector"
                if x.op in ("and", "or", "unless"):
                    out.add(f"set:{x.op}")
                    if x.op == "or" and gen.is_const(x.rhs):
                        out.add("idiom:or_constant_fallback")
                elif x.op in ("==", "!=", ">", "<", ">=", "<="):
                    out.add(f"cmp:{x.op}" + (" bool" if x.bool_ else ""))
                    if not x.bool_:
                        out.add("cmp:vector_threshold" if vv else "cmp:scalar_threshold")
                else:
                    out.add(f"arith:{x.op}")
                if x.match:
                    out.add(f"match:{x.match[0]}" + ("()" if not x.match[1] else ""))
                if x.group:
                    out.add(f"match:group_{x.group[0]}")
                if vv and x.op not in ("and", "or", "unless") and not x.match:
                    out.add("match:one_to_one_default")
            elif k in ("sel", "rec"):
                if x.offset:
                    out.add("offset")
                if k == "sel" and x.name in ("up", "scrape_samples_scraped"):
                    out.add(f"series:{x.name}")
                if k == "sel" and x.name == "lat_bucket":
                    out.add("series:histogram_bucket")
                if k == "rec":
                    out.add("rec:referenced")
            elif k == "msel" and x.inner.kind == "rec":
                out.add("rec:range_over_recorded")
    if any(d.labels for d in c.recs.values()):
        out.add("rec:static_labels")
    if len(c.recs) >= 2:
        out.add("rec:two_rules")
    if c.rec_mode == "expanded":
        out.add("rec:expanded")
    if any(x.kind == "call" and x.fn == "scalar" for r in roots for x in walk(r)) and \
            any(x.kind == "bin" and gen.typ(x) == "scalar" and x.op not in ("==", "!=", ">", "<", ">=", "<=")
                for r in roots for x in walk(r)):
        out.add("idiom:scalar_arithmetic")
    out.add(f"event:{c.loss['event']}")
    out.add("loss:all_targets" if len(c.loss["targets"]) == len(c.targets) else "loss:partial")
    if c.schema_b:
        out.add("schema:nonpinning_container")
    out.add(f"template:{c.template}")
    return out
