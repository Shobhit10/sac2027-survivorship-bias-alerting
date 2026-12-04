"""Supplementary (AMENDMENTS A4): by-instance sensitivity table for the Sock Shop streams SS1/SS2/SS3, plus the
A2/A3 intervention list. Reads analyze_v2c.py's trials.json and each trial's meta.json (instance, ns, pods, nodes) and
the per-trial complete-world catalogue rate. Pools nothing new: the primary analysis stays analyze_v2c.py's.

python analysis/by_instance.py <analysis dir with trials.json> <raw dir> [<raw dir> ...] --out <dir>
"""
import argparse
import json
import os
import statistics as stx

RULES = ["plain", "H2gate", "kff5m", "src", "L_latch", "L_hold", "v2c_latch", "v2c_hold", "B_availhold", "B_cstar",
         "B_lot1h", "kff600s_sim"]
GROUPS = {"loss (A, A', S, J, K, O2)": {"A", "Ap", "S", "J", "K", "O2"}, "recovery w/o loss (B, R2, V)": {"B", "R2", "V"},
          "R1": {"R1"}, "D": {"D"}, "C": {"C"}, "O1": {"O1"}, "O3": {"O3"}}


def instance_of(meta):
    if meta.get("instance"):
        return meta["instance"]
    return "SS1" if meta.get("app") == "sock-shop" else "OB1"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("analysis")
    ap.add_argument("raw", nargs="+")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    trials = json.load(open(os.path.join(a.analysis, "trials.json")))
    meta = {}
    rate = {}
    for rd in a.raw:
        td = os.path.join(rd, "trials")
        if not os.path.isdir(td):
            continue
        for t in os.listdir(td):
            mp = os.path.join(td, t, "meta.json")
            if os.path.exists(mp):
                meta[t] = json.load(open(mp))
                rp = os.path.join(td, t, "shared_dstar_rate_by_pod.json")
                try:
                    res = json.load(open(rp))["data"]["result"]
                    t0 = meta[t]["t0"]
                    vals = [sum(float(v[1]) for v in s["values"] if t0 - 60 <= float(v[0]) <= t0 + 110) /
                            max(1, sum(1 for v in s["values"] if t0 - 60 <= float(v[0]) <= t0 + 110)) for s in res]
                    rate[t] = sum(vals)
                except Exception:
                    rate[t] = None
    rows, lines = [], []
    ss = [t for t in trials if t.get("app") == "sock-shop" and t["id"] in meta]
    for t in ss:
        t["instance"] = instance_of(meta[t["id"]])
    insts = sorted({t["instance"] for t in ss})
    lines.append("# By-instance sensitivity (Sock Shop; supplementary, AMENDMENTS A4)\n")
    lines.append("Valid = not quarantined. FR = false-release trials / at-risk trials (carry-over excluded per rule); "
                 "delay = median [max] release delay after true recovery (s); stuck = no final release within 10 min.\n")
    lines.append("| instance | trials (valid) | median healthy catalogue req/s (complete world, t0-60..t0+110 s) |")
    lines.append("|---|---|---|")
    for i in insts:
        ts = [t for t in ss if t["instance"] == i]
        v = [t for t in ts if not t.get("quarantine")]
        r = [rate[t["id"]] for t in ts if rate.get(t["id"]) is not None]
        lines.append(f"| {i} | {len(ts)} ({len(v)}) | {stx.median(r):.2f} |" if r else f"| {i} | {len(ts)} ({len(v)}) | - |")
    for g, conds in GROUPS.items():
        lines.append(f"\n## {g}\n")
        lines.append("| rule | " + " | ".join(f"{i} FR | {i} delay | {i} stuck" for i in insts) + " |")
        lines.append("|---|" + "---|---|---|" * len(insts))
        for rule in RULES:
            cells = []
            for i in insts:
                ts = [t for t in ss if t["instance"] == i and t["cond"] in conds and not t.get("quarantine")
                      and rule in t["rules"]]
                rr = [t["rules"][rule] for t in ts if not t["rules"][rule].get("carry_over")]
                ar = [x for x in rr if x.get("at_risk") and x.get("FR") is not None]
                fr = sum(x["FR"] for x in ar)
                dl = sorted(x["release_delay_s"] for x in rr if x.get("release_delay_s") is not None)
                st = [x["stuck"] for x in rr if x.get("stuck") is not None]
                cells += [f"{fr}/{len(ar)}" if ar else "-",
                          f"{stx.median(dl):.0f} [{dl[-1]:.0f}]" if dl else "-",
                          f"{sum(st)}/{len(st)}" if st else "-"]
                rows.append({"group": g, "rule": rule, "instance": i, "FR_k": fr, "FR_n": len(ar),
                             "delay_median": stx.median(dl) if dl else None, "delay_max": dl[-1] if dl else None,
                             "stuck_k": sum(st), "stuck_n": len(st)})
            lines.append(f"| {rule} | " + " | ".join(cells) + " |")
    lines.append("\n## Interventions and per-trial instance\n")
    lines.append("| trial | instance | ns | cond | status | quarantine | A3 intervention before this trial | nodes |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for t in sorted(ss, key=lambda x: meta[x["id"]]["t0"]):
        m = meta[t["id"]]
        a3 = (m.get("pre") or {}).get("a3_intervention")
        nodes = sorted(set((m.get("nodes") or {}).values()))
        lines.append(f"| {t['id']} | {t['instance']} | {m.get('ns', 'sock-shop')} | {t['cond']} | {t.get('status')} | "
                     f"{';'.join(t.get('quarantine') or []) or '-'} | {a3['tag'] if a3 else '-'} | "
                     f"{' '.join(n[-8:] for n in nodes)} |")
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "BY_INSTANCE.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    json.dump({"rows": rows, "rate": rate}, open(os.path.join(a.out, "by_instance.json"), "w"), indent=1)
    print("\n".join(lines[:12]))


if __name__ == "__main__":
    main()
