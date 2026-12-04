"""Render results/TABLES.md from results/score.json (formatting only).  python -B render.py"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
STRATA = ("S1_flagged_witnessed", "S2_flagged_unconfirmed", "S3_conditional", "S4_not_flagged", "S5_unsupported")
NAMES = {"v161_exp": "v1.6.1 declared (exp)", "v161_def": "v1.6.1 original (def)", "v15": "v1.5 (original)",
         "naive": "naive detector", "pint": "strict pint"}


def f3(x):
    return "n/a" if x is None or x != x else f"{x:.3f}"


def ci(d, key="kg"):
    v = d.get(key)
    if not v or v[0] is None:
        return "n/a"
    return f"[{f3(v[0])}, {f3(v[1])}]"


def est(d):
    return f"**{f3(d['est'])}** {ci(d)}" if d and d.get("est") == d.get("est") else "n/a"


def block(ph, title):
    L = [f"## {title}", ""]
    L.append(f"Units: {ph['n_units']} ({', '.join(f'{k[:2]} {v}' for k, v in ph['n_by_stratum'].items())}).")
    L.append("")
    L.append("### Reference labels by stratum (unweighted counts)")
    L.append("")
    L.append("| stratum | declared H | declared N | declared OOM | original H | original N | original OOM |")
    L.append("|---|---:|---:|---:|---:|---:|---:|")
    tot = {r: {x: 0 for x in ("H", "N", "OOM")} for r in ("declared", "original")}
    for h in STRATA:
        d, o = ph["labels_by_stratum"]["declared"][h], ph["labels_by_stratum"]["original"][h]
        for x in ("H", "N", "OOM"):
            tot["declared"][x] += d[x]
            tot["original"][x] += o[x]
        L.append(f"| {h} | {d['H']} | {d['N']} | {d['OOM']} | {o['H']} | {o['N']} | {o['OOM']} |")
    L.append(f"| total | {tot['declared']['H']} | {tot['declared']['N']} | {tot['declared']['OOM']} | "
             f"{tot['original']['H']} | {tot['original']['N']} | {tot['original']['OOM']} |")
    L.append("")
    L.append("### Accuracy (all in-model units; unit-level design weights; N as negative; Korn–Graubard 95 %)")
    L.append("")
    L.append("| system | reference | kind | TP | FP | FN | TN | precision [KG] | strat. boot | repo boot | recall [KG] | "
             "strat. boot | repo boot | specificity [KG] | F1 |")
    L.append("|---|---|---|---:|---:|---:|---:|---|---|---|---|---|---|---|---:|")
    for nm, d in ph["cells"].items():
        s, r = nm.split("|")
        a = d["all_in_model"]
        c = a["confusion"]
        L.append(f"| {NAMES[s]} | {r} | {d['kind']} | {c['TP'][1]} | {c['FP'][1]} | {c['FN'][1]} | {c['TN'][1]} | "
                 f"{est(a['precision'])} | {ci(a['precision'], 'boot_strat')} | {ci(a['precision'], 'boot_repo')} | "
                 f"{est(a['recall'])} | {ci(a['recall'], 'boot_strat')} | {ci(a['recall'], 'boot_repo')} | "
                 f"{est(a['specificity'])} | {f3(a['f1'])} |")
    L.append("")
    L.append("Counts are unweighted sample units; estimates are design-weighted (w = N_h/n_h). Unweighted (enriched) "
             "precision/recall with Clopper–Pearson are in score.json (`unweighted`).")
    L.append("")
    L.append("### Checker-supported in-model units")
    L.append("")
    L.append("| system | reference | TP | FP | FN | TN | precision [KG] | recall [KG] |")
    L.append("|---|---|---:|---:|---:|---:|---|---|")
    for nm, d in ph["cells"].items():
        if "system_supported" not in d:
            continue
        s, r = nm.split("|")
        a = d["system_supported"]
        c = a["confusion"]
        L.append(f"| {NAMES[s]} | {r} | {c['TP'][1]} | {c['FP'][1]} | {c['FN'][1]} | {c['TN'][1]} | "
                 f"{est(a['precision'])} | {est(a['recall'])} |")
    L.append("")
    L.append("### Sensitivity (precision / recall point estimates; all in-model)")
    L.append("")
    L.append("| system | reference | primary | SA1b vacuous/trunc. N unknown | SA1c all N unknown: precision ∈ | "
             "SA2 OOM bounds P / R | SA3 decl. 2,000 worlds | SA4 hidden+C3 only | SA5 W-diff unknown | rule level | "
             "corpus post-strat. | SA8 GitHub only |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")

    def pr(x):
        if x is None:
            return "—"
        return f"{f3(x['precision']['est'])} / {f3(x['recall']['est'])}"
    for nm, d in ph["cells"].items():
        s, r = nm.split("|")
        a = d["all_in_model"]
        b1 = a["precision_bounds_N_unknown"]
        b2 = a["sa2_oom_bounds"]
        L.append(f"| {NAMES[s]} | {r} | {pr(a)} | {pr(d.get('all_in_model|SA1b'))} | [{f3(b1[0])}, {f3(b1[1])}] | "
                 f"[{f3(b2['precision'][0])}, {f3(b2['precision'][1])}] / [{f3(b2['recall'][0])}, {f3(b2['recall'][1])}] | "
                 f"{pr(d.get('all_in_model|SA3'))} | {pr(d.get('all_in_model|SA4'))} | {pr(d.get('all_in_model|SA5'))} | "
                 f"{pr(d.get('all_in_model|rule'))} | {pr(d.get('all_in_model|corpus'))} | "
                 f"{pr(d.get('all_in_model|SA8_github_only'))} |")
    L.append("")
    L.append("### Shares (unit level, design-weighted, Korn–Graubard 95 %)")
    L.append("")
    L.append("| quantity | estimate |")
    L.append("|---|---|")
    for k, v in ph["shares"].items():
        L.append(f"| {k} | {est(v)} (units {v['unweighted'][0]}/{v['unweighted'][1]}) |")
    L.append("")
    return L


def main():
    sc = json.loads((RES / "score.json").read_text(encoding="utf-8"))
    L = ["# TABLES — C1 mechanical_v2 (generated by render.py from results/score.json)", ""]
    L += block(sc["phase1"], "Phase 1 (350 units)")
    if "phase1+2" in sc:
        L += block(sc["phase1+2"], "Phase 1+2")
    (RES / "TABLES.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:60]))


if __name__ == "__main__":
    main()
