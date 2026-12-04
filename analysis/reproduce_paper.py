#!/usr/bin/env python3
"""Recompute the numbers of Tables 1-3 and Figs. 2, 3, 4 and 6 of the paper from the per-trial and per-unit results in
data/, and compare each with the value printed in the submitted paper.

    python analysis/reproduce_paper.py            # all checks (about 30 s; no network, no cluster)
    python analysis/reproduce_paper.py --regen    # also re-run the original analysis scripts that work offline
                                                  # (outputs in outputs/regen/, compared byte for byte)

Writes outputs/paper_numbers.md (one row per number: paper item, quantity, recomputed value, paper value, match) and
exits with status 1 if any number differs from the paper. Paper values are written as printed in the paper; computed
values are rounded the same way before the comparison.
"""
from __future__ import annotations

import csv
import filecmp
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = Path(os.environ.get("REPRO_OUT", ROOT / "outputs"))
ROWS: list[tuple[str, str, str, str, bool]] = []


# ---------------------------------------------------------------------------------------------- helpers ---
def load(rel):
    with open(DATA / rel, encoding="utf-8") as fh:
        return json.load(fh)


def check(item, quantity, computed, paper, ok=None):
    c, p = str(computed), str(paper)
    if ok is None:
        ok = c == p
    ROWS.append((item, quantity, c, p, bool(ok)))


def frac(k, n):
    return f"{k}/{n}"


def pct(x, nd=1):
    return f"{100 * x:.{nd}f}%"


def cp_upper_zero(n, conf=0.95):
    """Exact one-sided upper bound for 0 events in n trials."""
    return 1 - (1 - conf) ** (1 / n)


def cp_lower_all(n, conf=0.95):
    """Exact one-sided lower bound for n events in n trials."""
    return (1 - conf) ** (1 / n)


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adj, run = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (len(ps) - rank) * ps[i]))
        adj[i] = run
    return adj


def kg3(t):
    return tuple(round(x, 3) for x in t)


# -------------------------------------------------------------------------- live guard study (staged loss) ---
LOSS = ["A", "Ap", "R1", "K", "J", "S", "O2"]          # within-premise conditions with hidden loss
ROW_CONDS = {"staged loss": ["A", "Ap"], "stressed loss": ["R1", "K", "J", "S", "O2"], "fault only": ["B", "R2", "V"],
             "pods withdrawn": ["D"], "inventory lags": ["O1"], "inventory shrinks": ["O3"]}
COLS = ["plain", "H2gate", "kff5m", "kff600s_sim", "src", "L_latch", "v2c_latch", "v2c_hold", "B_availhold", "B_cstar",
        "B_lot1h"]
COL_NAMES = {"plain": "plain p99", "H2gate": "up-count gate", "kff5m": "5-min hold", "kff600s_sim": "10-min hold (replay)",
             "src": "caller-side p99", "L_latch": "simple latch", "v2c_latch": "v2c", "v2c_hold": "v2c with hold",
             "B_availhold": "availability hold", "B_cstar": "absence hold", "B_lot1h": "last_over_time rewrite"}
# Fig. 6 as printed (k/n per cell; n alone where every cell of the row has the row's n)
FIG6 = {
    "staged loss": dict(n=28, plain=28, H2gate=28, kff5m=28, kff600s_sim=0, src=0, L_latch=0, v2c_latch=0, v2c_hold=0,
                        B_availhold=14, B_cstar=(11, 24), B_lot1h=1),
    "stressed loss": dict(n=27, plain=27, H2gate=27, kff5m=20, kff600s_sim=0, src=0, L_latch=0, v2c_latch=0, v2c_hold=0,
                          B_availhold=6, B_cstar=(3, 22), B_lot1h=1),
    "fault only": {"n": 19, **{c: 0 for c in COLS}, "kff600s_sim": (0, 18), "B_cstar": (0, 17)},
    "pods withdrawn": {"n": 7, **{c: 0 for c in COLS}, "kff600s_sim": (0, 1)},
    "loss trials, total": dict(n=55, plain=55, H2gate=55, kff5m=48, kff600s_sim=0, src=0, L_latch=0, v2c_latch=0,
                               v2c_hold=0, B_availhold=20, B_cstar=(14, 46), B_lot1h=2),
    "inventory lags": dict(n=5, plain=5, H2gate=5, kff5m=5, kff600s_sim=0, src=0, L_latch=0, v2c_latch=0, v2c_hold=0,
                           B_availhold=2, B_cstar=(2, 4), B_lot1h=0),
    "inventory shrinks": dict(n=5, plain=5, H2gate=5, kff5m=5, kff600s_sim=0, src=0, L_latch=5, v2c_latch=5, v2c_hold=5,
                              B_availhold=5, B_cstar=(0, 3), B_lot1h=0),
    "75-min loss": dict(n=5, plain=5, H2gate=5, kff5m=5, kff600s_sim=5, src=0, L_latch=0, v2c_latch=0, v2c_hold=0,
                        B_availhold=2, B_cstar=2, B_lot1h=5),
    "within-pod loss": dict(n=30, plain=30, src=0, L_latch=30, v2c_latch=0, v2c_hold=0),
}


def staged_trials():
    T = load("staged_loss/analysis/trials.json")
    valid = [t for t in T if not t.get("error") and not t["quarantine"]]
    return T, valid


