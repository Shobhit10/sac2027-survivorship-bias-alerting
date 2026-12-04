"""Run every pre-registered promtool scenario (PREREG.md §3 + addendum 1) for v1 (locked) and v2; write outcomes.

python run_all.py [family ...]      (default: all families; finished family/variant outputs are reused)
"""
import gzip
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gsim import NEWPOD, OFFS, PODS0, T_REC, Pod, Scenario
from gharness import outcomes, parse, run, write_test

HERE = Path(__file__).resolve().parent
RUNS, RES = HERE / "runs", HERE / "results"
PHASES = list(range(30))
CHUNK = 10
A, B, C = PODS0["A"], PODS0["B"], PODS0["C"]


def until(rec, t):
    return not (rec and t >= T_REC)


def mk(sid, prof, rec=False, **kw):
    sc = Scenario(sid, prof, recovery=rec, **kw)
    return sc


def loss_family(sid, prof, kind, rec=False, pods=(A, B)):
    def f(k):
        sc = mk(sid, prof, rec)
        tp = 600 + k
        if kind == "family":
            sc.expose = lambda p, c, le, t: not (p.name in pods and t >= tp and until(rec, t))
        elif kind == "combo":
            sc.expose = lambda p, c, le, t: not (p.name in pods and c == "front-end" and t >= tp and until(rec, t))
        elif kind == "ge250":
            sc.expose = lambda p, c, le, t: not (p.name in pods and le >= 250 and t >= tp and until(rec, t))
        elif kind == "inf":
            sc.expose = lambda p, c, le, t: not (p.name in pods and le == float("inf") and t >= tp and until(rec, t))
        elif kind == "le500":
            sc.expose = lambda p, c, le, t: not (p.name in pods and le == 500 and t >= tp and until(rec, t))
        elif kind == "podlabel":
            sc.podlabel = lambda p, t: not (p.name in pods and t >= tp and until(rec, t))
        return sc
    return f


def jitter_family(sid, J, rec):
    def f(seed):
        sc = mk(sid, "strong", rec)
        sc.pods = [Pod(PODS0[r], r, 0, off=OFFS[r], jitter=J, seed=seed * 10 + i) for i, r in enumerate("ABCD")]
        return sc
    return f


def replace_family(sid, prof, lost_first=False, lag=0, si_new=5, both=False):
    reps = ("A", "B") if both else ("B",)

    def f(k):
        sc = mk(sid, prof)
        t_rep = (720 if lost_first else 600) + k
        pods = []
        oracle = {}
        for r in "ABCD":
            if r in reps:
                old = Pod(PODS0[r], r, 0, end=t_rep, off=OFFS[r])
                new = Pod(NEWPOD[r], r, t_rep, off=(t_rep + 1) % si_new, si=si_new)
                pods += [old, new]
                oracle[new.name] = (t_rep + lag, 10 ** 9)
            else:
                pods.append(Pod(PODS0[r], r, 0, off=OFFS[r]))
        sc.pods, sc.oracle = pods, oracle
        if lost_first:
            lost = {PODS0[r] for r in reps}
            sc.fail = lambda p, t: p.name in lost and t >= 600
        return sc
    return f


def restart_family(sid, down, rec=False):
    def f(k):
        sc = mk(sid, "near1", rec)
        tx = 600 + k
        sc.restarts = {A: [(tx, tx + down)]}
        return sc
    return f


def window_family(sid, kind, n):
    def f(k):
        tp = 600 + k
        if kind == "nofault":
            sc = mk(sid, "strong")
            sc.no_fault = True
            sc.fail = lambda p, t: p.name == C and tp <= t < tp + 5 * n
            return sc
        sc = mk(sid, "near1")
        if kind == "fail":
            sc.fail = lambda p, t: p.name == A and tp <= t < tp + 5 * n
        elif kind == "combo":
            sc.expose = lambda p, c, le, t: not (p.name == A and c == "front-end" and tp <= t < tp + 5 * n)
        return sc
    return f


def single(sid, prof, rec=False):
    return lambda k: mk(sid, prof, rec)


