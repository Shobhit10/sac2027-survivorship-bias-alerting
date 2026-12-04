"""Shared helpers for the clustered-prevalence analysis (corpus/stats_clustered).

Rule set and levels are taken unchanged from `checker/union_prevalence.py::union_rows()`, i.e. exactly the code that
wrote `corpus/UNION_PREVALENCE_v5.md` (union membership from `corpus/github/combined_union.jsonl`, levels from
`checker/results/*_checker.jsonl`, which are byte-identical to the frozen v1.4 snapshot `results/v14f/` and have zero
classification changes under v1.5, see `checker/results/CHANGES_v14f_v15.md`). Pure standard library (no numpy).
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORPUS = HERE.parent
ROOT = CORPUS.parent
CHECKER = ROOT / "checker"
RULE_FILES = {"pilot": CORPUS / "pilot" / "rules.jsonl",
              "pilot_mixins": CORPUS / "pilot_mixins" / "rules.jsonl",
              "github": CORPUS / "github" / "rules.jsonl"}
REPO_META = CORPUS / "github" / "repo_meta.jsonl"
SOURCES = [("kube-prometheus", "kube-prometheus"), ("awesome-prometheus-alerts", "awesome-prometheus-alerts"),
           ("mixins", "monitoring-mixins-site"), ("github", "github")]
BASE_SEED = 20261013
B = 10_000


def read_jsonl(p):
    with open(p, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]


def import_union_prevalence():
    if str(CHECKER) not in sys.path:
        sys.path.insert(0, str(CHECKER))
    sys.dont_write_bytecode = True
    import union_prevalence  # noqa: E402  (checker/union_prevalence.py, read-only reuse)
    return union_prevalence


def load_rows():
    """Union rows exactly as in UNION_PREVALENCE_v5 plus expression and sub-source fields from the corpus rules."""
    up = import_union_prevalence()
    rows = up.union_rows()
    rules = {}
    for corpus, p in RULE_FILES.items():
        for r in read_jsonl(p):
            rules[(corpus, r["rule_id"])] = r
    meta_stars = {}
    for m in read_jsonl(REPO_META):
        meta_stars[m["full_name"]] = m.get("stars")
    for r in rows:
        src = rules[(r["corpus"], r["rule_id"])]
        r["expr"] = src["expr"]
        r["in_fcore"] = r["level"] != "unsupported"
        r["is_l3"] = r["level"] == "L3"
        if r["source_key"] == "github":
            r["subsource"] = r["repo"]
            r["repo_stars"] = r["stars"] or 0          # as in union_prevalence.render (None -> 0; there are none)
        else:
            if r["source_key"] == "monitoring-mixins-site":
                r["subsource"] = "mixins:" + str(src.get("mixin"))
            elif r["source_key"] == "kube-prometheus":
                r["subsource"] = "kube-prometheus:" + str(src.get("origin_mixin"))
            else:
                r["subsource"] = "awesome:" + str(src.get("group_name"))
            r["repo_stars"] = meta_stars.get(r["repo"])   # None for samber/awesome-prometheus-alerts (not in frame)
    return rows, up


def derive_seed(label: str) -> int:
    return int(hashlib.sha256(f"{BASE_SEED}:{label}".encode()).hexdigest()[:8], 16)


def wilson(k, n, z=1.959963984540054):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (c - h, c + h)


Z975 = 1.959963984540054


def t_quantile_975(df):
    """0.975 quantile of Student t (Cornish-Fisher expansion in 1/df; error < 1e-4 for df >= 5)."""
    if df is None or df <= 0:
        return float("nan")
    if df > 1e7:
        return Z975
    z = Z975
    g1 = (z ** 3 + z) / 4
    g2 = (5 * z ** 5 + 16 * z ** 3 + 3 * z) / 96
    g3 = (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / 384
    g4 = (79 * z ** 9 + 776 * z ** 7 + 1482 * z ** 5 - 1920 * z ** 3 - 945 * z) / 92160
    return z + g1 / df + g2 / df ** 2 + g3 / df ** 3 + g4 / df ** 4


def cluster_totals(rows, key, num, den):
    """[(y_g, x_g)] per cluster: y = sum(num(r)), x = sum(den(r)); clusters = distinct key(r) among `rows`."""
    acc = {}
    for r in rows:
        k = key(r)
        y, x = acc.get(k, (0, 0))
        acc[k] = (y + int(num(r)), x + int(den(r)))
    return [acc[k] for k in sorted(acc, key=str)]


def ratio_cluster_var(cl):
    """Design-based ratio estimator R = sum y / sum x with the with-replacement (cluster-robust, CR1-type)
    linearisation variance V = G/(G-1) * sum (y_g - R x_g)^2 / (sum x)^2."""
    G = len(cl)
    Y = sum(y for y, _ in cl)
    X = sum(x for _, x in cl)
    R = Y / X
    if G < 2:
        return R, float("nan"), G
    s = sum((y - R * x) ** 2 for y, x in cl)
    return R, G / (G - 1) * s / X ** 2, G


def bootstrap_ratio(cl, seed, b=B):
    """Cluster bootstrap: resample the G clusters with replacement b times; replicate = sum y* / sum x*."""
    rng = random.Random(seed)
    G = len(cl)
    ys = [y for y, _ in cl]
    xs = [x for _, x in cl]
    idx = range(G)
    reps = []
    for _ in range(b):
        sel = rng.choices(idx, k=G)
        X = sum(map(xs.__getitem__, sel))
        reps.append(sum(map(ys.__getitem__, sel)) / X if X else float("nan"))
    return reps


def quantile(sorted_xs, q):
    """Linear-interpolation quantile (type 7)."""
    n = len(sorted_xs)
    h = (n - 1) * q
    lo = math.floor(h)
    hi = min(lo + 1, n - 1)
    return sorted_xs[lo] + (h - lo) * (sorted_xs[hi] - sorted_xs[lo])


def boot_summary(reps):
    xs = sorted(x for x in reps if x == x)
    m = sum(xs) / len(xs)
    var = sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
    return {"lo": quantile(xs, 0.025), "hi": quantile(xs, 0.975), "se": math.sqrt(var), "var": var,
            "valid": len(xs)}


def srs_var(p, n):
    return p * (1 - p) / n


def pct(x, d=1):
    return f"{100 * x:.{d}f}%"


def ci(lo, hi, d=1):
    return f"{100 * lo:.{d}f}–{100 * hi:.{d}f}%"