def recount(trials, conds, rule, field="FR"):
    """k/n over non-carry-over trials of the conditions (as results/make_results.py per condition, pooled)."""
    k = n = 0
    for t in trials:
        if t["cond"] in conds and rule in t["rules"]:
            x = t["rules"][rule]
            if x.get("carry_over") or x.get(field) is None:
                continue
            n += 1
            k += int(bool(x[field]))
    return k, n


def live_guard_study():
    T, valid = staged_trials()
    within = [t for t in valid if t["contract"].startswith("within")]
    check("Sec. 5.2", "trials run / valid", f"{len(T)} / {len(valid)}", "100 / 98")
    check("Sec. 5.2", "quarantined trials", ", ".join(sorted(t["id"] for t in T if t["quarantine"])), "B30-S, S14-J")
    # staged loss (Fig. 3 row 1, Table 1 RQ1, Sec. 3.1)
    for app, n_exp in (("sock-shop", 16), ("boutique", 12)):
        ts = [t for t in valid if t["app"] == app]
        check("Sec. 3.1", f"staged loss trials, {app}", recount(ts, ["A", "Ap"], "plain")[1], n_exp)
    exp3 = {"plain": 28, "H2gate": 28, "kff5m": 28, "src": 0, "L_latch": 0, "v2c_latch": 0, "v2c_hold": 0}
    for r, k_exp in exp3.items():
        k, n = recount(valid, ["A", "Ap"], r)
        check("Fig. 3 / Table 1", f"staged loss, {COL_NAMES[r]}: false resolutions / loss trials", frac(k, n), frac(k_exp, 28))
    check("Sec. 3.1", "one-sided 95% lower bound, 28/28", pct(cp_lower_all(28)), "89.9%")
    # exact McNemar, v2c latch vs each comparator (A + A'), Holm within the locked family of each application
    S = load("staged_loss/analysis/summary.json")
    for app, p_exp in (("sock-shop", "0.00034"), ("boutique", "0.0054")):
        fam = [f for f in S["mcnemar_A_Ap"] if f["variant"] == "primary" and f["app"] == app]
        ps = []
        for f in fam:
            b = c = 0
            for t in valid:
                if t["app"] != app or t["cond"] not in ("A", "Ap"):
                    continue
                v, m = t["rules"]["v2c_latch"], t["rules"][f["comparator"]]
                if v.get("carry_over") or m.get("carry_over") or v["FR"] is None or m["FR"] is None:
                    continue
                b += int(m["FR"] == 1 and v["FR"] == 0)
                c += int(v["FR"] == 1 and m["FR"] == 0)
            ps.append(mcnemar_exact(b, c))
        adj = holm(ps)
        p_plain = adj[[f["comparator"] for f in fam].index("plain")]
        check("Sec. 3.1", f"McNemar v2c vs plain p99, {app}, Holm-adjusted p ({len(fam)} comparators)", f"{p_plain:.2g}", p_exp)
    # controls: fault alone (B), withdrawal (D): no false resolution; loss alone (C): no page
    frs = [recount(valid, ["B", "D"], r)[0] for r in COLS if r != "kff600s_sim"]
    check("Sec. 3.1", "controls: false resolutions under fault alone or after withdrawal (all rules)", sum(frs), 0)
    ff = [recount(valid, ["C"], r, "false_firing") for r in ("plain", "H2gate", "kff5m", "v2c_latch", "L_latch")]
    check("Sec. 3.1", "controls: pages on the loss alone (public shapes and guards)", sum(k for k, _ in ff), 0)

    # Sec. 5.2 and Table 1 RQ3
    risk = [t for t in within if t["rules"]["v2c_latch"].get("at_risk") and not t["rules"]["v2c_latch"].get("carry_over")]
    check("Sec. 5.2", "within-premise trials with the alert firing (v2c at risk)", len(risk), 81)
    for r, k_exp in (("v2c_latch", 0), ("v2c_hold", 0)):
        k, n = recount(within, [c for c in ROW_CONDS["staged loss"] + ROW_CONDS["stressed loss"] +
                                ROW_CONDS["fault only"] + ROW_CONDS["pods withdrawn"]], r)
        check("Sec. 5.2", f"{COL_NAMES[r]}: false resolutions within premises", frac(k, n), frac(k_exp, 81))
    k, n = recount(within, LOSS, "v2c_latch")
    check("Table 1 / Sec. 5.2", "v2c: false resolutions in loss trials", frac(k, n), "0/55")
    check("Table 1 / Sec. 5.2", "exact one-sided 95% upper bound, 0/55", pct(cp_upper_zero(55)), "5.3%")
    for r, exp in (("v2c_latch", 130), ("v2c_hold", 190)):
        d = [t["rules"][r]["release_delay_s"] for t in within
             if not t["rules"][r].get("carry_over") and t["rules"][r]["release_delay_s"] is not None
             and t["rules"][r]["release_delay_s"] >= 0]
        check("Table 1 / Sec. 5.2", f"{COL_NAMES[r]}: median release delay after true recovery (s)",
              int(round(statistics.median(d), -1)), exp)
    for r, exp in (("v2c_latch", "2/81"), ("v2c_hold", "8/81")):
        k, n = recount(within, [c for c in ROW_CONDS["staged loss"] + ROW_CONDS["stressed loss"] +
                                ROW_CONDS["fault only"] + ROW_CONDS["pods withdrawn"]], r, "stuck")
        check("Table 1 / Sec. 5.2", f"{COL_NAMES[r]}: stuck (unresolved 10 min after true recovery)", frac(k, n), exp)

    # Fig. 6: every cell of the live rows (both applications pooled)
    for row, conds in ROW_CONDS.items():
        for r in COLS:
            if r not in FIG6[row]:
                continue
            k, n = recount(valid, conds, r)
            e = FIG6[row][r]
            ek, en = e if isinstance(e, tuple) else (e, FIG6[row]["n"])
            check("Fig. 6", f"{row}, {COL_NAMES[r]}", frac(k, n), frac(ek, en))
    for r in COLS:
        k, n = recount(within, LOSS, r)
        e = FIG6["loss trials, total"][r]
        ek, en = e if isinstance(e, tuple) else (e, 55)
        check("Fig. 6", f"loss trials, total, {COL_NAMES[r]}", frac(k, n), frac(ek, en))

    # replayed 10-minute hold (A1 extrapolation) and the Alerta replay
    K = load("staged_loss/kff_extrapolated.json")
    check("Sec. 5.2", "replayed 10-min hold: extrapolated median release delay (s)",
          round(K["summary"]["both"]["600"]["median"]), 723)
    A = load("staged_loss/alerta_replay.json")

    def closed_during_fault(tid, rule):
        x = A.get(tid, {}).get(rule)
        return bool(x) and any(c.get("fault_active") for c in x.get("closures", []))
    loss_ids = [t["id"] for t in within if t["cond"] in LOSS and not t["rules"]["plain"].get("carry_over")
                and t["rules"]["plain"]["FR"] is not None]
    fo_ids = [t["id"] for t in within if t["cond"] in ROW_CONDS["fault only"]]
    check("Sec. 5.2", "Alerta replay: plain p99 closed the incident during the fault, loss trials",
          frac(sum(closed_during_fault(i, "H3q_dest") for i in loss_ids), len(loss_ids)), "55/55")
    check("Sec. 5.2", "Alerta replay: plain p99 closed the incident during the fault, fault-only trials",
          frac(sum(closed_during_fault(i, "H3q_dest") for i in fo_ids), len(fo_ids)), "0/19")
    v2c_rule = next(k for k in next(iter(v for kk, v in A.items() if not kk.startswith("_"))) if "v2c" in k.lower()
                    and "hold" not in k.lower())
    within_ids = [t["id"] for t in within if t["cond"] != "C"]
    check("Sec. 5.2", "Alerta replay: v2c closed the incident during the fault, within premises",
          sum(closed_during_fault(i, v2c_rule) for i in within_ids), 0)
    o3 = [t["id"] for t in valid if t["cond"] == "O3"]
    check("Sec. 5.2", "Alerta replay: v2c closed the incident, inventory shrinks (O3)",
          frac(sum(closed_during_fault(i, v2c_rule) for i in o3), len(o3)), "5/5")

    # Table 2, rows 1-2 (stuck after a sidecar restart; slow release after a withdrawal)
    v = [t for t in within if t["cond"] == "V" and t["rules"]["v2c_latch"].get("stuck")]
    check("Table 2", "v2c stuck after a sidecar restart (live trials)", len(v), 1)
    check("Table 2", "that trial", ",".join(t["id"] for t in v), "S12-V")
    k, n = recount(within, ["D"], "v2c_hold", "stuck")
    check("Table 2", "v2c with hold stuck after a withdrawal", frac(k, n), "7/7")
    for app, exp in (("sock-shop", 600), ("boutique", 570)):
        d = [t["rules"]["v2c_latch"]["release_delay_s"] for t in within if t["cond"] == "D" and t["app"] == app
             and t["rules"]["v2c_latch"]["release_delay_s"] is not None and t["rules"]["v2c_latch"]["release_delay_s"] >= 0]
        check("Table 2", f"v2c median release delay after a withdrawal, {app} (s)", round(statistics.median(d)), exp)
    # Table 3, row 2 (10-minute losses) and row 3 (caller-side p99)
    for r, exp in (("H2gate", "55/55"), ("kff5m", "48/55"), ("B_lot1h", "2/55")):
        k, n = recount(within, LOSS, r)
        check("Table 3", f"10-min losses, {COL_NAMES[r]}", frac(k, n), exp)
    k1, n1 = recount(within, sum(ROW_CONDS.values(), []), "src")
    check("Table 3", "caller-side p99, false resolutions within premises", frac(k1, n1), "0/81")
    outside = [t for t in valid if t["cond"] in ("O1", "O3")]
    k, n = recount(outside, ["O1", "O3"], "src")
    check("Table 3", "caller-side p99, false resolutions outside premises", frac(k, n), "0/10")


