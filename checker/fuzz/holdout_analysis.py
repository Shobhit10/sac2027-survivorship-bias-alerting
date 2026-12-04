"""Analysis of the pre-registered holdout (HOLDOUT_PREREG.md): counterexample counts and one-sided 95 % Clopper-Pearson
upper bounds on the counterexample rate per valid case and per tier-A hazard case.

    python holdout_analysis.py --name holdout_v14
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent


def binom_cdf(k, n, p):
    """P(X <= k) for X ~ Bin(n, p), summed in log space (k small)."""
    if p <= 0:
        return 1.0
    if p >= 1:
        return 0.0 if k < n else 1.0
    lp, lq = math.log(p), math.log1p(-p)
    tot = 0.0
    for i in range(0, k + 1):
        tot += math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
    return min(1.0, tot)


def cp_upper(k, n, alpha=0.05):
    """One-sided (1 - alpha) Clopper-Pearson upper bound for k successes in n trials."""
    if n <= 0:
        return float("nan")
    if k >= n:
        return 1.0
    if k == 0:
        return 1.0 - alpha ** (1.0 / n)
    lo, hi = k / n, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if binom_cdf(k, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="holdout_v14")
    args = ap.parse_args(argv)
    d = json.loads((HERE / "results" / args.name / "summary.json").read_text(encoding="utf-8"))
    st = d["status"]
    n_cases = d["cases"]
    n_valid = sum(v for k, v in st.items() if k not in ("excluded", "unsupported"))
    n_haz = d["misc"].get("cases_with_hazard_tierA", 0)
    k_ce = st.get("ce", 0)
    k_keys = sum(v for k, v in d["hz"].items() if k.startswith("A|") and k.endswith("ce=True"))
    n_keys = sum(v for k, v in d["hz"].items() if k.startswith("A|"))
    tier_b = st.get("ce_own", 0)
    kinds = {k[len("cls_A_"):]: v for k, v in d["misc"].items() if k.startswith("cls_A_") and "heur" not in k}
    res = {
        "name": d["name"], "checker": d["checker"], "seeds": d["seeds"], "cases": n_cases,
        "cases_per_s": d["cases_per_s"], "excluded": d.get("excl", {}), "status": st,
        "valid_cases": n_valid, "tierA_hazard_cases": n_haz, "tierA_hazard_keys": n_keys,
        "counterexample_cases": k_ce, "counterexample_keys": k_keys,
        "cp95_upper_per_valid_case": cp_upper(k_ce, n_valid),
        "cp95_upper_per_hazard_case": cp_upper(k_ce, n_haz),
        "cp95_upper_per_hazard_key": cp_upper(k_keys, n_keys),
        "tierA_class_kinds": kinds,
        "tierB_cases_A28_sensitivity": tier_b,
        "tierB_keys_A28_sensitivity": sum(v for k, v in d["hz"].items() if k.startswith("B|") and k.endswith("ce=True")),
    }
    out = HERE / "results" / args.name / "analysis.json"
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
