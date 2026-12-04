"""Render results/TABLES_TOPUP.md from results/score_topup.json (+ score_phase1_harness.json); formatting only.
    python -B render_topup.py"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
STRATA = ("S1_flagged_witnessed", "S2_flagged_unconfirmed", "S3_conditional", "S4_not_flagged", "S5_unsupported")


def f3(x, d=3):
    return "n/a" if x is None or x != x else f"{x:.{d}f}"


def iv(v, d=3):
    return "n/a" if not v or v[0] is None else f"[{f3(v[0], d)}, {f3(v[1], d)}]"


def m(d, key="kg", dd=3):
    return f"{f3(d['est'], dd)} {iv(d.get(key), dd)}"


def cell_rows(sc, title):
    L = [f"### {title}", "", "| cell | scope / analysis | TP | FP | FN | TN | precision [KG] | recall [KG] | "
         "recall strat. boot | recall repo boot | specificity [KG] |", "|---|---|---:|---:|---:|---:|---|---|---|---|---|"]
    for cn, d in sc["cells"].items():
        for scope in ("all_in_model", "system_supported", "all_in_model|rule", "all_in_model|corpus",
                      "all_in_model|SA1b", "all_in_model|SA3", "all_in_model|SA4", "all_in_model|SA5",
                      "all_in_model|SA8_github_only"):
            if scope not in d:
                continue
            a = d[scope]
            c = a["confusion"]
            rb = iv(a["recall"].get("boot_strat")) if "boot_strat" in a["recall"] else ""
            rr = iv(a["recall"].get("boot_repo")) if "boot_repo" in a["recall"] else ""
            L.append(f"| {cn} | {scope} | {c['TP'][1]} | {c['FP'][1]} | {c['FN'][1]} | {c['TN'][1]} | "
                     f"{m(a['precision'])} | {m(a['recall'])} | {rb} | {rr} | {m(a['specificity'])} |")
    return L + [""]


def main():
    import sys
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else RES          # development: another score_topup.json folder
    sc = json.loads((src / "score_topup.json").read_text(encoding="utf-8"))
    p1 = json.loads((RES / "score_phase1_harness.json").read_text(encoding="utf-8"))
    L = ["# TABLES — C1 top-up (rendered from results/score_topup.json; phase 1 from score_phase1_harness.json)", ""]
    L.append(f"Combined units: {sc['n_units']} ({', '.join(f'{k[:2]} {v}' for k, v in sc['n_by_stratum'].items())}); "
             f"top-up {sum(sc['n_topup_by_stratum'].values())} "
             f"({', '.join(f'{k[:2]} {v}' for k, v in sc['n_topup_by_stratum'].items() if v)}).")
    L.append("")
    L += ["## Reference labels by stratum (declared contract)", "",
          "| stratum | combined H | N | OOM | top-up H | N | OOM | phase 1 H | N | OOM |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for h in STRATA:
        c = sc["stratum_rates_combined"].get(h, {})
        t = sc["stratum_rates_topup_only"].get(h, {"H": 0, "N": 0, "OOM": 0})
        q = sc["stratum_rates_phase1"].get(h, {})
        L.append(f"| {h} | {c.get('H')} | {c.get('N')} | {c.get('OOM')} | {t.get('H')} | {t.get('N')} | {t.get('OOM')}"
                 f" | {q.get('H')} | {q.get('N')} | {q.get('OOM')} |")
    L += ["", "## Witnessed-hazard rates (H share of sampled units; CP 95 % two-sided; one-sided upper limits)", "",
          "| stratum | set | n | H | H share | CP 95 % | one-sided 95 % upper | one-sided 97.5 % upper | "
          "H share in-model [CP 95 %] |", "|---|---|---:|---:|---:|---|---:|---:|---|"]
    for tag in ("stratum_rates_topup_only", "stratum_rates_combined"):
        for h in STRATA:
            r = sc[tag].get(h)
            if not r:
                continue
            L.append(f"| {h} | {r['set']} | {r['n']} | {r['H']} | {f3(r['H_share'], 4)} | {iv(r['H_share_cp95'], 4)} | "
                     f"{f3(r['H_share_one_sided_upper_95'], 4)} | {f3(r['H_share_one_sided_upper_97.5'], 4)} | "
                     f"{f3(r['H_share_in_model'], 4)} {iv(r['H_share_in_model_cp95'], 4)} |")
    L += ["", "## Zero-count-aware recall bounds (bounds.py)", "",
          "| quantity | phase 1 | combined |", "|---|---:|---:|"]
    for k in ("recall_point", "R_Z95", "R_Z975", "R_Z95_FPC", "R_SIM"):
        a = p1["zero_count_bounds"][k]
        b = sc["zero_count_bounds"][k]
        a = a["value"] if isinstance(a, dict) else a
        b = b["value"] if isinstance(b, dict) else b
        L.append(f"| {k} | {f3(a, 4)} | {f3(b, 4)} |")
    zb = sc["zero_count_bounds"]
    L.append("")
    L.append(f"Targets: {sc['targets']}. Combined T̂ = {f3(zb['T_hat'], 1)}; M̂ = "
             f"{ {k[:2]: round(v, 2) for k, v in zb['M_hat'].items()} }; R_SIM k = {zb['R_SIM']['k']}, "
             f"each one-sided {f3(zb['R_SIM']['conf_each'], 3)}, T_L = {f3(zb['R_SIM']['T_L'], 1)}, "
             f"M_U = {f3(zb['R_SIM']['M_U'], 1)} ({ {k[:2]: {a: round(b, 1) for a, b in v.items()} for k, v in zb['R_SIM']['strata'].items()} }).")
    for k in ("R_Z95", "R_Z975"):
        L.append(f"{k} strata: " + "; ".join(f"{h[:2]} fn {d['fn']}/{d['n']} upper {f3(d['cp_upper'], 5)} → "
                                              f"{f3(d['units_at_upper'], 1)} units" for h, d in zb[k]["strata"].items()))
    L.append("R_Z95_FPC strata: " + "; ".join(f"{h[:2]} {d['hyper_upper_units']} units" for h, d in
                                                zb["R_Z95_FPC"]["strata"].items()))
    L.append("")
    L += cell_rows(sc, "Combined sample (phase 1 + top-up): cells")
    L += cell_rows(p1, "Phase 1 only (harness = mechanical_v2)")
    L += ["## Shares (unit level, KG; combined)", "", "| quantity | estimate |", "|---|---|"]
    for k, v in sc["shares"].items():
        L.append(f"| {k} | {m(v)} ({v['unweighted'][0]}/{v['unweighted'][1]}) |")
    L.append("")
    (src / "TABLES_TOPUP.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"written {src / 'TABLES_TOPUP.md'} ({len(L)} lines)")


if __name__ == "__main__":
    main()
