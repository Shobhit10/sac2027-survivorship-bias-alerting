"""Mechanism categories of every disagreement in the matched cells (assigned by hand AFTER the run, descriptive,
not a test; PROTOCOL.md 6.5). Writes results/MECHANISMS.csv from results/DISAGREEMENTS.csv + the table below.

    python -B mechanisms.py

Categories:
  FP-A  the rule cannot fire in any world (PromQL semantics); the checker has no satisfiability check. No silent
        resolution can occur because the alert never fires; counted as FP by the protocol.
  FP-B  reference bound / value model (vacuous N): the rule can fire in real data, but not within the generator's
        value grid, timeline (< 1 h of history) or dynamics; hazard status unknown.
  FP-E  engine evidence of a hazard outside the reference's bound (independent witness or post-hoc probe,
        results/POSTHOC_PROBES.json): the reference N is a bounded-search miss.
  FP-C  genuine checker false positive in the model (no partial-loss hazard exists by construction).
  FP-U  non-vacuous N, warned branch not exercised within the bound; unknown.
  FN-S  checker abstains (`unsupported`, outside F_core); the engine witnesses a hazard. A scope limit.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent

M = {
    # FP-A never fires
    "github/rb844a6b8bb5b668": ("FP-A", "histogram_quantile over `sum by (route)`: `le` aggregated away, the input has no "
                                "bucket boundaries, histogram_quantile returns nothing", "semantics"),
    "pilot/r91a271968d1bea0": ("FP-A", "`sum by (job) (x == 0) > 0`: a sum of zeros is 0, never > 0", "semantics"),
    "pilot_mixins/r1c50fc2070b23a6": ("FP-A", "err/clamp_min(err+complete, 1) <= 1 for non-negative rates; threshold 25 "
                                      "(a percent threshold on a fraction)", "semantics"),
    "github/rf9e2fb0da5c2f7f": ("FP-A", "`and` between a labelled operand and a label-less `sum(...)` without on(): the "
                                "label sets never match, the result is always empty", "semantics"),
    "github/r4785f4d302f834d": ("FP-A", "as rf9e2fb0: labelled `increase(...) == 0` `and` label-less `sum(...) > 0`",
                                "semantics"),
    "github/r8b6db1481664168": ("FP-A", "as rf9e2fb0: labelled rate ratio `and` label-less sum ratio", "semantics"),
    "github/r8e2cb8c949fd48e": ("FP-A", "`sum by (datname) (...) > pg_settings_max_connections * 0.9`: one-to-one "
                                "comparison of disjoint label sets ({datname} vs the scraped series' labels), never "
                                "matches", "semantics"),
    "pilot_mixins/rf43474e457ad78b": ("FP-A", "`timestamp(...) < time() - 36000`: timestamp() of an instant vector is "
                                      "within the 5 min lookback of the evaluation time, never 10 h old", "semantics"),
    # FP-B bound / value model (vacuous)
    "github/r5508587c556637b": ("FP-B", "`offset 1d` comparison: the world timeline has no data 1 d back", "bound"),
    "github/r605c61e4859d94b": ("FP-B", "`offset 1h` gate: timeline too short; the hazard (the lost target's 1 h-old "
                                "traffic leaves the gate an hour after the loss) would need > 2 h", "bound"),
    "pilot_mixins/rd06acb3b262b25a": ("FP-B", "needs a 1.5x rate acceleration against `rate[50m] offset 10m`; the "
                                      "generator's counters have constant slope", "bound"),
    "github/rfe1ba9846120c9d": ("FP-B", "cross-family ratio (working set / limit) > 0.8 not reached by the value model "
                                "(exp only; def and v1.5 L2-only)", "bound"),
    "github/r2ca1b7c95e6dc0c": ("FP-B", "cross-family ratio (throttled / periods) > 0.25 not reached; 811 of 4,000 "
                                "declared worlds unbuildable (unsatisfiable matcher combinations) (exp only)", "bound"),
    "github/r6ad49fee1911c64": ("FP-B", "value window (80, 90) through a recording rule not reached (exp only)", "bound"),
    "github/r0d849432694843a": ("FP-B", "histogram_quantile over `..._percentiles` by (le, quantile): no `_bucket` "
                                "suffix, the generator gives it no `le`; whether real series carry `le` is unknown",
                                "bound"),
    # FP-E engine evidence outside the bound
    "github/r49056ed9d2198c6": ("FP-E", "threshold 300 MiB/s outside the value grid (vacuous); independent multi-job "
                                "witness (two jobs scrape one instance, one job deleted) in checker/v161/witness_mj, "
                                "replayed SUCCESS here (exp only; def and v1.5 L2-only)", "mj witness"),
    "github/r3e75d18f5202933": ("FP-E", "count ratio: within K <= 6 the alert resolves only when every down target is "
                                "lost (numerator vanishes: tier B, L2 by FORMAL_MODEL A28; 83 such worlds) — the v1.5 "
                                "campaign witness is exactly this; a tier-A M-persist world needs > 10 targets: "
                                "post-hoc probe with 15 targets SUCCESS", "campaign + probe"),
    "pilot_mixins/ra4bbc50ecf0fd23": ("FP-E", "gate pooled through `on(harbor_project_quota_usage_byte)` (a label that "
                                      "does not exist): needs quota = -1 (Harbor 'unlimited') on the key's target and "
                                      "the gate from another target; not generated within 4,000 worlds (tier B only); "
                                      "post-hoc probe SUCCESS (the world is not C3-admissible: negative value)", "probe"),
    "github/r2f107d17c58445c": ("FP-E", "`offset 1h` pooled sum (vacuous: timeline); post-hoc probe over 140 min "
                                "SUCCESS (H3, M-persist)", "probe"),
    # FP-U
    "pilot/r9358b92561b594b": ("FP-U", "the warned branch `min(time() - ts) > 10800` never fires within the timeline; "
                               "the firing worlds fire through `max(max_over_time(ts[3h])) == 0`, where partial loss "
                               "does not resolve", "bound"),
    # FP-C genuine
    "github/r3fb1c0ff378c4f0": ("FP-C", "known XT1 false positive (V161_REPORT: synthetic-only `up == 1 and "
                                "avg_over_time(scrape_samples_scraped[10m]) < 1`; both conjuncts are the key's own "
                                "target); v1.5 L2-only", "known"),
    "github/r03b681d6df11e48": ("FP-C", "known XS1 false positive (aitra self-join; one-to-one on(namespace, model, "
                                "hardware) admits one series per group, two targets per group is an engine error: "
                                "1,514 of 3,400 declared worlds excluded); v1.5 L2-only", "known"),
    "github/rb3c63d48c43c7bf": ("FP-C", "gate `and on(job, instance) (up == 1)` matches on the full declared identity: "
                                "the gate is the key's own target, its loss is own loss (54 tier-B worlds, no tier A); "
                                "also warned by v1.6.1-def and v1.5", "new"),
    # FN
    "github/rd45d533174280bd": ("FN-S", "unsupported (out_of_core:cmp:vector_threshold:filtered); engine witness under "
                                "both contracts", "abstain"),
    "github/ra84104dbf9a4fa5": ("FN-S", "unsupported (out_of_core:set:and:on()); engine witness under both contracts "
                                "(declared witness W-diff)", "abstain"),
    "github/rb81fd9e543574a8": ("FN-S", "unsupported (out_of_core:set:and:on()); engine witness under both contracts "
                                "(declared witness W-diff)", "abstain"),
}


def main():
    rows = list(csv.DictReader(open(HERE / "results" / "DISAGREEMENTS.csv", encoding="utf-8")))
    by = defaultdict(list)
    first = {}
    for r in rows:
        by[r["key"]].append(f"{r['cell']}:{r['type']}")
        first.setdefault(r["key"], r)
    missing = [k for k in by if k not in M]
    if missing:
        raise SystemExit(f"no mechanism for {missing}")
    with open(HERE / "results" / "MECHANISMS.csv", "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "unit_id", "stratum", "cells", "vacuous", "category", "evidence", "mechanism", "expr"])
        for k, cells in by.items():
            r = first[k]
            cat, mech, ev = M[k]
            w.writerow([k, r["unit_id"], r["stratum"], ";".join(cells), r["vacuous"], cat, ev, mech, r["expr"][:300]])
    from collections import Counter
    c = Counter((M[k][0], "v161_exp|declared" in ";".join(v), "v161_def|original" in ";".join(v),
                 "v15|original" in ";".join(v)) for k, v in by.items())
    for x, n in sorted(c.items()):
        print(x, n)


if __name__ == "__main__":
    main()
