"""Analysis of the long-loss study (LONGLOSS_PROTOCOL.md §8). Imports analysis/analyze_v2c.py READ-ONLY (functions
unchanged); registers L and L' as within-contract loss conditions (manipulation checks of A for L, of A' for L');
adds the protocol's Q3 rule (unplanned restart of a target pod in the window -> quarantine).

python -B analysis/longloss_analysis.py results/raw_ll_ss2 results/raw_ll_ss3 --out results/longloss
-> results/longloss/{trials.json, longloss_summary.json, LONGLOSS_TABLES.md}
"""
import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import analyze_v2c as av  # noqa: E402  (read-only)

av.LOSS_CONDS.update({"L", "Lp"})
av.CONTRACT.update({"L": "within", "Lp": "within"})
_manip = av.manipulation


def manipulation(d, meta, app, ticks, fault_on, fault_off, loss_on, loss_off, cond, probes, D):
    return _manip(d, meta, app, ticks, fault_on, fault_off, loss_on, loss_off, {"L": "A", "Lp": "Ap"}.get(cond, cond),
                  probes, D)


av.manipulation = manipulation
RULES = ["v2c_latch", "v2c_hold", "L_latch", "L_hold", "src", "B_lot1h", "B_availhold", "B_cstar", "plain", "H2gate",
         "kff5m"] + [f"kff{k}s_sim" for k in av.KFF_GRID]
GUARDS = ["v2c_latch", "v2c_hold", "L_latch", "L_hold", "src"]
H1_WIN = (55 * 60, 66 * 60)


def f0(x, nd=0):
    return "-" if x is None else f"{x:.{nd}f}"


def load(dirs):
    trials = []
    for rd in dirs:
        td = os.path.join(rd, "trials")
        if not os.path.isdir(td):
            continue
        for x in sorted(os.listdir(td)):
            d = os.path.join(td, x)
            if not os.path.exists(os.path.join(d, "meta.json")) or not os.path.exists(os.path.join(d, "prom_records.json")):
                continue
            meta = av.jload(os.path.join(d, "meta.json"))
            try:
                t = av.analyze_trial(d, "sock-shop")
            except Exception as e:
                t = {"id": x, "app": "sock-shop", "error": repr(e), "status": meta.get("status"), "cond": meta.get("cond")}
            t["instance"] = meta.get("instance")
            t["quarantine"] = av.quarantine(t)
            if meta.get("unexpected_restarts"):
                t["quarantine"].append("unexpected_restart(Q3)")
            if not t.get("error"):
                for r in RULES:
                    x_ = t["rules"][r]
                    rel = [z for z in x_["releases"] if t["loss_on"] and z["t"] >= t["loss_on"]]
                    fr = [z for z in rel if z["cls"] == "false"]
                    x_["first_release_from_loss_on_s"] = (rel[0]["t"] - t["loss_on"]) if rel else None
                    x_["first_false_release_from_loss_on_s"] = (fr[0]["t"] - t["loss_on"]) if fr else None
                    x_["first_fault_active_release_from_loss_on_s"] = next(
                        (z["t"] - t["loss_on"] for z in rel if z["fault_active"] is True), None)
            trials.append(t)
    return trials