FAMILIES = {
    "S0": (single("S0", "strong"), [0]), "S0r": (single("S0r", "strong", True), [0]),
    "N0": (single("N0", "near1"), [0]), "N0r": (single("N0r", "near1", True), [0]),
    "ML1": (loss_family("ML1", "strong", "family"), PHASES),
    "ML2": (loss_family("ML2", "strongFE", "combo"), PHASES),
    "ML2r": (loss_family("ML2r", "strongFE", "combo", rec=True), PHASES),
    "ML3": (loss_family("ML3", "strong", "podlabel"), PHASES),
    "PB1": (loss_family("PB1", "strong", "ge250"), PHASES),
    "PB1r": (loss_family("PB1r", "strong", "ge250", rec=True), PHASES),
    "PB2": (loss_family("PB2", "strong", "inf"), PHASES),
    "PB3": (loss_family("PB3", "strong", "le500"), PHASES),
    "J1": (jitter_family("J1", 1, False), [1, 2, 3, 4, 5]), "J1r": (jitter_family("J1r", 1, True), [1, 2, 3, 4, 5]),
    "J2": (jitter_family("J2", 2, False), [1, 2, 3, 4, 5]), "J2r": (jitter_family("J2r", 2, True), [1, 2, 3, 4, 5]),
    "TR1": (replace_family("TR1", "strong"), PHASES),
    "TR1n1": (replace_family("TR1n1", "near1"), PHASES), "TR1n2": (replace_family("TR1n2", "near2"), PHASES),
    "TR2": (replace_family("TR2", "near1", lag=30), PHASES),
    "TRLs": (replace_family("TRLs", "strong", lost_first=True, both=True), PHASES),
    "TRL1": (replace_family("TRL1", "near1", lost_first=True), PHASES),
    "TRL2": (replace_family("TRL2", "near2", lost_first=True), PHASES),
    "TR2L": (replace_family("TR2L", "near1", lost_first=True, lag=30), PHASES),
    "E5L1": (replace_family("E5L1", "near1", lost_first=True, si_new=4), PHASES),
    "E5L2": (replace_family("E5L2", "near2", lost_first=True, si_new=4), PHASES),
    "E5n1": (replace_family("E5n1", "near1", si_new=4), PHASES),
    "CR1": (restart_family("CR1", 0), PHASES), "CR2": (restart_family("CR2", 10), PHASES),
    "CR2r": (restart_family("CR2r", 10, rec=True), PHASES),
    "E2": (window_family("E2", "combo", 2), PHASES),
    "E3": (window_family("E3", "fail", 2), PHASES), "E4": (window_family("E4", "fail", 3), PHASES),
    "B1": (window_family("B1", "nofault", 1), PHASES),
}


def job(fam, variant, chunk_i, keys):
    fn, _ = FAMILIES[fam]
    names = [f"{fam}_{variant}_k{k}" for k in keys]
    path = RUNS / f"{fam}_{variant}_{chunk_i}.yml"
    write_test(path, variant, [(n, fn(k)) for n, k in zip(names, keys)])
    t0 = time.time()
    out = run(path)
    with gzip.open(RUNS / f"{fam}_{variant}_{chunk_i}.log.gz", "wt", encoding="utf-8") as f:
        f.write(out)
    rec = parse(out, names)
    missing = [n for n in names if n not in rec or len(rec[n]) != 29]
    if missing or "error" in out.lower().replace("errors/other", ""):
        bad = [ln for ln in out.splitlines() if "error" in ln.lower()][:3]
        raise RuntimeError(f"{fam} {variant} chunk {chunk_i}: missing {missing[:3]} {bad}")
    path.unlink()
    return {n: {"k": k, "outcome": outcomes(rec[n]),
                "trace": {t: {"suff": r["suff"], "p99": r["p99"], "ref": r["ref"], "alerts": sorted(r["alerts"])}
                          for t, r in sorted(rec[n].items())}}
            for n, k in zip(names, keys)}, round(time.time() - t0, 1)


def main():
    fams = sys.argv[1:] or list(FAMILIES)
    RUNS.mkdir(exist_ok=True)
    RES.mkdir(exist_ok=True)
    todo = []
    for fam in fams:
        for variant in ("v1", "v2"):
            if (RES / f"out_{fam}_{variant}.json").exists():
                continue
            keys = FAMILIES[fam][1]
            for ci in range(0, len(keys), CHUNK):
                todo.append((fam, variant, ci // CHUNK, keys[ci:ci + CHUNK]))
    print("jobs:", len(todo), flush=True)
    acc = {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(job, *j): j for j in todo}
        for fu in futs:
            fam, variant, ci, _ = futs[fu]
            res, secs = fu.result()
            acc.setdefault((fam, variant), {}).update(res)
            if len(acc[(fam, variant)]) == len(FAMILIES[fam][1]):
                (RES / f"out_{fam}_{variant}.json").write_text(json.dumps(acc[(fam, variant)], indent=0), encoding="utf-8")
            print(f"done {fam} {variant} chunk {ci} ({secs}s)", flush=True)


if __name__ == "__main__":
    main()
