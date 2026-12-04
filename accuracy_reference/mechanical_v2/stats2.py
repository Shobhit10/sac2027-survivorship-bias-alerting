"""Statistics helpers for C1 (no SciPy): regularised incomplete beta, beta / t quantiles, Clopper-Pearson with real
counts, Korn-Graubard intervals for design-based proportions."""
from __future__ import annotations

import math

Z975 = 1.959963984540054


def _betacf(a, b, x, itmax=500, eps=3e-16):
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, itmax + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-300 else 1e-300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-300 else 1e-300
        de = d * c
        h *= de
        if abs(de - 1.0) < eps:
            break
    return h


def betainc(a, b, x):
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1 - x) / b


def beta_ppf(q, a, b):
    lo, hi = 0.0, 1.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if betainc(a, b, mid) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def t_cdf(t, df):
    x = df / (df + t * t)
    p = 0.5 * betainc(df / 2, 0.5, x)
    return 1 - p if t > 0 else p


def t_ppf(q, df):
    lo, hi = -1e3, 1e3
    for _ in range(200):
        mid = (lo + hi) / 2
        if t_cdf(mid, df) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def cp(x, n, alpha=0.05):
    """Clopper-Pearson interval with real-valued x, n (x in [0, n])."""
    if n <= 0:
        return (float("nan"), float("nan"))
    x = min(max(x, 0.0), n)
    lo = 0.0 if x <= 0 else beta_ppf(alpha / 2, x, n - x + 1)
    hi = 1.0 if x >= n else beta_ppf(1 - alpha / 2, x + 1, n - x)
    return (lo, hi)


def korn_graubard(p, var, n_dom, df=None, alpha=0.05):
    """Korn & Graubard (1998): CP interval with the effective sample size n* = p(1-p)/var (truncated at the number
    of sampled units in the domain, and set to it when var = 0 or p in {0, 1}), optionally df-adjusted by
    (z/t_df)^2. Returns (lo, hi, n_eff)."""
    if n_dom <= 0 or p != p:
        return (float("nan"), float("nan"), 0.0)
    if var > 0 and 0 < p < 1:
        ne = min(p * (1 - p) / var, float(n_dom))
    else:
        ne = float(n_dom)
    if df is not None and df > 0:
        ne *= (Z975 / t_ppf(1 - alpha / 2, df)) ** 2
    lo, hi = cp(p * ne, ne, alpha)
    return (lo, hi, ne)
