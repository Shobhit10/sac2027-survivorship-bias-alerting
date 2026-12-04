"""Small exact-statistics helpers (no SciPy dependency)."""
from __future__ import annotations

import math
import random


def binom_cdf(k, n, p):
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0
    lp, lq = math.log(p), math.log1p(-p)
    lg = math.lgamma
    base = lg(n + 1)
    return min(1.0, sum(math.exp(base - lg(i + 1) - lg(n - i + 1) + i * lp + (n - i) * lq) for i in range(0, k + 1)))


def clopper_pearson(k, n, alpha=0.05):
    """Exact two-sided (1-alpha) interval for a binomial proportion."""
    if n == 0:
        return (float("nan"), float("nan"))

    def solve(f, lo=0.0, hi=1.0):
        for _ in range(200):
            mid = (lo + hi) / 2
            if f(mid):
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2
    lo = 0.0 if k == 0 else solve(lambda p: 1 - binom_cdf(k - 1, n, p) >= alpha / 2)
    hi = 1.0 if k == n else solve(lambda p: binom_cdf(k, n, p) <= alpha / 2)
    return (lo, hi)


def wilson(k, n, z=1.959963984540054):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def confusion(rows, wt=False):
    """rows: dicts with pred (bool), truth (bool), w (weight)."""
    tp = fp = fn = tn = 0.0
    for r in rows:
        x = r["w"] if wt else 1
        if r["pred"] and r["truth"]:
            tp += x
        elif r["pred"]:
            fp += x
        elif r["truth"]:
            fn += x
        else:
            tn += x
    return tp, fp, fn, tn


def metrics(tp, fp, fn, tn):
    P = tp / (tp + fp) if tp + fp else float("nan")
    R = tp / (tp + fn) if tp + fn else float("nan")
    S = tn / (tn + fp) if tn + fp else float("nan")
    F = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else float("nan")
    n = tp + fp + fn + tn
    po = (tp + tn) / n if n else float("nan")
    pe = ((tp + fp) * (tp + fn) + (fn + tn) * (fp + tn)) / (n * n) if n else float("nan")
    kappa = (po - pe) / (1 - pe) if n and pe != 1 else float("nan")
    return {"precision": P, "recall": R, "specificity": S, "f1": F, "kappa": kappa, "accuracy": po}


def strat_bootstrap(rows, stat, strata_key="stratum", B=10000, seed=20261013):
    """Percentile interval of stat(rows_replicate) resampling within strata (fixed stratum sizes)."""
    rng = random.Random(seed)
    by = {}
    for r in rows:
        by.setdefault(r[strata_key], []).append(r)
    keys = sorted(by)
    vals = []
    for _ in range(B):
        rep = []
        for k in keys:
            g = by[k]
            rep.extend(g[rng.randrange(len(g))] for _ in range(len(g)))
        v = stat(rep)
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            vals.append(v)
    vals.sort()
    if not vals:
        return (float("nan"), float("nan"), 0)
    lo = vals[int(0.025 * (len(vals) - 1))]
    hi = vals[int(0.975 * (len(vals) - 1))]
    return (lo, hi, len(vals))


def cluster_bootstrap(clusters, B=2000, seed=20261015):
    """clusters: list of (k, n). Ratio estimator sum k / sum n; percentile interval."""
    rng = random.Random(seed)
    m = len(clusters)
    vals = []
    for _ in range(B):
        k = n = 0
        for _ in range(m):
            a, b = clusters[rng.randrange(m)]
            k += a
            n += b
        vals.append(k / n)
    vals.sort()
    return vals[int(0.025 * (B - 1))], vals[int(0.975 * (B - 1))]
