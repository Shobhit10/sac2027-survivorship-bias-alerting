"""Contract-aligned mechanical hazard search (Task C1, Paper S; folder corpus/evalset/mechanical_v2).

Two reference contracts, one hazard property:
- "original": the frozen G-mech harness (`../mechanical/mechsearch.py`, schema "default" = the v1.0-v1.5 / "def"
  identity schema: instance, pod, node, kubernetes_node, nodename, host, hostname, target, job_instance, pod_name pin a
  target; `job` and every other label are data labels). Called verbatim (`M.build_world`, `M.search`), same seeds.
- "declared": a new world generator that respects the DECLARED identity contract of silencecheck v1.6.1
  (`SILENCECHECK_CONTRACT=exp`; checker/v161/silencecheck/contracts_exp.json + contract.py docstring): the target
  key is (job, instance). Prometheus attaches `job` and `instance` to every scraped series, so both are target
  labels: every series of a target carries its target's job and instance values; two targets never share both;
  targets of different jobs may share an `instance` value (one endpoint scraped by several jobs, or a relabelled
  instance). Every other label (pod, node, host, container, namespace, ...) is a data label: shared by targets,
  split in two values, or per target. This is the only element shared with the checker: no checker module is
  imported or called here, and the per-rule ownership inference of the checker (F1) is NOT used; it falls out of
  the worlds (if every selector constrains job="x", all relevant targets are in job x and their instances differ).

The hazard property is the fuzz harness's (`checker/fuzz/prop.py` + `support.py`, FORMAL_MODEL §2), read-only, with
one contract-dependent hook: prop.own_lost (D37's operational tier-B test "the key carries a pinning identity value
of a lost target"). For declared worlds it is replaced by its declared-contract reading: the key carries
`instance` (and `job` if present) and every relevant target with those identity values is lost. Original worlds keep
the frozen function. Nothing else of the property changes.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "mechanical"
sys.path.insert(0, str(OLD))

import mechsearch as M  # noqa: E402  (inserts checker/fuzz into sys.path; read-only)
import prop as P  # noqa: E402
import promtool_export as PE  # noqa: E402
from gen import Case, Target, wstar  # noqa: E402
from oracle_client import case_json, run_batch  # noqa: E402
from support import Support  # noqa: E402

SEED_DECLARED = "gmech2-20261014"
DECLARED_ID = ("job", "instance")
JOB_MODES = (("one", 0.3), ("two", 0.35), ("each", 0.35))
P_COLLIDE_WORLD = 0.6          # world allows targets of different jobs to share an instance value
P_COLLIDE_TARGET = 0.8         # ... and then a target reuses an admissible earlier instance with this probability
DATA_PATTERNS = (("shared", 0.6), ("split", 0.2), ("per_target", 0.2))
OutOfModel = M.OutOfModel


# ------------------------------------------------------------------------------ tier-B hook (own_lost) ---
_own_lost_frozen = P.own_lost


def own_lost_declared(case, key):
    """Declared contract: the key names lost targets only through (job, instance). True iff the key carries
    `instance`, and every relevant target (one that owns a series some raw selector of the rule selects) whose
    instance equals the key's (and whose job equals the key's, if the key carries `job`) is lost."""
    kd = dict(key)
    inst = kd.get("instance")
    if inst is None:
        return False
    cands = [t for t in case.relevant if case.idents[t][1] == inst and ("job" not in kd or case.idents[t][0] == kd["job"])]
    lost = set(case.loss["targets"])
    return bool(cands) and all(t in lost for t in cands)


def _own_lost_dispatch(case, key):
    if getattr(case, "contract", None) == "declared":
        return own_lost_declared(case, key)
    return _own_lost_frozen(case, key)


P.own_lost = _own_lost_dispatch


# ------------------------------------------------------------------------------- declared world build ---
def _cons(tmpl):
    out = {}
    for l, op, v in tmpl:
        out.setdefault(l, []).append((op, v))
    return out


def _sat(val, cs):
    pos = [(op, v) for op, v in cs if op in ("=", "=~")]
    neg = [(op, v) for op, v in cs if op in ("!=", "!~")]
    return M._ok(val, pos, neg)


def _alts(rx):
    depth, cur, out = 0, "", []
    for ch in rx:
        depth += (ch == "(") - (ch == ")")
        if ch == "|" and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _indexed(rx, k):
    """Values distinct per index k that fully match the regex rx (sampled stem + index, or the index substituted
    for the first `.*`/`.+` of an alternative)."""
    samples = [s for s in M.regex_samples(rx, 4) if s]
    cands = [f"{s}{k}" for s in samples] + [f"{k}{s}" for s in samples] + [f"e{k}{s}" for s in samples]
    for alt in _alts(rx):
        for wild in (".*", ".+"):
            if wild in alt:
                cands.append(M._clean(alt.replace(wild, f"e{k}", 1)))
    return [c for c in cands if c and M._re_full(rx, c)]


def _job_candidates(cs, i, mode):
    """Job values for target i under constraints cs. Mode one: one shared value; two: two values alternating by
    target; each: a value per target."""
    pos = [(op, v) for op, v in cs if op in ("=", "=~")]
    eqs = [v for op, v in pos if op == "="]
    if eqs:
        return [eqs[0]] if (eqs[0] != "" and _sat(eqs[0], cs)) else []
    if pos:
        rx = pos[0][1]
        samples = [s for s in M.regex_samples(rx, 4) if s]
        if mode == "one":
            cands = samples + _indexed(rx, 1)
        elif mode == "two":
            k = 1 if i % 2 else 2
            cands = ([samples[k - 1]] if len(samples) > 1 else []) + _indexed(rx, k) + samples
        else:
            cands = _indexed(rx, i) + samples
    else:
        cands = [{"one": "j", "two": ("j" if i % 2 else "k"), "each": f"j{i}"}[mode], "j", "k", f"j{i}", "zz", "other"]
    out = []
    for c in cands + ["zz", "other", "x9"]:
        if c != "" and c not in out and _sat(c, cs):
            out.append(c)
    return out


def _instance_candidates(cs, i):
    """Instance values for target i under constraints cs (fresh values are distinct per target)."""
    pos = [(op, v) for op, v in cs if op in ("=", "=~")]
    eqs = [v for op, v in pos if op == "="]
    if eqs:
        return [eqs[0]] if (eqs[0] != "" and _sat(eqs[0], cs)) else []
    cands = [f"e{i}"]
    if pos:
        cands = _indexed(pos[0][1], i) + [s for s in M.regex_samples(pos[0][1], 4) if s]
    out = []
    for c in cands + [f"x{i}", "zz", "other"]:
        if c != "" and c not in out and _sat(c, cs):
            out.append(c)
    return out


def check_selectors_satisfiable(spec):
    """As the old generator: every raw selector's own matcher set must be satisfiable (identity labels by the
    candidate functions, data labels by M.label_value); else OUT-OF-MODEL (unsatisfiable_matchers)."""
    for s in spec.sels:
        cons = _cons(tuple(sorted(s.matchers)))
        if "job" in cons and not any(_job_candidates(cons["job"], 1, m) for m in ("one", "two", "each")):
            raise OutOfModel("unsatisfiable_matchers", f"job {cons['job']}")
        if "instance" in cons and not _instance_candidates(cons["instance"], 1):
            raise OutOfModel("unsatisfiable_matchers", f"instance {cons['instance']}")
        for lab, c in cons.items():
            if lab in DECLARED_ID or lab == "le":
                continue
            M.label_value(lab, c, 1, "shared", False, lab in spec.fam_struct.get(s.name, set()))


def _pick(rng, table):
    r, acc = rng.random(), 0.0
    for name, p in table:
        acc += p
        if r < acc:
            return name
    return table[-1][0]


def build_world_declared(spec, rng, widx=0):
    if not getattr(spec, "_decl_checked", False):
        check_selectors_satisfiable(spec)
        spec._decl_checked = True
    K = rng.choice(M.K_CHOICES)
    nbad = rng.randint(1, K - 1)
    bad = {f"e{i}" for i in range(1, nbad + 1)}
    all_struct = set().union(*spec.fam_struct.values()) - set(DECLARED_ID)
    patterns = {lab: _pick(rng, DATA_PATTERNS) for lab in sorted(all_struct)}
    job_mode = _pick(rng, JOB_MODES)
    collide = rng.random() < P_COLLIDE_WORLD
    # identity anchors: the (job, instance) constraints of every series template (+ unconstrained)
    anchors = []
    for fam in spec.families:
        for tmpl in spec.templates[fam]:
            c = _cons(tmpl)
            a = (tuple(sorted(c.get("job", []))), tuple(sorted(c.get("instance", []))))
            if a not in anchors:
                anchors.append(a)
    if ((), ()) not in anchors:
        anchors.append(((), ()))
    idents = []
    for i in range(1, K + 1):
        gen_job = {"one": "j", "two": ("j" if i % 2 else "k"), "each": f"j{i}"}[job_mode]
        used = set(idents)
        chosen = None
        for _attempt in range(6):
            ja, ia = rng.choice(anchors)
            jc = _job_candidates(list(ja), i, job_mode)
            if not jc:
                continue
            job = jc[0]
            reuse = sorted({inst for (jb, inst) in idents if jb != job and (job, inst) not in used
                            and _sat(inst, list(ia))})
            if collide and reuse and rng.random() < P_COLLIDE_TARGET:
                chosen = (job, rng.choice(reuse))
                break
            ic = [c for c in _instance_candidates(list(ia), i) if (job, c) not in used]
            if ic:
                chosen = (job, ic[0])
                break
        if chosen is None:          # fall back to a fresh, unconstrained identity (always unique)
            chosen = (gen_job, f"e{i}") if (gen_job, f"e{i}") not in used else (f"j{i}", f"e{i}")
        idents.append(chosen)
    ids = [f"e{i}" for i in range(1, K + 1)]
    ident = dict(zip(ids, idents))
    targets = [Target(id=t, job=ident[t][0], pod="\x00no-pod") for t in ids]
    ws0 = wstar(spec.expr, spec.recs, 30)
    total = 2 * ws0 + 1800
    eval_s = max(30, int(math.ceil(total / 1000 / 30.0)) * 30)
    scrape_s = min(eval_s // 2, (spec.min_range // 4) if spec.min_range else eval_s // 2)
    scrape_s = max(15, (scrape_s // 15) * 15)
    ws = wstar(spec.expr, spec.recs, eval_s)
    tau_s = int(math.ceil(max(1800, ws + 600) / scrape_s)) * scrape_s
    end_s = int(math.ceil((tau_s + ws + 6 * eval_s) / eval_s)) * eval_s
    series = []

    def add(labels, tg, kind, v0, slope, synthetic=""):
        series.append({"labels": labels, "target": tg, "synthetic": synthetic, "start_ms": 0, "v0": float(v0),
                       "slope": float(slope), "family": labels["__name__"], "kind": kind})

    grids = {k: M._grid(spec, k) for k in ("gauge", "counter", "ramp")}
    for fam in spec.families:
        kind = spec.kind[fam]
        syn = M.SYNTH.get(fam, "")
        struct = spec.fam_struct.get(fam, set())
        for tmpl in spec.templates[fam]:
            cons = _cons(tmpl)
            elig = [t for t in ids if _sat(ident[t][0], cons.get("job", [])) and _sat(ident[t][1], cons.get("instance", []))]
            r = rng.random()
            if syn or r < 0.6:
                present = list(elig)
            elif r < 0.7:
                present = [x for x in elig if x in bad]
            elif r < 0.8:
                present = [x for x in elig if x not in bad]
            else:
                present = [x for x in elig if rng.random() < 0.6] or ([rng.choice(elig)] if elig else [])
            labsets = {}
            for tid in present:
                i = int(tid[1:])
                labs = {"__name__": fam, "job": ident[tid][0], "instance": ident[tid][1]}
                for lab in sorted((set(cons) | struct) - set(DECLARED_ID)):
                    if lab == "le" and kind == "bucket":
                        continue
                    pat = patterns.get(lab, "shared")
                    v = M.label_value(lab, cons.get(lab, []), i, "shared" if pat == "per_target" else pat,
                                      pat == "per_target", lab in struct)
                    if v is not None:
                        labs[lab] = v
                labsets[tid] = labs
            if kind == "bucket":
                lec = cons.get("le", [])
                les = [x for x in M.LE if M._ok(x, [c for c in lec if c[0] in ("=", "=~")],
                                              [c for c in lec if c[0] in ("!=", "!~")])]
                les += [v for op, v in lec if op == "=" and v not in les]
                if not les:
                    raise OutOfModel("bucket_le_unsatisfiable")
                prof = {b: rng.randrange(len(M.LE)) for b in (True, False)}
                rate = {b: rng.choice([x for x in grids["counter"] if x > 0] or [1.0]) for b in (True, False)}
                for tid, labs in labsets.items():
                    isbad = tid in bad
                    for le in les:
                        idx = M.LE.index(le) if le in M.LE else len(M.LE) - 1
                        add({**labs, "le": le}, tid, "counter", 0, rate[isbad] if idx >= prof[isbad] else 0.0)
                continue
            vals = {}
            for b in (True, False):
                if syn == "up":
                    vals[b] = (rng.choice((0, 1)), 0.0)
                elif syn:
                    vals[b] = (rng.choice(grids["gauge"]), 0.0)
                elif kind == "counter":
                    vals[b] = (rng.choice((0, 1000)), rng.choice(grids["counter"]))
                elif kind == "ramp":
                    sl = rng.choice(grids["counter"]) * rng.choice((1, -1))
                    v0 = rng.choice(grids["ramp"])
                    if sl < 0:
                        v0 = max(v0, -sl * end_s)
                    vals[b] = (v0, sl)
                elif rng.random() < 0.08:
                    vals[b] = (0.0, 1.0)
                else:
                    vals[b] = (rng.choice(grids["gauge"]), 0.0)
            for tid, labs in labsets.items():
                v0, sl = vals[tid in bad]
                add(labs, tid, "counter" if kind == "counter" else "gauge", v0, sl, syn)
    seen, uniq = set(), []
    for s in series:
        k = tuple(sorted(s["labels"].items()))
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    series = uniq
    if not series:
        raise OutOfModel("no_series")
    for i, s in enumerate(series):
        s["sid"] = i
    ev_targets = sorted({s["target"] for s in series if not s["synthetic"]}, key=lambda x: int(x[1:]))
    if len(ev_targets) < 2:
        ev_targets = sorted({s["target"] for s in series}, key=lambda x: int(x[1:]))
    if len(ev_targets) < 2:
        raise OutOfModel("single_target_world")
    lost = sorted(x for x in bad if x in ev_targets) if rng.random() < 0.6 else []
    if not lost or len(lost) >= len(ev_targets):
        lost = sorted(rng.sample(ev_targets, rng.randint(1, len(ev_targets) - 1)))
    event = rng.choice(("removal", "scrape_failure"))
    c = Case(id=f"{spec.rid}:declared:{widx}", seed=widx, expr=spec.expr, recs=dict(spec.recs),
             rec_mode="referenced" if spec.recs else "none", targets=targets, series=series,
             scrape_ms=scrape_s * 1000, eval_ms=eval_s * 1000, tau_ms=tau_s * 1000, end_ms=end_s * 1000,
             wstar_ms=ws * 1000, loss={"targets": lost, "event": event, "at_ms": tau_s * 1000},
             schema_b=False, template="real-declared")
    c.contract = "declared"
    c.idents = ident
    sp = Support(series, c.recs, c.scrape_ms)
    c.relevant = sorted({x["target"] for s in spec.sels for x in sp.sel_series(s)}, key=lambda x: int(x[1:]))
    insts = {}
    for t in ids:
        insts.setdefault(ident[t][1], []).append(t)
    c.collisions = {v: ts for v, ts in insts.items() if len(ts) > 1}
    c.notes = [f"K={K}", f"bad={sorted(bad)}", f"job_mode={job_mode}", f"collide={collide}",
               "ident=" + ",".join(f"{t}:{ident[t][0]}/{ident[t][1]}" for t in ids),
               f"data_patterns={ {k: v for k, v in patterns.items() if v != 'shared'} }"]
    return c


# ----------------------------------------------------------------------------------------- search ---
def search_declared(spec, n_worlds, batch=100, workers=2, budget_s=3600):
    """M.search with the declared world builder (same stopping rule: first selector-hidden, C3-admissible tier-A
    witness that stays resolved; same exclusions and statistics)."""
    t0 = time.time()
    st = {"worlds": 0, "excluded": {}, "fired": 0, "tierA": 0, "tierA_hidden": 0, "tierA_hidden_c3": 0,
          "tierB": 0, "L1_fallback": 0, "nonhazard": {}, "build_errors": {}, "c3_violations": 0,
          "collision_worlds": 0, "tierA_in_collision_worlds": 0}
    best = None
    i = 0
    while i < n_worlds:
        cases = []
        for j in range(i, min(i + batch, n_worlds)):
            rng = random.Random(f"{SEED_DECLARED}:declared:{spec.rid}:{j}")
            try:
                cases.append(build_world_declared(spec, rng, j))
            except OutOfModel as oom:
                st["build_errors"][oom.reason] = st["build_errors"].get(oom.reason, 0) + 1
        i += batch
        if not cases:
            continue
        plans = [P.Plan(c) for c in cases]
        res = run_batch([case_json(c, p.exprs, p.subs) for c, p in zip(cases, plans)], workers=workers)
        for c, p, r in zip(cases, plans, res):
            st["worlds"] += 1
            st["collision_worlds"] += int(bool(c.collisions))
            c3 = (not r.get("err")) and M.c3_admissible(p, r)
            if not r.get("err"):
                st["c3_violations"] += int(not c3)
                for w in ("control", "loss"):
                    r["worlds"][w]["sub"] = []
            v = P.check(c, p, r, None)
            if v["status"] == "excluded":
                st["excluded"][v["excl"]] = st["excluded"].get(v["excl"], 0) + 1
                continue
            st["fired"] += int(bool(v["firing"]))
            for k2, n2 in v["nonhazard"].items():
                st["nonhazard"][k2] = st["nonhazard"].get(k2, 0) + n2
            for h in v["hazards"]:
                if h["level"] == "L1":
                    st["L1_fallback"] += 1
                    continue
                if h["tier"] != "A":
                    st["tierB"] += 1
                    continue
                key = frozenset(h["key"].items())
                tr = M.stays_resolved(c, r, key)
                if tr is None:
                    continue
                st["tierA"] += 1
                st["tierA_in_collision_worlds"] += int(bool(c.collisions))
                if "first_tierA_world" not in st:
                    st["first_tierA_world"] = c.seed
                hid = M.selector_hidden(c, spec)
                st["tierA_hidden"] += int(hid)
                st["tierA_hidden_c3"] += int(hid and c3)
                rank = (hid, c3)
                if best is None or rank > best[0]:
                    best = (rank, c, r, h, tr)
                    st["best_world"] = c.seed
        if best is not None and best[0] == (True, True):
            break
        if time.time() - t0 > budget_s:
            st["budget_exhausted_at"] = st["worlds"]
            break
    st["seconds"] = round(time.time() - t0, 1)
    return best, st


def search(spec, n_worlds, contract, workers=2, budget_s=3600):
    if contract == "declared":
        return search_declared(spec, n_worlds, workers=workers, budget_s=budget_s)
    if contract == "original":
        return M.search(spec, n_worlds, "default", batch=100, workers=workers, budget_s=budget_s)
    raise ValueError(contract)


# ----------------------------------------------------------------------------------- export / replay ---
def world_facts(c, h):
    """Contract facts of a witness world (declared: identities, instance collisions, W-dup/W-diff)."""
    if getattr(c, "contract", None) != "declared":
        return {"contract": "original"}
    key = h["key"]
    by_t = {}
    for s in c.series:
        lab = {k: v for k, v in s["labels"].items() if k != "job"}
        by_t.setdefault(s["target"], set()).add((tuple(sorted(lab.items())), s["v0"], s["slope"]))
    col = {v: ts for v, ts in c.collisions.items()}
    key_col = key.get("instance") in col if "instance" in key else None
    lost = set(c.loss["targets"])
    lost_col = [v for v, ts in col.items() if any(t in lost for t in ts) and any(t not in lost for t in ts)]
    dup = all(len({frozenset(by_t.get(t, ())) for t in ts}) == 1 for ts in col.values()) if col else None
    return {"contract": "declared", "idents": {t: list(v) for t, v in c.idents.items()},
            "relevant_targets": c.relevant, "instance_collisions": col, "key_instance_collides": key_col,
            "loss_splits_a_collision": bool(lost_col), "collisions_identical_copies(W-dup)": dup}


def export_witness(spec, best, outdir, name, contract):
    """promtool rule-unit test with the ORIGINAL rule text (alert renamed A, for = 0), control + hazard (as
    M.export_and_confirm, without running promtool; `replay()` does that)."""
    import yaml
    (hid, c3), c, r, h, tr = best
    em = c.eval_ms
    sp = c.t_pre_ms // em
    last = c.end_ms // em
    steps = sorted({sp, tr, last, (sp + tr) // 2})
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    rules = [{"record": nm, "expr": ex, **({"labels": lb} if lb else {})} for nm, ex, lb in spec.recs_text]
    rules.append({"alert": "A", "expr": spec.text})
    (outdir / f"{name}.rules.yml").write_text(
        yaml.safe_dump({"groups": [{"name": "gmech2", "interval": PE._dur(em), "rules": rules}]}, sort_keys=False,
                       width=200), encoding="utf-8")
    tests = PE.build_test(c, steps, oracle_res=r)
    for t in tests:
        for s in t["input_series"]:
            s["values"] = s["values"].replace("+-", "-")
    facts = world_facts(c, h)
    header = [f"C1 mechanical_v2 witness for rule {spec.rid}, contract {contract} (original rule text; alert renamed A;"
              f" for = 0)",
              f"loss {c.loss}; key {h['key']}; level {h['level']} tier {h['tier']} m {h['m']}; "
              f"selector-hidden {hid}; C3-admissible {c3}; {' '.join(c.notes)}",
              f"replay: promtool test rules {name}.yml"]
    doc = {"rule_files": [f"{name}.rules.yml"], "evaluation_interval": PE._dur(em), "tests": tests}
    p = outdir / f"{name}.yml"
    p.write_text("".join(f"# {x}\n" for x in header) + yaml.safe_dump(doc, sort_keys=False, width=200),
                 encoding="utf-8")
    return {"loss": c.loss, "key": h["key"], "m": h["m"], "c_heuristic": h["c_heuristic"],
            "selector_hidden": hid, "c3_admissible": c3, "notes": c.notes,
            "t_resolve_s": tr * em / 1000, "tau_s": c.tau_ms / 1000, "wstar_s": c.wstar_ms / 1000,
            "eval_s": em / 1000, "scrape_s": c.scrape_ms / 1000, "file": p.name,
            "families": sorted({s["family"] for s in c.series}), "n_series": len(c.series), "facts": facts}


def replay(path):
    code, out = PE.run_promtool(Path(path))
    return code == 0, out[-600:]


def file_sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def dumps(o):
    return json.dumps(o, default=str)
