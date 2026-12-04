"""Delta-debugging shrinker for counterexamples, distinctness, and promtool confirmation.

    python shrink.py --checker v1.3 --campaign main_v13 [--per-group 3] [--max 80] [--tier A|B]

Reads results/<campaign>/ces.jsonl (tier A) or ces_tierB.jsonl, shrinks each selected counterexample (expression
and data) while it stays a counterexample with the same observed manifestation and the same tier, groups the
minimised cases by an expression skeleton, and writes one promtool scenario per distinct counterexample under
counterexamples/<campaign>/ (control + hazard alert sets from the oracle, probes of the pre-threshold
expression), runs promtool on it, and writes counterexamples/<campaign>/index.json.
"""
from __future__ import annotations

import argparse
import collections
import copy
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import gen  # noqa: E402
import pipeline  # noqa: E402
import promtool_export as pe  # noqa: E402
from promql_ast import (Agg, Bin, Call, MSel, Num, Paren, Rec, Sel, children, render, replace_children, selectors,  # noqa: E402
                        size, strip, typ, walk)


# ======================================================================================== candidates ===
def positions(n, path=()):
    yield path, n
    for i, c in enumerate(children(n)):
        yield from positions(c, path + (i,))


def replace_at(n, path, new):
    if not path:
        return new
    cs = list(children(n))
    cs[path[0]] = replace_at(cs[path[0]], path[1:], new)
    return replace_children(n, cs)


def node_variants(n):
    """Smaller or simpler replacements of one node (type errors are rejected later by the oracle)."""
    out = []
    k = n.kind
    if k == "paren":
        out.append(n.expr)
    if k in ("agg", "call", "bin"):
        for c in children(n):
            if c.kind != "msel" and typ(c) == typ(n):
                out.append(c)
    if k == "agg":
        if n.grouping:
            out.append(n._replace(grouping=None, labels=()))
            for l in n.labels:
                out.append(n._replace(labels=tuple(x for x in n.labels if x != l)))
        if n.op != "sum":
            out.append(n._replace(op="sum"))
    if k == "bin":
        if n.match and (n.match[1] or n.match[0] == "ignoring") and not n.group:
            out.append(n._replace(match=None))
        if n.match:
            for l in n.match[1]:
                out.append(n._replace(match=(n.match[0], tuple(x for x in n.match[1] if x != l))))
        if n.group and n.group[1]:
            out.append(n._replace(group=(n.group[0], ())))
        if n.bool_:
            out.append(n._replace(bool_=False))
    if k in ("sel", "rec"):
        if n.matchers:
            out.append(n._replace(matchers=()))
            for m in n.matchers:
                out.append(n._replace(matchers=tuple(x for x in n.matchers if x != m)))
        if n.offset:
            out.append(n._replace(offset=0))
    if k == "msel" and n.rng != 300:
        out.append(n._replace(rng=300))
    if k == "msel" and n.inner.offset:
        out.append(n._replace(inner=n.inner._replace(offset=0)))
    if k == "num" and n.v != round(n.v) and abs(n.v) > 1:
        out.append(Num(float(round(n.v))))
    return out


