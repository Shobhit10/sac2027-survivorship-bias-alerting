"""Mechanism categories of the v1.6.2 RC disagreements (ADDITIONAL ANALYSIS, AMENDMENTS A7; assigned by hand after
scoring, descriptive). Reuses the v1.6.1 categories of mechanisms.py and adds:

  FP-P  premise mismatch introduced by D132/XA1: v1.6.2's legacy contract ("def") no longer assumes C1a (every series
        carries its target's identity labels) and warns the reading in which `pod`/`host`/... may be absent or shared;
        the original-schema reference generates only C1a worlds (each target carries distinct pinning labels), so it
        cannot witness such a hazard by construction. The declared reference (where these labels are data labels) is
        the relevant evidence and is reported next to it.

    python -B mechanisms_v162.py      -> results/v162/MECHANISMS_v162.csv
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

import mechanisms as MB

HERE = Path(__file__).resolve().parent
NEW = {
    "github/r995d6b4e7b709c4": ("FP-P", "XA1: `sum by (namespace, pod, container)` ratio read without `pod` pinning; "
                                "witnessed by the declared reference (W-diff) and by the v1.6 instance-only campaign "
                                "(RC change list)", "declared H"),
    "github/r679edf58f781224": ("FP-P", "XA1: `sum by (namespace, pod, container)` / on(...) ratio read without `pod` "
                                "pinning; witnessed by the declared reference (no collision; `pod` a shared data label) "
                                "and by the v1.6 instance-only campaign", "declared H"),
    "github/rae3176f3f2c2642": ("FP-P", "XA1: gate `AND on(host, family) sum by (host, family) (...)` read without "
                                "`host` pinning; witnessed by the declared reference (two jobs, `host` a data label); "
                                "the RC's own instance-only witness search could not build it (36 h window)", "declared H"),
}


def main():
    rows = list(csv.DictReader(open(HERE / "results" / "v162" / "DISAGREEMENTS_v162.csv", encoding="utf-8")))
    by, first = defaultdict(list), {}
    for r in rows:
        by[r["key"]].append(f"{r['cell']}:{r['type']}")
        first.setdefault(r["key"], r)
    out = []
    for k, cells in by.items():
        if k in NEW:
            cat, mech, ev = NEW[k]
        elif k in MB.M:
            cat, mech, ev = MB.M[k]
            if k == "github/r2ca1b7c95e6dc0c":
                mech += "; v1.6.2-def now also warns it (XA1); the RC's own instance-only witness search: control never fires"
        else:
            raise SystemExit(f"no mechanism for {k}")
        r = first[k]
        out.append([k, r["unit_id"], r["stratum"], ";".join(cells), r["vacuous"], r["other_ref_label"], cat, ev, mech,
                    r["expr"][:300]])
    with open(HERE / "results" / "v162" / "MECHANISMS_v162.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "unit_id", "stratum", "cells", "vacuous", "other_reference_label", "category", "evidence",
                    "mechanism", "expr"])
        w.writerows(out)
    c = Counter((x[6], x[3]) for x in out)
    for cell in ("v162_exp|declared", "v162_def|original"):
        print(cell, dict(Counter(x[6] for x in out if f"{cell}:FP" in x[3])),
              "FN", dict(Counter(x[6] for x in out if f"{cell}:FN" in x[3])))


if __name__ == "__main__":
    main()