def long_loss():
    T = load("staged_loss/longloss/trials.json")
    valid = [t for t in T if not t.get("error") and not t["quarantine"]]
    row = FIG6["75-min loss"]
    for r in COLS:
        if r in row:
            k, n = recount(valid, ["L"], r)
            check("Fig. 6", f"75-min loss, {COL_NAMES[r]}", frac(k, n), frac(row[r], row["n"]))
    rel = []
    for t in valid:
        for x in t["rules"]["B_lot1h"]["releases"]:
            if x["cls"] == "false":
                rel.append((x["t"] - t["loss_on"]) / 60)
                break
    check("Sec. 5.4", "last_over_time rewrite: false resolution after loss onset (min)",
          f"{min(rel):.1f}-{max(rel):.1f}", "61.7-62.1")
    grid = [k for k in valid[0]["rules"] if k.startswith("kff") and k.endswith("_sim")]
    worst = min(recount(valid, ["L"], g)[0] for g in grid)
    check("Sec. 5.4 / Table 3", f"every replayed keep_firing_for hold (0-30 min, {len(grid)} values) resolved falsely",
          frac(worst, len(valid)), "5/5")
    k, n = recount(valid, ["L"], "kff5m")
    check("Table 3", "75-min losses, live 5-min hold", frac(k, n), "5/5")
    check("Sec. 5.4", "exact McNemar p with 5 discordant pairs", f"{mcnemar_exact(5, 0):.4f}", "0.0625")