def retime(c):
    ws = gen.wstar(c.expr, c.recs, c.eval_ms // 1000) * 1000
    c.wstar_ms = ws
    end = c.tau_ms + ws + 6 * c.eval_ms
    c.end_ms = ((end + c.eval_ms - 1) // c.eval_ms) * c.eval_ms


def cleanup(c):
    """Drop unused recording rules and series of unreferenced families; renumber series ids."""
    used = set()
    stack = [c.expr]
    while stack:
        e = stack.pop()
        for x in walk(e):
            if x.kind == "rec" and x.name in c.recs and x.name not in used:
                used.add(x.name)
                stack.append(c.recs[x.name].expr)
    c.recs = {k: v for k, v in c.recs.items() if k in used}
    fams = {s.name for s in selectors(c.expr, c.recs)}
    keep = []
    for s in c.series:
        nm = s["labels"]["__name__"]
        if nm in fams:
            keep.append(s)
    c.series = keep
    for i, s in enumerate(c.series):
        s["sid"] = i
    tids = {s["target"] for s in c.series}
    c.targets = [t for t in c.targets if t.id in tids]
    c.loss = dict(c.loss, targets=[t for t in c.loss["targets"] if t in tids])
    retime(c)
    return c


def candidates(c):
    out = []
    # expression
    for path, n in positions(c.expr):
        for v in node_variants(n):
            e2 = replace_at(c.expr, path, v)
            if typ(e2) != "vector":
                continue
            d = copy.deepcopy(c)
            d.expr = e2
            out.append(("expr", d))
    # recording rules: inline a reference (no static labels, not under a range selector) or simplify its body
    for name, r in c.recs.items():
        if not r.labels and not any(x.kind == "msel" and x.inner.kind == "rec" and x.inner.name == name
                                    for x in walk(c.expr)):
            d = copy.deepcopy(c)

            def inl(x, name=name, r=r):
                if x.kind == "rec" and x.name == name:
                    return Paren(r.expr)
                cs = children(x)
                return replace_children(x, [inl(y) for y in cs]) if cs and x.kind != "msel" else x
            d.expr = inl(d.expr)
            out.append(("inline_rec", d))
        for path, n in positions(r.expr):
            for v in node_variants(n):
                e2 = replace_at(r.expr, path, v)
                if typ(e2) != "vector":
                    continue
                d = copy.deepcopy(c)
                d.recs[name] = r._replace(expr=e2)
                out.append(("rec_expr", d))
        if r.labels:
            d = copy.deepcopy(c)
            d.recs[name] = r._replace(labels=())
            out.append(("rec_labels", d))
    # data: whole targets, then single series, then values
    for t in c.targets:
        d = copy.deepcopy(c)
        d.series = [s for s in d.series if s["target"] != t.id]
        d.loss = dict(d.loss, targets=[x for x in d.loss["targets"] if x != t.id])
        if d.loss["targets"]:
            out.append(("target", d))
    for i, s in enumerate(c.series):
        d = copy.deepcopy(c)
        del d.series[i]
        out.append(("series", d))
    for i, s in enumerate(c.series):
        if s.get("pieces"):
            d = copy.deepcopy(c)
            d.series[i].pop("pieces")
            out.append(("value", d))
        if s["kind"] == "counter" and s["v0"] != 0:
            d = copy.deepcopy(c)
            d.series[i]["v0"] = 0.0
            out.append(("value", d))
    if len(c.loss["targets"]) > 1:
        for t in c.loss["targets"]:
            d = copy.deepcopy(c)
            d.loss = dict(d.loss, targets=[x for x in d.loss["targets"] if x != t])
            out.append(("loss", d))
    res = []
    for kind, d in out:
        try:
            res.append((kind, cleanup(d)))
        except Exception:
            continue
    return res


def weight(c):
    return (size(c.expr) + sum(size(r.expr) + 2 for r in c.recs.values()), len(c.series),
            sum(1 for s in c.series if s.get("pieces") or (s["kind"] == "counter" and s["v0"])))


def still_ce(v, m, tier):
    return any(h.get("ce") and h["tier"] == tier and h["m"] == m for h in v["hazards"])


def shrink(c, ck, m, tier, max_rounds=80, log=None):
    cur = cleanup(copy.deepcopy(c))
    v0 = pipeline.evaluate([cur], ck)[0][0]
    if not still_ce(v0, m, tier):
        return None, "not reproducible after cleanup"
    for rnd in range(max_rounds):
        cands = [(k, d) for k, d in candidates(cur) if weight(d) < weight(cur)]
        if not cands:
            break
        cands.sort(key=lambda kd: weight(kd[1]))
        accepted = None
        for i in range(0, len(cands), 60):
            chunk = cands[i:i + 60]
            for d in [d for k, d in chunk]:
                d.id = cur.id
            try:
                res = pipeline.evaluate([d for k, d in chunk], ck)
            except Exception:
                continue
            for (k, d), (v, *_rest) in zip(chunk, res):
                if still_ce(v, m, tier):
                    accepted = d
                    break
            if accepted:
                break
        if not accepted:
            break
        cur = accepted
    return cur, None


# ====================================================================================== distinctness ===
FAMCLASS = {"x_total": "C", "y_total": "C", "err_total": "C", "req_total": "C", "lat_count": "C", "lat_sum": "C",
            "lat_bucket": "B", "g": "G", "q": "G", "info": "I", "up": "UP", "scrape_samples_scraped": "SS"}


def skeleton(c):
    def sk(n):
        k = n.kind
        if k == "num":
            return "c"
        if k == "sel":
            return FAMCLASS.get(n.name, n.name) + ("{m}" if n.matchers else "")
        if k == "rec":
            r = c.recs.get(n.name)
            return "rec[" + (sk(r.expr) if r else "?") + (",static" if r and r.labels else "") + "]"
        if k == "msel":
            return sk(n.inner) + "[w]"
        if k == "paren":
            return sk(n.expr)
        if k == "call":
            return n.fn + "(" + ",".join(sk(a) for a in n.args) + ")"
        if k == "agg":
            g = f" {n.grouping}({','.join(n.labels)})" if n.grouping else ""
            return f"{n.op}{g}(" + sk(n.expr) + ")"
        if k == "bin":
            mod = (" bool" if n.bool_ else "") + (f" {n.match[0]}({','.join(n.match[1])})" if n.match else "") + \
                  (f" group_{n.group[0]}" if n.group else "")
            return f"({sk(n.lhs)} {n.op}{mod} {sk(n.rhs)})"
        return k
    return sk(c.expr)


# =========================================================================================== main ===
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--checker", required=True)
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--tier", default="A")
    ap.add_argument("--per-group", type=int, default=3)
    ap.add_argument("--max", type=int, default=80)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    from adapter import Checker
    ck = Checker(args.checker)
    src = HERE / "results" / args.campaign / ("ces.jsonl" if args.tier == "A" else "ces_tierB.jsonl")
    recs = [json.loads(l) for l in open(src, encoding="utf-8")]
    groups = collections.defaultdict(list)
    for r in recs:
        h = next(h for h in r["hazards"] if h["ce"] and h["tier"] == args.tier)
        coarse = (r["template"], h["m"], r["warn"]["level"], tuple(map(tuple, r["warn"]["pairs"])))
        groups[coarse].append((r, h))
    picked = []
    for g, items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        picked += items[:args.per_group]
    picked = picked[:args.max]
    print(f"{len(recs)} counterexamples, {len(groups)} coarse groups, shrinking {len(picked)}", flush=True)
    outdir = Path(args.out) if args.out else HERE / "counterexamples" / (args.campaign + ("" if args.tier == "A" else "_tierB"))
    outdir.mkdir(parents=True, exist_ok=True)
    minimised = []
    for r, h in picked:
        c = pipeline.load_case(r["case"])
        before = (render(c.expr), len(c.series))
        mc, err = shrink(c, ck, h["m"], args.tier)
        if mc is None:
            print("  skip", r["id"], err, flush=True)
            continue
        v, plan, res, w = pipeline.evaluate([mc], ck)[0]
        hz = next(x for x in v["hazards"] if x["ce"] and x["tier"] == args.tier and x["m"] == h["m"])
        minimised.append({"src": r, "case": mc, "hz": hz, "warn": w, "plan": plan, "res": res,
                          "skeleton": skeleton(mc), "before": before})
        print(f"  {r['id']}: {before[0][:70]} -> {render(mc.expr)} | series {before[1]}->{len(mc.series)}", flush=True)
    # distinct: skeleton + observed manifestation + checker verdict
    distinct = collections.OrderedDict()
    for m_ in minimised:
        key = (m_["skeleton"], m_["hz"]["m"], m_["warn"]["level"], tuple(sorted(m_["warn"]["pairs"])),
               tuple(sorted(m_["case"].recs[k].labels for k in m_["case"].recs)))
        distinct.setdefault(key, []).append(m_)
    index = []
    for i, (key, items) in enumerate(distinct.items()):
        m_ = min(items, key=lambda x: weight(x["case"]))
        c, hz, w, plan = m_["case"], m_["hz"], m_["warn"], m_["plan"]
        name = f"ce{args.tier}{i + 1:02d}"
        sp = c.t_pre_ms // c.eval_ms
        tr = hz["t_r_ms"] // c.eval_ms
        last = c.end_ms // c.eval_ms
        leaf = next((d for d in plan.leaves if d["pre_text"] == hz["pre"]), plan.leaves[0])
        probes = [(leaf["pre_text"], tr)]
        if leaf["leaf_text"] != render(c.expr):
            probes.append((leaf["leaf_text"], tr))
        header = [f"{name}: fuzz counterexample to T2 against checker {w['version']} ({args.checker})",
                  f"source case {m_['src']['id']} (generator seed {m_['src']['seed']}, template {m_['src']['template']})",
                  f"loss: {c.loss['event']} of {c.loss['targets']} at {c.loss['at_ms'] // 1000}s; "
                  f"post-drain after {(c.tau_ms + c.wstar_ms) // 1000}s (W* = {c.wstar_ms // 1000}s)",
                  f"resolved key {hz['key']} at {hz['t_r_ms'] // 1000}s: level {hz['level']}, class {hz['c']}, "
                  f"manifestation {hz['m']} (tier {args.tier})",
                  f"checker: level {w['level']}, Warn(r) = {sorted(w['pairs'])}",
                  f"skeleton: {m_['skeleton']}"]
        path = pe.write_scenario(c, outdir, name, sorted({sp, tr, last}), probes, header=header)
        code, out = pe.run_promtool(path)
        index.append({"name": name, "expr": render(c.expr),
                      "recs": [{"record": r_.name, "expr": render(r_.expr), "labels": dict(r_.labels)}
                               for r_ in c.recs.values()],
                      "loss": c.loss, "key": hz["key"], "level": hz["level"], "class": hz["c"], "m": hz["m"],
                      "warn_level": w["level"], "warn_pairs": sorted(w["pairs"]), "checker_version": w["version"],
                      "skeleton": m_["skeleton"], "n_merged": len(items),
                      "sources": [x["src"]["id"] for x in items], "promtool_pass": code == 0,
                      "promtool_output": out.strip()[-800:], "series": len(c.series), "targets": len(c.targets),
                      "file": path.name})
        print(f"{name}: promtool {'PASS' if code == 0 else 'FAIL'} | {render(c.expr)} | {w['level']} "
              f"{sorted(w['pairs'])} | {hz['c']} {hz['m']}", flush=True)
    (outdir / "index.json").write_text(json.dumps(
        {"campaign": args.campaign, "checker": ck.describe(), "tier": args.tier, "input_ces": len(recs),
         "coarse_groups": len(groups), "shrunk": len(minimised), "distinct": len(index), "items": index},
        indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
