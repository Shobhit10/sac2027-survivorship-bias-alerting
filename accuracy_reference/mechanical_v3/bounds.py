"""Zero-count-aware recall bounds for the C1 top-up (PROTOCOL.md §5). No SciPy; uses stats2 (copied, locked in v2).

Notation per stratum h: N_h frame units, n_h sampled units (phase 1 + top-up), tp_h sampled units that are warned
and HAZARD-WITNESSED, fn_h sampled units that are unwarned and HAZARD-WITNESSED (OOM and N units count as non-H).
Frame-level unit recall = T / (T + M), T = sum_h (warned H units), M = sum_h (unwarned H units).

- R_Z(conf): S3 and S4 (the strata in which the checker does not warn and reports `conditional` or
  `safe-under-declared-schema`) contribute N_h * CP_upper(fn_h, n_h; conf) unwarned hazards (one-sided
  Clopper-Pearson); every other quantity at its design-weighted point estimate. conf = 0.95: primary target
  quantity; conf = 0.975: the mechanical_v2 supplementary method (comparability).
- R_Z95_FPC: as R_Z(0.95) with the exact finite-population (hypergeometric) one-sided bound for S3/S4.
- R_SIM: simultaneous one-sided lower confidence bound (Bonferroni): every non-empty (stratum, warn status) cell c
  gets a one-sided bound at level 1 - 0.05/k (k = number of such cells): warned cells a CP lower bound on their
  H units, unwarned cells a CP upper bound; R_SIM = T_L / (T_L + M_U) (recall is increasing in T, decreasing in M).
"""
from __future__ import annotations

import math

import stats2 as S2

ZERO_COUNT_STRATA = ("S3_conditional", "S4_not_flagged")


def cp_upper(x, n, conf):
    if n <= 0:
        return 1.0
    if x >= n:
        return 1.0
    return S2.beta_ppf(conf, x + 1, n - x)


def cp_lower(x, n, conf):
    if n <= 0 or x <= 0:
        return 0.0
    return S2.beta_ppf(1 - conf, x, n - x + 1)


def _lcomb(a, b):
    if b < 0 or b > a:
        return -math.inf
    return math.lgamma(a + 1) - math.lgamma(b + 1) - math.lgamma(a - b + 1)


def hyper_cdf(x, n, N, D):
    """P(X <= x), X ~ Hypergeometric(population N, successes D, draws n)."""
    den = _lcomb(N, n)
    s = 0.0
    for k in range(0, x + 1):
        lp = _lcomb(D, k) + _lcomb(N - D, n - k) - den
        if lp > -math.inf:
            s += math.exp(lp)
    return s


def hyper_upper_count(x, n, N, conf):
    """Exact one-sided upper confidence bound on the number of successes D in a finite population."""
    if n >= N:
        return float(x)
    D = x
    while D < N - (n - x) and hyper_cdf(x, n, N, D + 1) > 1 - conf:
        D += 1
    return float(D)


def recall_bounds(cells):
    """cells: {stratum: {"N": N_h, "n": n_h, "tp": tp_h, "fn": fn_h, "pop_warned": W_h, "pop_unwarned": U_h}}
    (pop_* = frame units of the stratum that the system warns / does not warn; known for every frame unit)."""
    T = sum(c["N"] * c["tp"] / c["n"] for c in cells.values())
    M = {h: c["N"] * c["fn"] / c["n"] for h, c in cells.items()}
    out = {"T_hat": T, "M_hat": dict(M), "recall_point": T / (T + sum(M.values())) if T + sum(M.values()) else None}
    for conf, nm in ((0.95, "R_Z95"), (0.975, "R_Z975")):
        Mz = dict(M)
        det = {}
        for h in ZERO_COUNT_STRATA:
            if h in cells:
                c = cells[h]
                u = cp_upper(c["fn"], c["n"], conf)
                Mz[h] = c["N"] * u
                det[h] = {"fn": c["fn"], "n": c["n"], "N": c["N"], "cp_upper": u, "units_at_upper": Mz[h]}
        out[nm] = {"value": T / (T + sum(Mz.values())), "strata": det}
    Mz = dict(M)
    det = {}
    for h in ZERO_COUNT_STRATA:
        if h in cells:
            c = cells[h]
            Mz[h] = hyper_upper_count(int(round(c["fn"])), c["n"], c["N"], 0.95)
            det[h] = {"fn": c["fn"], "n": c["n"], "N": c["N"], "hyper_upper_units": Mz[h]}
    out["R_Z95_FPC"] = {"value": T / (T + sum(Mz.values())), "strata": det}
    k = sum(int(c["pop_warned"] > 0) + int(c["pop_unwarned"] > 0) for c in cells.values())
    conf = 1 - 0.05 / k
    TL, MU, det = 0.0, 0.0, {}
    for h, c in cells.items():
        d = {}
        if c["pop_warned"] > 0:
            l = cp_lower(c["tp"], c["n"], conf)
            TL += c["N"] * l
            d["tp_lower_units"] = c["N"] * l
        if c["pop_unwarned"] > 0:
            u = cp_upper(c["fn"], c["n"], conf)
            MU += c["N"] * u
            d["fn_upper_units"] = c["N"] * u
        det[h] = d
    out["R_SIM"] = {"value": TL / (TL + MU) if TL + MU else None, "k": k, "conf_each": conf, "T_L": TL, "M_U": MU,
                    "strata": det}
    return out
