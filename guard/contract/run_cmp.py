"""POST-HOC refinement (GUARD_CONTRACT.md Â§Deviations D2): re-run the families in which the complete world D*
differs from the logical-replica REF (replacements, departures) with a third world, CMP = OBS with every loss knob
neutralised, to separate loss-caused certainty violations (FC*: suff = 1, observed p99 <= 150, CMP p99 > 150)
from estimator warm-up effects (FC against REF only). Outputs results/out_cmp_<family>_<variant>.json.
python run_cmp.py [--variants v1,v2[,v2b]] [family ... | ALL]
"""
import gzip
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import run_all
import run_explore  # noqa: F401  (registers the exploratory families)
from gharness import outcomes, parse, run, write_test

FAMS = ["TRL1", "TR2L", "E5L1", "E5L2", "TRL2", "TRLs", "E2", "CR2", "SD1", "SDs"]


def job(fam, variant, ci, keys):
    fn, _ = run_all.FAMILIES[fam]
    names = [f"cmp_{fam}_{variant}_k{k}" for k in keys]
    path = run_all.RUNS / f"cmp_{fam}_{variant}_{ci}.yml"
    write_test(path, variant, [(n, fn(k)) for n, k in zip(names, keys)], with_cmp=True)
    t0 = time.time()
    out = run(path)
    with gzip.open(run_all.RUNS / f"cmp_{fam}_{variant}_{ci}.log.gz", "wt", encoding="utf-8") as f:
        f.write(out)
    rec = parse(out, names)
    missing = [n for n in names if n not in rec or len(rec[n]) != 29]
    if missing:
        raise RuntimeError(f"{fam} {variant} {ci}: missing {missing[:3]}")
    path.unlink()
    return {n: {"k": k, "outcome": outcomes(rec[n]),
                "trace": {t: {"suff": r["suff"], "p99": r["p99"], "ref": r["ref"], "cmp": r["cmp"],
                              "alerts": sorted(r["alerts"])} for t, r in sorted(rec[n].items())}}
            for n, k in zip(names, keys)}, round(time.time() - t0, 1)


def main():
    args = sys.argv[1:]
    variants = ("v1", "v2")
    if args and args[0] == "--variants":
        variants = tuple(args[1].split(","))
        args = args[2:]
    fams = list(run_all.FAMILIES) if args == ["ALL"] else (args or FAMS)
    todo = []
    for fam in fams:
        for v in variants:
            if (run_all.RES / f"out_cmp_{fam}_{v}.json").exists():
                continue
            keys = run_all.FAMILIES[fam][1]
            for ci in range(0, len(keys), run_all.CHUNK):
                todo.append((fam, v, ci // run_all.CHUNK, keys[ci:ci + run_all.CHUNK]))
    print("jobs:", len(todo), flush=True)
    acc = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(job, *j): j for j in todo}
        for fu in futs:
            fam, v, ci, _ = futs[fu]
            res, secs = fu.result()
            acc.setdefault((fam, v), {}).update(res)
            if len(acc[(fam, v)]) == len(run_all.FAMILIES[fam][1]):
                (run_all.RES / f"out_cmp_{fam}_{v}.json").write_text(json.dumps(acc[(fam, v)], indent=0), encoding="utf-8")
            print(f"done {fam} {v} chunk {ci} ({secs}s)", flush=True)


if __name__ == "__main__":
    main()