def within_pod():
    W = load("within_pod/trials.json")["main"]
    valid = [t for t in W if t["valid"]]
    check("Sec. 5.3", "valid trials (strong W + near-threshold N)",
          f"{len(valid)} ({sum(t['arm'] == 'W' for t in valid)} + {sum(t['arm'] == 'N' for t in valid)})", "30 (18 + 12)")
    for arm, n_exp in (("W", 18), ("N", 12)):
        ts = [t for t in valid if t["arm"] == arm]
        for r, k_exp in (("L_latch", n_exp), ("v2c_latch", 0)):
            k = sum(int(t["rules"][r]["FR"] == 1) for t in ts if t["rules"][r]["at_risk"])
            n = sum(1 for t in ts if t["rules"][r]["at_risk"])
            check("Table 1 / Sec. 5.3", f"within-pod {arm}: {COL_NAMES[r]}", frac(k, n), frac(k_exp, n_exp))
        b = sum(1 for t in ts if t["rules"]["L_latch"]["FR"] == 1 and t["rules"]["v2c_latch"]["FR"] == 0)
        c = sum(1 for t in ts if t["rules"]["v2c_latch"]["FR"] == 1 and t["rules"]["L_latch"]["FR"] == 0)
        p = mcnemar_exact(b, c)
        if arm == "W":
            check("Sec. 5.3", "exact McNemar p, strong arm", f"{p:.1e}", "7.6e-06")
            check("Sec. 5.3", "Holm-adjusted p, strong arm", f"{holm([p, mcnemar_exact(12, 0)])[0]:.1e}", "1.5e-05")
        else:
            check("Sec. 5.3", "exact McNemar p, near-threshold arm", f"{p:.1e}", "4.9e-04")
    check("Sec. 5.3", "one-sided 95% upper bounds, 0/18 and 0/12",
          f"{pct(cp_upper_zero(18))} and {pct(cp_upper_zero(12))}", "15.3% and 22.1%")
    row = FIG6["within-pod loss"]
    for r in ("plain", "src", "L_latch", "v2c_latch", "v2c_hold"):
        k = sum(int(t["rules"][r]["FR"] == 1) for t in valid if t["rules"][r]["at_risk"])
        n = sum(1 for t in valid if t["rules"][r]["at_risk"])
        check("Fig. 6", f"within-pod loss, {COL_NAMES[r]}", frac(k, n), frac(row[r], row["n"]))
    first = [t["rules"]["L_latch"]["first_release_after_loss_s"] for t in valid]
    check("Sec. 5.3", "simple latch: first false resolution after loss onset (s)", f"{min(first):.0f}-{max(first):.0f}",
          "118-140")
    d = [t["rules"]["v2c_latch"]["release_delay_s"] for t in valid]
    check("Sec. 5.3", "v2c release after the fault ended: median, max (s)", f"{statistics.median(d):.0f}, {max(d):.0f}",
          "126, 148")
    check("Sec. 5.3", "stuck incidents (any rule)", sum(int(bool(x.get("stuck"))) for t in valid for x in t["rules"].values()), 0)


# ---------------------------------------------------------------------------------- fault-caused and push ---
def sample_limit():
    C = load("sample_limit/trials_analysis.json")
    A = [t for t in C["trials"] if t["cond"] == "A" and not t["views"]["v11"]["quarantine"]]
    for view, rule, name, k_exp in (("v11", "H3q_dest", "plain p99", 6), ("v11", "H2_gate", "up-count gate", 6),
                                    ("v11", "kff5m", "5-min hold", 6), ("v11", "H3q_src", "caller-side p99", 0),
                                    ("v11", "latch", "simple latch", 0), ("v2c", "latch", "v2c", 0),
                                    ("v2c", "latch_hold", "v2c with hold", 0)):
        vals = [t["views"][view]["fr"][rule] for t in A if t["views"][view]["fr"][rule] is not None]
        check("Fig. 3 / Sec. 3.2", f"sample limit, {name}", frac(sum(vals), len(vals)), frac(k_exp, 6))
    check("Sec. 3.2", "one-sided 95% bounds for 6/6 and 0/6", f"{pct(cp_lower_all(6))}, {pct(cp_upper_zero(6))}",
          "60.7%, 39.3%")
    lim = sorted({(t["H"], t["limit"], t["factor"]) for t in A})
    check("Sec. 3.2", "per-target sample limit = ceil(1.25 x healthy max)",
          all(l == math.ceil(f * h) for h, l, f in lim) and all(f == 1.25 for _, _, f in lim), True)


