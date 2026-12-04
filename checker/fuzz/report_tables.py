"""Markdown tables for FUZZ_REPORT.md from results/<campaign>/summary.json and counterexamples/<campaign>/index.json.

    python report_tables.py smoke_v12 main_v13 > results/report_tables.md
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mech  # noqa: E402


def load(name):
    s = json.loads((HERE / "results" / name / "summary.json").read_text(encoding="utf-8"))
    idx = {}
    for tier in ("", "_tierB"):
        p = HERE / "counterexamples" / (name + tier) / "index.json"
        if p.exists():
            idx["B" if tier else "A"] = json.loads(p.read_text(encoding="utf-8"))
    return s, idx


def pct(a, b):
    return f"{100.0 * a / b:.1f}%" if b else "-"


def campaign_table(runs):
    rows = ["| | " + " | ".join(n for n, _ in runs) + " |", "|---|" + "---:|" * len(runs)]

    def row(label, f):
        rows.append(f"| {label} | " + " | ".join(f(s) for _, s in runs) + " |")
    row("checker", lambda s: f"{s['checker']['spec']} ({s['checker']['version']})")
    row("seeds", lambda s: f"{s['seeds'][0]}–{s['seeds'][1]}")
    row("cases", lambda s: f"{s['cases']:,}")
    row("wall time", lambda s: f"{s['wall_s'] / 60:.1f} min")
    row("throughput (6 Python procs × 2 Go workers)", lambda s: f"{s['cases_per_s']:.0f} cases/s")
    row("oracle Go time per case (pass 2, summed over workers)", lambda s: f"{s['oracle_ms_per_case']:.1f} ms")
    row("generator errors", lambda s: str(s["generator_errors"]))
    ex = lambda s: sum(s["excl"].values())  # noqa: E731
    row("excluded (all reasons)", lambda s: f"{ex(s):,} ({pct(ex(s), s['cases'])})")
    for k in ("C3", "engine_error", "dup_key", "oracle_error", "no_post_drain"):
        row(f"  excluded: {k}", lambda s, k=k: f"{s['excl'].get(k, 0):,} ({pct(s['excl'].get(k, 0), s['cases'])})")
    uns = lambda s: sum(v for k, v in s["misc"].items() if k.startswith("unsupported"))  # noqa: E731
    row("checker `unsupported` (outside F for the checker)", lambda s: str(uns(s)))
    row("valid cases with a firing key", lambda s: f"{s['misc'].get('cases_with_firing_key', 0):,}")
    row("cases with a post-drain hazard (L3, or L1 + M-fallback)", lambda s: f"{s['misc'].get('cases_with_hazard', 0):,}")
    row("post-drain resolutions that are not hazards (L2 / L1 / L0)",
        lambda s: " / ".join(str(s["nonhazard"].get(k, 0)) for k in ("L2", "L1", "L0")))
    row("drain-phase-only resolutions (transients)", lambda s: str(s["misc"].get("transients", 0)))
    row("**counterexample cases, tier A**", lambda s: f"**{s['ces_tierA']:,}**")
    row("counterexample cases, tier B (partner-only survival)", lambda s: f"{s['ces_tierB']:,}")
    row("definitional: M-fallback under an aggregation (D78)",
        lambda s: str(s["misc"].get("defdiff_m_fallback_under_aggregation", 0)))
    row("definitional: NaN pre-threshold accepted as M-vanish",
        lambda s: str(s["misc"].get("defdiff_nan_pre_threshold_as_vanish", 0)))
    row("warning (L3) on a case with a firing key but no hazard found (FP statistic)",
        lambda s: f"{s['misc'].get('warn_without_hazard_found', 0):,}")
    return "\n".join(rows)


def coverage_table(runs, top=None):
    names = sorted(set().union(*[set(s["cov_gen"]) for _, s in runs]))
    names = [n for n in names if not n.startswith("template:")] + [n for n in names if n.startswith("template:")]
    hdr = "| construct | " + " | ".join(f"{n}: gen / valid / firing / hazard / CE-A" for n, _ in runs) + " |"
    rows = [hdr, "|---|" + "---|" * len(runs)]
    for c in names:
        cells = []
        for _, s in runs:
            cells.append(" / ".join(f"{s[k].get(c, 0):,}" for k in ("cov_gen", "cov_valid", "cov_firing",
                                                                      "cov_hazard", "cov_ce")))
        rows.append(f"| `{c}` | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def ce_table(idx, tier="A", mechs=None):
    rows = ["| id | minimised rule (+ recording rules) | loss | checker level, Warn(r) | observed (level, c, m) | "
            "mechanism | promtool |", "|---|---|---|---|---|---|---|"]
    for it in idx["items"]:
        recs = "; ".join(f"`{r['record']}` = `{r['expr']}`" + (f" labels {r['labels']}" if r["labels"] else "")
                         for r in it["recs"])
        rule = f"`{it['expr']}`" + (f"<br>{recs}" if recs else "")
        wp = ", ".join(f"({c},{m})" for c, m in it["warn_pairs"]) or "∅"
        mech_ = (mechs or {}).get(it["name"]) or ",".join(mech.labels(it, tier))
        rows.append(f"| {it['name']} | {rule.replace('|', '&#124;')} | {it['loss']['event']} {','.join(it['loss']['targets'])} | "
                    f"{it['warn_level']}, {wp} | {it['level']}, {it['class']}, {it['m']} | "
                    f"{mech_} | {'pass' if it['promtool_pass'] else 'FAIL'} |")
    return "\n".join(rows)


def main():
    names = sys.argv[1:]
    runs = [(n, load(n)[0]) for n in names]
    print("## Campaigns\n")
    print(campaign_table(runs))
    print("\n## Coverage\n")
    print(coverage_table(runs))
    for n in names:
        _, idx = load(n)
        for tier, d in idx.items():
            mp = HERE / "counterexamples" / (n + ("" if tier == "A" else "_tierB")) / "mechanisms.json"
            mechs = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else None
            print(f"\n## Counterexamples {n} tier {tier}: {d['input_ces']} cases, {d['coarse_groups']} coarse groups, "
                  f"{d['shrunk']} shrunk, {d['distinct']} distinct, promtool pass "
                  f"{sum(i['promtool_pass'] for i in d['items'])}/{len(d['items'])}\n")
            print(ce_table(d, tier, mechs))


if __name__ == "__main__":
    main()
