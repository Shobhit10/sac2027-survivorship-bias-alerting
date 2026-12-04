"""Shared helpers for the SMT checks of Paper S (rq2_theory/smt).

Z3 is the official PyPI wheel z3-solver 5.1.0.0 (py3-none-win_amd64, SHA-256
1561efd36e06f4cb7cbf11b63a2fba8fc8fdeb9c5754df90c84f9bd7a4864552, equal to the digest published by
https://pypi.org/pypi/z3-solver/5.1.0.0/json), installed into ./_vendor (see STATUS.md).

Result convention for every check:
  expect = "unsat"  -> the negation of the encoded claim is unsatisfiable, i.e. the encoded claim is PROVED
                       (for the stated scope: a fixed bound, or symbolic/unbounded where stated);
  expect = "sat"    -> a model must exist: a witness for an existence claim, or a COUNTEREXAMPLE when a
                       premise is deliberately dropped; the model is printed and stored.
status PASS = result == expect; FAIL = the other definite answer; UNKNOWN = solver gave up (reported as such).
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(HERE, "_vendor")
if VENDOR not in sys.path:
    sys.path.insert(0, VENDOR)

import z3  # noqa: E402

RESULTS = []
VERBOSE = True
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass


def _val(v):
    try:
        if z3.is_rational_value(v):
            f = v.as_fraction()
            return str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"
        if z3.is_algebraic_value(v):
            return "~" + v.as_decimal(10)
    except Exception:  # pragma: no cover
        pass
    return str(v)


def format_model(m, limit=60):
    rows = []
    for d in sorted(m.decls(), key=lambda d: d.name()):
        name = d.name()
        if name.startswith("_aux") or name.startswith("k!") or name.startswith("/") or "!" in name:
            continue
        v = m[d]
        if isinstance(v, z3.FuncInterp):
            rows.append(f"{name} = {v.as_list()}")
        else:
            rows.append(f"{name} = {_val(v)}")
    if len(rows) > limit:
        rows = rows[:limit] + [f"... ({len(rows) - limit} more)"]
    return "; ".join(rows)


def solve(constraints, timeout_s=60, logic=None):
    s = z3.SolverFor(logic) if logic else z3.Solver()
    s.set("timeout", int(timeout_s * 1000))
    for c in constraints:
        s.add(c)
    t0 = time.perf_counter()
    r = s.check()
    dt = time.perf_counter() - t0
    model = format_model(s.model()) if r == z3.sat else None
    why = s.reason_unknown() if r == z3.unknown else None
    return str(r), dt, model, why


def vacuity(premises, timeout_s=60):
    """'sat' if the premises of an unsat (proof) query are satisfiable, i.e. the proof is not vacuous."""
    r, _, _, _ = solve(premises, timeout_s)
    return r


def record(cid, lemma, claim, expect, result, seconds, scope, encoding, note="", model=None, why=None,
           instances=1, detail=None, nonvacuous=None):
    status = "PASS" if result == expect else ("UNKNOWN" if result == "unknown" else "FAIL")
    rec = dict(id=cid, lemma=lemma, claim=claim, expect=expect, result=result, status=status,
               seconds=round(seconds, 4), instances=instances, scope=scope, encoding=encoding, note=note,
               model=model, reason_unknown=why, nonvacuous=nonvacuous, detail=detail)
    RESULTS.append(rec)
    if VERBOSE:
        vac = f"  premises-sat {nonvacuous}" if nonvacuous is not None else ""
        line = f"[{status:7s}] {cid:34s} {result:7s} (expect {expect:5s}) {seconds:8.3f}s  {scope}{vac}"
        print(line, flush=True)
        if model and (expect == "sat" or status != "PASS"):
            print("          model: " + model[:900], flush=True)
        if why:
            print("          reason_unknown: " + why, flush=True)
    return rec


def check(cid, lemma, claim, constraints, expect, scope, encoding, note="", timeout_s=60, logic=None,
          premises=None):
    r, dt, model, why = solve(constraints, timeout_s, logic)
    nv = None
    if premises is not None:
        nv = "1/1" if vacuity(premises, timeout_s) == "sat" else "0/1"
    return record(cid, lemma, claim, expect, r, dt, scope, encoding, note, model, why, nonvacuous=nv)


def family(cid, lemma, claim, instances, expect, scope, encoding, note="", timeout_s=60, mode="all",
           logic=None):
    """Run a family of instances [(param_label, constraints[, premises]), ...].

    mode="all": every instance must return `expect` (used for unsat proofs over a bound).
    mode="any": at least one instance must return `expect` (used for witnesses: the smallest one is kept).
    When an instance carries `premises` (the query without the negated claim), they are checked for
    satisfiability, and the number of non-vacuous instances is reported.
    """
    total = 0.0
    det = []
    first_bad = None
    hit = None
    nv_hits, nv_total = 0, 0
    for inst in instances:
        label, cons = inst[0], inst[1]
        prem = inst[2] if len(inst) > 2 else None
        r, dt, model, why = solve(cons, timeout_s, logic)
        total += dt
        d = dict(param=label, result=r, seconds=round(dt, 4), why=why)
        if prem is not None:
            nv_total += 1
            pv = vacuity(prem, timeout_s)
            d["premises"] = pv
            nv_hits += pv == "sat"
        det.append(d)
        if mode == "all" and r != expect and first_bad is None:
            first_bad = (label, r, model, why)
        if mode == "any" and r == expect and hit is None:
            hit = (label, model)
            break
    if mode == "all":
        if first_bad is None:
            res, model, why = expect, None, None
        else:
            res, model, why = first_bad[1], f"[{first_bad[0]}] {first_bad[2]}", first_bad[3]
    else:
        if hit is not None:
            res, model, why = expect, f"[{hit[0]}] {hit[1]}", None
        else:
            rs = {d["result"] for d in det}
            res = "unknown" if "unknown" in rs else ("unsat" if expect == "sat" else "sat")
            model, why = None, None
    nv = f"{nv_hits}/{nv_total}" if nv_total else None
    return record(cid, lemma, claim, expect, res, total, scope, encoding, note, model, why,
                  instances=len(det), detail=det, nonvacuous=nv)


def zsum(xs):
    xs = list(xs)
    if not xs:
        return z3.RealVal(0)
    return z3.Sum(xs)


def zisum(xs):
    xs = list(xs)
    if not xs:
        return z3.IntVal(0)
    return z3.Sum(xs)


def zand(xs):
    xs = list(xs)
    return z3.And(xs) if xs else z3.BoolVal(True)


def zor(xs):
    xs = list(xs)
    return z3.Or(xs) if xs else z3.BoolVal(False)


def dump(path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(RESULTS, f, indent=1)