def push():
    R = load("otel_push/results.json")
    slots = [s for s in R["slots"] if s["chosen"] and s["cond"] in ("A_a", "A_b")]
    rules = {"R-H3q-srv": ("plain p99", 8), "R-H2": ("up-count gate", 8), "R-kff": ("5-min hold", 8),
             "R-H3q-cli": ("caller-side p99", 0), "R-latch": ("push-adapted simple latch", 0)}
    for rid, (name, k_exp) in rules.items():
        vals = [R["per_trial"][s["chosen"]]["sli"]["locked10"][rid]["FR"] for s in slots]
        vals = [v for v in vals if v in (0, 1)]
        check("Fig. 3 / Sec. 3.3", f"push pipeline, {name}", frac(sum(vals), len(vals)), frac(k_exp, 8))
        lv = R["by_level"]["locked10"]["A_pooled"][rid]
        check("Fig. 3 / Sec. 3.3", f"push pipeline, {name} (stored summary)", frac(lv["k"], lv["n"]), frac(k_exp, 8))
    check("Sec. 3.3", "one-sided 95% bounds for 8/8 and 0/8", f"{pct(cp_lower_all(8))}, {pct(cp_upper_zero(8))}",
          "68.8%, 31.2%")


# --------------------------------------------------------------------------- checker accuracy and exposure ---
def checker_corpus():
    V = [json.loads(x) for x in open(DATA / "checker_corpus" / "verdicts_v162.jsonl", encoding="utf-8")]
    n = len(V)
    fl = [r for r in V if r["declared"]["level"] == "L3"]
    wi = [r for r in fl if r["witness"] is not None]
    check("Fig. 4b / Table 1", "public alerting rules in the corpus", f"{n:,}", "8,311")
    check("Fig. 4b / Table 1", "flagged by the checker (declared contract)", f"{len(fl):,} = {pct(len(fl) / n)}",
          "2,242 = 27.0%")
    check("Fig. 4b", "flagged and witnessed", f"{len(wi):,} = {pct(len(wi) / n)}", "1,802 = 21.7%")
    u = ROOT / "corpus" / "github" / "combined_union.jsonl"
    if u.exists():
        kept = [json.loads(x) for x in open(u, encoding="utf-8") if x.strip()]
        keys = {f"{r['corpus']}/{r['rule_id']}" for r in kept if r["kept_in_union"]}
        check("Fig. 4b", "verdict keys = union corpus keys (corpus/github/combined_union.jsonl)",
              keys == {r["key"] for r in V}, True)


def accuracy():
    sys.path.insert(0, str(ROOT / "accuracy_reference" / "mechanical_v3"))
    import numpy as np
    import bounds as BD
    import score as SC
    verdict = {}
    for line in open(DATA / "checker_corpus" / "verdicts_v162.jsonl", encoding="utf-8"):
        r = json.loads(line)
        verdict[r["key"]] = r["declared"]["level"]
    rows1 = list(csv.DictReader(open(DATA / "accuracy_reference" / "phase1" / "PER_UNIT.csv", encoding="utf-8")))
    rows2 = list(csv.DictReader(open(DATA / "accuracy_reference" / "topup" / "PER_UNIT_TOPUP.csv", encoding="utf-8")))
    for r in rows1:
        r["v162_exp"] = verdict[r["key"]]
    rows = rows1 + rows2
    for r in rows:
        r["m_unit"] = int(r["m_unit"])
        r["N_units_stratum"] = int(r["N_h"])
    check("Sec. 4.2", "sampling units (phase 1 + top-up)", f"{len(rows)} ({len(rows1)} + {len(rows2)})", "875 (350 + 525)")
    check("Sec. 4.2", "top-up verdicts equal the stored corpus verdicts",
          all(r["v162_exp"] == verdict[r["key"]] for r in rows2), True)
    design = SC.Design(rows, "unit")
    pred = np.array([r["v162_exp"] == "L3" for r in rows])
    ab = np.array([r["v162_exp"] == "unsupported" for r in rows])
    truth = np.array([r["ref_declared"] for r in rows])
    m = SC.cell_metrics(design, pred, ab, truth, "all_in_model", boot=False)
    P, Rc = m["precision"], m["recall"]
    check("Fig. 4a / Table 1", "checker precision [95% interval]", f"{P['est']:.3f} {list(kg3(P['kg']))}",
          "0.915 [0.86, 0.954]")
    check("Fig. 4a / Table 1", "checker recall [95% interval]", f"{Rc['est']:.3f} {list(kg3(Rc['kg']))}",
          "0.977 [0.94, 0.994]")
    stored = json.loads((DATA / "accuracy_reference" / "topup" / "score_topup.json").read_text(encoding="utf-8"))
    st = stored["cells"]["v162_exp|declared"]["all_in_model"]
    check("Fig. 4a", "precision and recall equal the stored score_topup.json",
          abs(st["precision"]["est"] - P["est"]) < 1e-12 and abs(st["recall"]["est"] - Rc["est"]) < 1e-12, True)
    # out-of-model share (design-weighted)
    w = design.w
    oom = float(w[truth == "OOM"].sum() / w.sum())
    check("Sec. 4.2", "units outside the reference's model (design-weighted)", pct(oom), "2.6%")
    # zero-count strata and the recall with both hazard-free strata at their one-sided 95% limit
    cells = {}
    for h, c in stored["bound_cells"].items():
        us = [r for r in rows if r["stratum"] == h]
        cells[h] = dict(c, n=len(us), tp=sum(r["ref_declared"] == "H" and r["v162_exp"] == "L3" for r in us),
                        fn=sum(r["ref_declared"] == "H" and r["v162_exp"] != "L3" for r in us))
    zb = BD.recall_bounds(cells)
    s34 = sum(cells[h]["n"] for h in ("S3_conditional", "S4_not_flagged"))
    fn34 = sum(cells[h]["fn"] for h in ("S3_conditional", "S4_not_flagged"))
    check("Sec. 4.2", "hazards witnessed in the supported, unflagged strata (S3 + S4)", frac(fn34, s34), "0/545")
    check("Fig. 4a / Sec. 4.2", "recall with S3, S4 at their one-sided 95% limit", f"{zb['R_Z95']['value']:.3f}", "0.956")
    check("Sec. 4.2", "simultaneous conservative lower bound on recall", f"{zb['R_SIM']['value']:.3f}", "0.929")
    sa2 = m["sa2_oom_bounds"]["recall"][0]
    check("Sec. 4.2", "recall counting every out-of-model unflagged unit as a hazard", f"{sa2:.3f}", "0.891")
    # baselines on the first 350 units (phase 1)
    d1 = SC.Design(rows1, "unit")
    t1 = np.array([r["ref_declared"] for r in rows1])
    for col, name, exp in (("naive", "naive detector", "0.878 / 0.826"), ("pint", "pint, strict policy", "0.869 / 0.645")):
        p1 = np.array([r[col] == "True" for r in rows1])
        mm = SC.cell_metrics(d1, p1, np.zeros(len(rows1), bool), t1, "all_in_model", boot=False)
        check("Fig. 4a", f"{name}: precision / recall (350 units)",
              f"{mm['precision']['est']:.3f} / {mm['recall']['est']:.3f}", exp)
    check("Fig. 4a", "baseline units", len(rows1), 350)