def table_rows(ts, rule):
    use = [t for t in ts if not t["rules"][rule].get("carry_over")]
    ar = [t for t in use if t["rules"][rule]["at_risk"]]
    ev = [t for t in ar if t["rules"][rule]["FR"] is not None]
    k = sum(t["rules"][rule]["FR"] for t in ev)
    kgt = sum(t["rules"][rule]["FR_gt"] or 0 for t in ar)
    rel = [t["rules"][rule]["first_fault_active_release_from_loss_on_s"] for t in ar
           if t["rules"][rule]["first_fault_active_release_from_loss_on_s"] is not None]
    dl = [t["rules"][rule]["release_delay_s"] for t in use if t["rules"][rule]["release_delay_s"] is not None
          and t["rules"][rule]["release_delay_s"] >= 0]
    st = [t["rules"][rule]["stuck"] for t in use if t["rules"][rule]["stuck"] is not None]
    return {"rule": rule, "n_trials": len(ts), "carry_over_excluded": len(ts) - len(use), "at_risk": len(ar),
            "FR_k": k, "FR_n": len(ev), "cp95": av.cp(k, len(ev)), "one_sided_upper95": av.one_sided_upper(k, len(ev)),
            "FRgt_k": kgt, "FRgt_n": len(ar),
            "fault_active_release_from_loss_on_s": sorted(rel),
            "release_delay_median_s": statistics.median(dl) if dl else None, "release_delay_max_s": max(dl) if dl else None,
            "stuck_k": sum(1 for s in st if s), "stuck_n": len(st)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    kstar = json.load(open(os.path.join(os.path.dirname(HERE), "C8_FREEZE.json")))["kff_star_s"]
    trials = load(a.dirs)
    json.dump(trials, open(os.path.join(a.out, "trials.json"), "w"), indent=1, default=str)
    valid = [t for t in trials if not t.get("error") and not t["quarantine"]]
    summ = {"kff_star_s": kstar, "n_trials": len(trials), "n_valid": len(valid),
            "quarantined": {t["id"]: t["quarantine"] for t in trials if t["quarantine"]},
            "by_cond": {}, "by_instance": {}, "mcnemar": [], "H1": None}
    L = [f"# LONGLOSS_TABLES (generated by analysis/longloss_analysis.py; LONGLOSS_PROTOCOL.md §8)", "",
         f"Trials analysed: {len(trials)}; valid: {len(valid)}; quarantined: "
         f"{', '.join(f'{k} ({', '.join(v)})' for k, v in summ['quarantined'].items()) or 'none'}.", ""]
    L += ["## Trials", "", "| trial | inst | cond | pair | status | fault_ok | loss_ok | serving_ok | missed iter | "
          "loss min | quarantine |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in trials:
        m = t.get("manip", {})
        lm = ((t["loss_off"] - t["loss_on"]) / 60) if t.get("loss_on") and t.get("loss_off") else None
        L.append(f"| {t['id']} | {t.get('instance')} | {t.get('cond')} | {t.get('pair')} | {t.get('status')} | "
                 f"{m.get('fault_ok')} | {m.get('loss_ok')} | {m.get('serving_ok')} | {m.get('missed_iterations')} | "
                 f"{f0(lm, 1)} | {', '.join(t['quarantine']) or '-'} |")
    for cond in ("L", "Lp"):
        ts = [t for t in valid if t["cond"] == cond]
        if not ts:
            continue
        rows = [table_rows(ts, r) for r in RULES]
        summ["by_cond"][cond] = rows
        L += ["", f"## Condition {cond} (valid n = {len(ts)}; within contract)", "",
              "| rule | at-risk | FR k/n | 95 % CI | one-sided upper | FR (inj. truth) | fault-active release, s after loss onset | "
              "release delay after T_rec s median [max] | stuck | carry-over excl. |", "|---|---|---|---|---|---|---|---|---|---|"]
        for z in rows:
            L.append(f"| {z['rule']} | {z['at_risk']} | {z['FR_k']}/{z['FR_n']} | [{z['cp95'][0]}, {z['cp95'][1]}] | "
                     f"{z['one_sided_upper95']} | {z['FRgt_k']}/{z['FRgt_n']} | "
                     f"{', '.join(f0(x) for x in z['fault_active_release_from_loss_on_s']) or '-'} | "
                     f"{f0(z['release_delay_median_s'])} [{f0(z['release_delay_max_s'])}] | {z['stuck_k']}/{z['stuck_n']} | "
                     f"{z['carry_over_excluded']} |")
        # paired exact McNemar: v2c latch vs B-lot1h and vs kff* (Holm over the two)
        res = []
        for cmp_ in ("B_lot1h", f"kff{kstar}s_sim"):
            pairs = [t for t in ts if t["rules"]["v2c_latch"]["at_risk"] and t["rules"][cmp_]["at_risk"]
                     and not t["rules"]["v2c_latch"].get("carry_over") and not t["rules"][cmp_].get("carry_over")
                     and t["rules"]["v2c_latch"]["FR"] is not None and t["rules"][cmp_]["FR"] is not None]
            b = sum(1 for t in pairs if t["rules"][cmp_]["FR"] == 1 and t["rules"]["v2c_latch"]["FR"] == 0)
            c = sum(1 for t in pairs if t["rules"][cmp_]["FR"] == 0 and t["rules"]["v2c_latch"]["FR"] == 1)
            res.append({"cond": cond, "comparator": cmp_, "n_pairs": len(pairs), "b_cmp_only": b, "c_v2c_only": c,
                        "p_exact": av.mcnemar_exact(b, c)})
        for r, ph in zip(res, av.holm([r["p_exact"] for r in res])):
            r["p_holm"] = ph
        summ["mcnemar"] += res
        L += ["", "Paired exact McNemar, v2c latch vs comparator (Holm over the two comparators):", "",
              "| comparator | pairs | comparator-only FR | v2c-only FR | p exact | p Holm |", "|---|---|---|---|---|---|"]
        for r in res:
            L.append(f"| {r['comparator']} | {r['n_pairs']} | {r['b_cmp_only']} | {r['c_v2c_only']} | {r['p_exact']:.4g} | "
                     f"{r['p_holm']:.4g} |")
        # by instance
        L += ["", f"By instance ({cond}):", "", "| instance | n valid | v2c latch FR | B-lot1h FR | B-lot1h fault-active release s "
              "after loss onset | plain FR | kff* FR |", "|---|---|---|---|---|---|---|"]
        for inst in sorted({t["instance"] for t in ts}):
            ti = [t for t in ts if t["instance"] == inst]
            zz = {r: table_rows(ti, r) for r in ("v2c_latch", "B_lot1h", "plain", f"kff{kstar}s_sim")}
            summ["by_instance"].setdefault(cond, {})[inst] = zz
            L.append(f"| {inst} | {len(ti)} | {zz['v2c_latch']['FR_k']}/{zz['v2c_latch']['FR_n']} | "
                     f"{zz['B_lot1h']['FR_k']}/{zz['B_lot1h']['FR_n']} | "
                     f"{', '.join(f0(x) for x in zz['B_lot1h']['fault_active_release_from_loss_on_s']) or '-'} | "
                     f"{zz['plain']['FR_k']}/{zz['plain']['FR_n']} | {zz[f'kff{kstar}s_sim']['FR_k']}/{zz[f'kff{kstar}s_sim']['FR_n']} |")
        if cond == "L":
            b = next(z for z in rows if z["rule"] == "B_lot1h")
            inwin = [x for x in b["fault_active_release_from_loss_on_s"] if H1_WIN[0] <= x <= H1_WIN[1]]
            if b["FR_n"] == 0:
                verdict = "not evaluable (no at-risk valid trial)"
            elif b["FR_k"] == b["FR_n"] and len(inwin) == b["FR_n"]:
                verdict = "supported"
            elif b["FR_k"] >= 1:
                verdict = "partially supported"
            else:
                verdict = "not supported"
            g = {r: next(z for z in rows if z["rule"] == r) for r in GUARDS}
            summ["H1"] = {"B_lot1h": b, "in_window": len(inwin), "window_s": H1_WIN, "verdict": verdict}
            summ["H2"] = {r: {"FR_k": z["FR_k"], "FR_n": z["FR_n"], "one_sided_upper95": z["one_sided_upper95"],
                              "verdict": ("supported" if z["FR_n"] and z["FR_k"] == 0 else
                                          ("refuted" if z["FR_k"] else "not evaluable"))} for r, z in g.items()}
            L += ["", f"**LL-H1:** B-lot1h FR {b['FR_k']}/{b['FR_n']}; fault-active releases in the predicted window "
                  f"[{H1_WIN[0] // 60}, {H1_WIN[1] // 60}] min after loss onset: {len(inwin)}/{b['FR_n']} → **{verdict}**.",
                  "", "**LL-H2:** " + "; ".join(f"{r} {v['FR_k']}/{v['FR_n']} ({v['verdict']}, one-sided upper "
                                               f"{v['one_sided_upper95']})" for r, v in summ["H2"].items()) + "."]
    json.dump(summ, open(os.path.join(a.out, "longloss_summary.json"), "w"), indent=1, default=str)
    open(os.path.join(a.out, "LONGLOSS_TABLES.md"), "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("\n".join(L[:6]))
    print("H1", summ["H1"] and summ["H1"]["verdict"], "H2", summ.get("H2") and {k: v["verdict"] for k, v in summ["H2"].items()})


if __name__ == "__main__":
    main()
