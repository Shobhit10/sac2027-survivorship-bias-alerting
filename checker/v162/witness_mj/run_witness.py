"""Run the multi-job witness builder (mjw.py) on the frozen v1.6.1 (PREREG_V161 §5.3, §5.5).

    python -B run_witness.py --set new        # union rules L3 under v1.6.1 default and not under v1.6 default
    python -B run_witness.py --set evalset    # evaluation-set rules: v1.6.1 default L3, mechanical truth T1 not H
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import csv
import json
import os
import shutil
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
V161 = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(V161))
sys.path.insert(0, V161)
sys.path.insert(0, HERE)

import mjw  # noqa: E402
from silencecheck import RecordingIndex  # noqa: E402
from silencecheck.api import classify_rule  # noqa: E402

CORPORA = ("pilot", "pilot_mixins", "github")
RES = os.path.join(HERE, "results")
MECH = os.path.join(ROOT, "corpus", "evalset", "mechanical", "results", "MECH_TRUTH.csv")


def read_jsonl(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=("new", "evalset"), required=True)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    rules, recs = {}, {}
    for c in CORPORA:
        rules[c] = {r["rule_id"]: r for r in read_jsonl(os.path.join(ROOT, "corpus", c, "rules.jsonl"))}
        recs[c] = RecordingIndex(read_jsonl(os.path.join(ROOT, "corpus", c, "recording_rules.jsonl")))
    meta = {}
    if a.set == "new":
        ch = [c for c in read_jsonl(os.path.join(V161, "deltas", "results", "union_changes_v161.jsonl"))
              if c["contract"] == "exp" and c["v161"] == "L3" and c["v16"] != "L3"]
        keys = sorted(c["key"] for c in ch)
        meta = {c["key"]: {"fix": c["fix"], "f1_category": c["f1_category"], "synthetic_only": c["synthetic_only"],
                           "pairs": c["v161_pairs"]} for c in ch}
    else:
        rows = list(csv.DictReader(open(MECH, encoding="utf-8")))
        keys = []
        for r in rows:
            k = f"{r['corpus']}/{r['rid']}"
            row = classify_rule(rules[r["corpus"]][r["rid"]], recs[r["corpus"]], None, contract="exp",
                                with_assurance=False)
            if row["level"] == "L3" and r["T1"] != "H" and r["T1"] != "OOM":
                keys.append(k)
                meta[k] = {"sid": r["sid"], "T1": r["T1"], "pairs": row["warn_pairs"]}
    work = os.path.join(HERE, "_work")
    outdir = os.path.join(HERE, f"witnesses_{a.set}")
    os.makedirs(RES, exist_ok=True)
    out, t0 = [], time.time()

    def job(k):
        corpus, rid = k.split("/", 1)
        r = rules[corpus][rid]
        return mjw.witness(r, mjw.index_for(r, recs[corpus]), work, outdir)

    with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(job, k): k for k in keys}
        for i, f in enumerate(cf.as_completed(futs)):
            k = futs[f]
            try:
                res = f.result()
            except Exception as exc:
                res = {"confirmed": False, "reason_unconfirmed": "driver", "detail": repr(exc)}
            corpus, rid = k.split("/", 1)
            out.append({"key": k, **meta.get(k, {}), **res, "expr": rules[corpus][rid]["expr"][:300]})
            if (i + 1) % 25 == 0:
                print(f"{i + 1}/{len(keys)} {time.time() - t0:.0f}s", flush=True)
    shutil.rmtree(work, ignore_errors=True)
    out.sort(key=lambda x: x["key"])
    with open(os.path.join(RES, f"mjw_{a.set}.jsonl"), "w", encoding="utf-8", newline="\n") as fh:
        for o in out:
            fh.write(json.dumps(o, default=str) + "\n")
    summ = {"set": a.set, "rules": len(out), "confirmed": sum(o["confirmed"] for o in out),
            "confirmed_w_dup": sum(1 for o in out if o["confirmed"] and o["phase"] == "dup"),
            "confirmed_w_diff": sum(1 for o in out if o["confirmed"] and o["phase"] == "diff"),
            "unconfirmed_reasons": dict(collections.Counter(o.get("reason_unconfirmed") for o in out
                                                            if not o["confirmed"])),
            "seconds": round(time.time() - t0)}
    if a.set == "new":
        by = collections.defaultdict(lambda: collections.Counter())
        for o in out:
            fx = "+".join(o.get("fix") or [])
            by[fx]["rules"] += 1
            by[fx]["confirmed_" + (o["phase"] or "none")] += o["confirmed"]
        summ["by_fix"] = {k: dict(v) for k, v in by.items()}
    json.dump(summ, open(os.path.join(RES, f"MJW_{a.set.upper()}.json"), "w", encoding="utf-8"), indent=1)
    print(json.dumps(summ))


if __name__ == "__main__":
    main()