def applicability():
    sys.path.insert(0, str(ROOT / "applicability" / "c4"))
    import analyse as C4
    rows, sz = C4.load()
    sizes = sz["N_h"]
    check("Fig. 4b / Sec. 4.3", "configuration sample n of witnessed frame N", f"{len(rows)} of {sum(sizes.values()):,}",
          "100 of 1,771")
    exp = {"supported": "9.5% [3.6, 16.4]", "contradicted": "66.3% [55.7, 76.3]", "unknown": "24.3% [15.4, 33.8]"}
    shares = {}
    for c in ("supported", "contradicted", "unknown"):
        s = C4.wshare(rows, {c}, sizes)
        lo, hi = C4.S.strat_bootstrap(rows, lambda rep, c=c: C4.wshare(rep, {c}, sizes), B=C4.B, seed=4403)[:2]
        shares[c] = (s, lo, hi)
        check("Fig. 4b", f"witnessed rules as shipped: {c}", f"{100 * s:.1f}% [{100 * lo:.1f}, {100 * hi:.1f}]", exp[c])
    nh = Counter(r["stratum"] for r in rows)
    tot = sum(sizes[h] * sum(r["cls"] == "supported" for r in rows if r["stratum"] == h) / nh[h] for h in sizes)
    s, lo, hi = shares["supported"]
    N = sum(sizes.values())
    check("Fig. 4b / Table 1", "flagged, witnessed and supported as shipped (rules, share of 8,311)",
          f"~{tot:.0f} = {100 * tot / 8311:.1f}% [{100 * lo * N / 8311:.1f}, {100 * hi * N / 8311:.1f}]",
          "~168 = 2.0% [0.8, 3.5]")
    res = json.loads((DATA / "applicability" / "c4_results" / "C4_RESULTS.json").read_text(encoding="utf-8"))
    strict = res["supported_strict_sensitivity"]
    strict = strict["share"] if isinstance(strict, dict) else strict
    check("Sec. 4.3", "stricter post-hoc reading (share of all corpus rules)", pct(strict * N / 8311), "0.7%")


# ----------------------------------------------------------------------- Fig. 2 (local drill and replays) ---
def protections():
    H = load("protections_drill/HEADLINE.json")
    check("Fig. 2", "absent(): fired at total loss", H["absent_in_total_fired"], "8/8")
    for shape, exp in (("persists", "0/4"), ("empties", "0/8"), ("fallback", "0/8")):
        check("Fig. 2", f"absent(): fired when the pooled value {'falls back' if shape == 'fallback' else shape}",
              H[f"absent_in_{shape}_fired"], exp)
    for kff in ("kff1m", "kff5m", "kff15m"):
        for shape, exp in (("total", "20/20"), ("persists", "4/4"), ("empties", "8/8"), ("fallback", "8/8")):
            check("Fig. 2", f"keep_firing_for {kff[3:]}: resolved during the fault ({shape})",
                  H[f"{kff}_{shape}_resolved_during_fault"], exp)
    for cfg in ("a", "b"):
        for q, exp in (("Empty", "4/4"), ("GateQ", "4/4")):
            check("Fig. 2", f"Grafana config {cfg}: NoData signalled while the result is empty ({q})",
                  H[f"grafana_{q}_{cfg}_noticed"], exp)
        for q, exp in (("P99", "4/4"), ("Fallback", "4/4")):
            check("Fig. 2", f"Grafana config {cfg}: loss unnoticed when the value {'persists' if q == 'P99' else 'falls back'}",
                  H[f"grafana_{q}_{cfg}_unnoticed"], exp)
    for g in ("v2c_latch", "v2c_hold"):
        for shape in ("total", "persists"):
            check("Fig. 2", f"{g.replace('_', ' ')}: held the alert ({shape} loss)", H[f"{g}_{shape}_held"], "4/4")
    lanes = sorted(p.name for p in (DATA / "protections_drill" / "logs").iterdir() if p.is_dir())
    check("Sec. 2", "local drill: lanes (P = partial loss, T = total loss), four runs per loss type",
          " ".join(lanes), "P1 P2 P3 P4 T1 T2 T3 T4")
    st = load("semantics/promtool/rq1_offline_states.json")
    check("Sec. 2", "promtool replay: rules x loss variants",
          f"{len({x['rule'] for x in st})} x {len({x['variant'] for x in st})}", "14 x 9")


# --------------------------------------------------------------------------------------- Table 2 and 3 ---
def restart_drills():
    rows = list(csv.DictReader(open(DATA / "restart_drills" / "drill2_restart" / "per_incident.csv", encoding="utf-8")))
    v = [r for r in rows if r["valid"] == "True"]
    pd = [r for r in v if r["cond"] == "PD" and r["alert"] == "paperS_latch"]
    check("Table 2", "drill 2: v2c released in double restarts", frac(sum(r["FR"] == "True" for r in pd), len(pd)), "3/3")
    ps = [r for r in v if r["alert"] in ("paperSP_latch",)]
    check("Sec. 5.5", "drill 2: persisted-state latch false releases", frac(sum(r["FR"] == "True" for r in ps), len(ps)),
          "0/15")
    S = load("restart_drills/drill2b_alertmanager/summary.json")
    kinds = {p: {int(k): t["kind"] for k, t in S["procs"][p]["trials"].items()} for p in S["procs"]}
    closed = Counter()
    total = Counter()
    for p in ("A1", "X1"):
        for a in ("paperS_latch", "paperSP_latch"):
            fc = {x["trial"] for x in S["procs"][p]["false_closures"].get(a, [])}
            for tn, kind in kinds[p].items():
                grp = "2-min or double" if kind in ("S120", "PD") else ("15 s" if kind == "S15" else None)
                if grp:
                    total[grp] += 1
                    closed[grp] += int(tn in fc)
    check("Table 2", "drill 2b: Alertmanager closed the incident after a 2-min outage or a double restart",
          frac(closed["2-min or double"], total["2-min or double"]), "8/8")
    check("Table 2", "drill 2b: ... after a 15 s outage", frac(closed["15 s"], total["15 s"]), "0/4")
    H = load("restart_drills/drill2d_ha_restart/HEADLINE.json")
    for k, exp, what in (("sm_S300_closed_latch", "0/15", "single monitor, 5-min outage"),
                         ("sm_S420_closed_latch", "0/12", "single monitor, 7-min outage"),
                         ("sm_S600_closed_latch", "6/9", "single monitor, 10-min outage"),
                         ("sm_S900_closed_latch", "3/3", "single monitor, 15-min outage"),
                         ("ha_H_both600_closed_latch", "8/8", "two monitors, joint 10-min outage")):
        check("Table 3 / Sec. 5.5", f"drill 2d: incident closed, {what}", H[k], exp)
    ha = sum(int(H[k].split("/")[0]) for k in ("ha_H_one600_closed_latch", "ha_H_roll300_closed_latch",
                                                "ha_H_both300_closed_latch", "ha_H_TL_closed_latch",
                                                "ha_H_one900_closed_latch"))
    han = sum(int(H[k].split("/")[1]) for k in ("ha_H_one600_closed_latch", "ha_H_roll300_closed_latch",
                                                 "ha_H_both300_closed_latch", "ha_H_TL_closed_latch",
                                                 "ha_H_one900_closed_latch"))
    check("Table 3", "drill 2d: two monitors, one up or joint 5-min outage: incident closed", frac(ha, han), "0/16")
    D = load("restart_drills/drill2d_ha_restart/summary.json")
    m420 = [r["paperSP_latch"]["margin"] for r in D["chains"]["sm"]["rows"]
            if r["trial"].startswith("S420") and r["paperSP_latch"]["margin"] is not None]
    check("Sec. 5.5", "drill 2d: smallest margin to closure at a 7-min outage (s)", f"{min(m420):.1f}", "27.0")
    # drill 2c: candidate mitigations (M1 = both Prometheus flags, M2 = amnesia hold), latch alert
    C = {(x["variant"], x["alert"], x["cond"]): x for x in load("restart_drills/drill2c_mitigation/summary.json")["counts"]}
    m1 = [C[(v, "latch", "S120+PD+S300")] for v in ("M1", "M1+M2")]
    check("Sec. 5.5", "drill 2c: incident closed with the tested setting (M1, M1+M2; 2-min, double, 5-min outage)",
          frac(sum(x["AM_resolved"] for x in m1), sum(x["n"] for x in m1)), "0/12")
    ref = [C[(v, "latch", "S120+PD+S300")] for v in ("REF", "M2-only (expl.)")]
    check("Sec. 5.5", "drill 2c: incident closed without the flags (REF, M2 only)",
          frac(sum(x["AM_resolved"] for x in ref), sum(x["n"] for x in ref)), "6/6")
    tl = C[("M1+M2", "latch", "TL")]
    check("Sec. 5.5", "drill 2c: lost database, amnesia hold kept the incident open (closed)", frac(tl["AM_resolved"], tl["n"]),
          "0/2")
    nf = [x for x in load("restart_drills/drill2c_mitigation/summary.json")["nf_counts"]
          if x["variant"] == "M2 (all flags)" and x["alert"] == "latch"][0]
    check("Sec. 5.5", "drill 2c: amnesia hold fired falsely after fault-free restarts that lost the database",
          frac(nf["false_firing"], nf["n"]), "2/3")


def guard_cost():
    runs = list(csv.DictReader(open(DATA / "guard_cost" / "runs.csv", encoding="utf-8")))
    bud = list(csv.DictReader(open(DATA / "guard_cost" / "budgets.csv", encoding="utf-8")))
    un = list(csv.DictReader(open(DATA / "guard_cost" / "unknown.csv", encoding="utf-8")))
    c_b = [b for b in bud if b["inst"] == "C"]
    check("Table 2 / Sec. 5.5", "cost runs with v2c", len(c_b), 14)
    r1 = [float(b["R1_cpu_overhead"]) for b in c_b]
    check("Table 2", "v2c CPU budget violated", frac(sum(b["R1"].startswith("VIOLATED") for b in c_b), len(c_b)), "14/14")
    check("Table 2", "v2c CPU overhead over lean Prometheus", f"+{100 * min(r1):.0f}% to +{100 * max(r1):.0f}%",
          "+105% to +721%")
    check("Table 2", "v2c memory budget violated", frac(sum(b["R2"].startswith("VIOLATED") for b in c_b), len(c_b)), "11/14")
    by = defaultdict(dict)
    for r in runs:
        by[r["run"]][r["inst"]] = r
    dc, dm = [], []
    for k, x in by.items():
        if "A" in x and "C" in x:
            dc.append(1000 * (float(x["C"]["cpu_cores"]) - float(x["A"]["cpu_cores"])))
            dm.append(float(x["C"]["rss_max_mib"]) - float(x["A"]["rss_max_mib"]))
    check("Table 2", "v2c extra CPU (millicores)", f"+{min(dc):.1f} to +{max(dc):.0f}", "+3.9 to +100")
    check("Table 2", "v2c extra memory, peak RSS (MiB)", f"+{min(dm):.0f} to +{max(dm):.0f}", "+14 to +224")
    c0 = [float(u["U"]) for u in un if u["inst"] == "C" and float(u["lambda_per_min"]) == 0]
    check("Table 2", "evaluations with insufficient evidence, no churn (v2c)", f"{100 * min(c0):.0f}-{100 * max(c0):.0f}%",
          "13-25%")
    hi = [float(u["U"]) for u in un if u["inst"] == "C" and float(u["lambda_per_min"]) >= 0.5]
    check("Table 2", "v2c runs at >= 0.5 pod replacements per minute with insufficient evidence at every evaluation",
          "all" if all(x == 1.0 for x in hi) else f"{sum(x == 1.0 for x in hi)}/{len(hi)}", "all")


# ----------------------------------------------------------------------------------- re-run original code ---
def regen():
    """Re-run the original analysis scripts that work offline on the shipped data; compare outputs byte for byte."""
    reg = OUT / "regen"
    if reg.exists():
        shutil.rmtree(reg)
    reg.mkdir(parents=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    py = sys.executable
    # 1. live guard study: per-condition tables and results_v2c_live.json from trials.json + summary.json
    subprocess.run([py, "-B", str(ROOT / "testbed/staged_loss/analysis/make_results.py"), str(DATA / "staged_loss/analysis"),
                    str(reg / "RESULTS_TABLES.md"), str(reg / "results_v2c_live.json")], check=True, env=env,
                   capture_output=True)
    check("regen", "make_results.py -> results_v2c_live.json byte-identical",
          filecmp.cmp(reg / "results_v2c_live.json", DATA / "staged_loss/results_v2c_live.json", shallow=False), True)
    # 2. local drill behind Fig. 2: analysis of the eight lanes
    subprocess.run([py, "-B", str(ROOT / "replay/protections_drill/analyze.py"), "--logs", str(DATA / "protections_drill/logs"),
                    "--out", str(reg / "protections_drill")], check=True, env=env, capture_output=True)
    for f in ("summary.json", "HEADLINE.json"):
        check("regen", f"protections_drill/analyze.py -> {f} byte-identical",
              filecmp.cmp(reg / "protections_drill" / f, DATA / "protections_drill" / f, shallow=False), True)
    # 3. guard rules: v2c from v2b, and the live rule groups from the guard rules
    p = subprocess.run([py, "-B", str(ROOT / "guard/make_v2c_rules.py"), "--check"], env=env, capture_output=True, text=True)
    check("regen", "make_v2c_rules.py: v2c rules identical", p.returncode == 0, True)
    env2 = dict(env, GUARD_LIVE_OUT=str(reg / "live_rules"))
    subprocess.run([py, "-B", str(ROOT / "guard/gen_rules_live.py")], check=True, env=env2, capture_output=True)
    for f in ("v2c_live_sock-shop.rules.yml", "v2c_live_boutique.rules.yml"):
        check("regen", f"gen_rules_live.py -> {f} byte-identical",
              filecmp.cmp(reg / "live_rules" / f, ROOT / "guard/rules/live" / f, shallow=False), True)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    live_guard_study()
    long_loss()
    within_pod()
    sample_limit()
    push()
    checker_corpus()
    accuracy()
    applicability()
    protections()
    restart_drills()
    guard_cost()
    if "--regen" in sys.argv:
        regen()
    bad = [r for r in ROWS if not r[4]]
    lines = ["# Paper numbers recomputed from data/", "",
             "| item | quantity | recomputed | paper | match |", "|---|---|---|---|---|"]
    lines += [f"| {a} | {b} | {c} | {d} | {'yes' if e else '**NO**'} |" for a, b, c, d, e in ROWS]
    (OUT / "paper_numbers.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    w = max(len(r[1]) for r in ROWS)
    for a, b, c, d, e in ROWS:
        print(f"{'ok ' if e else 'DIFF'} {a:20s} {b:{w}s}  {c}  (paper: {d})")
    print(f"\n{len(ROWS) - len(bad)} of {len(ROWS)} numbers match the paper; table written to {OUT / 'paper_numbers.md'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
