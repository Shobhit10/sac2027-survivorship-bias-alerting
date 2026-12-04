"""C6 report tables for RESULTS.md (descriptive). Reads the make_report.py summary JSON and writes a Markdown fragment.

  python report_tables.py <results.json> <out.md>

Written after the protocol lock (post-hoc presentation only: every number comes from make_report.py / analyze_otel.py,
which are locked); not part of the lock.
"""
import json
import math
import sys

RULES = ["R-H3q-srv", "R-H2", "R-kff", "R-H3q-cli", "R-latch", "R-hold"]


def f2(x, nd=2):
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}"


def pct(x):
    return "—" if x is None else f"{100 * x:.1f}"


def main():
    S = json.load(open(sys.argv[1]))
    out = []
    slots, per = S["slots"], S["per_trial"]

    out.append("### Trials (plan order; the trial used for each slot is the original or its re-run)\n")
    out.append("| Slot | Cond | Status (re-run) | Used | Targets | Placement (all ps-otel pods) | Reserved-workload nodes at start | Warnings |")
    out.append("|---|---|---|---|---|---|---|---|")
    for s in slots:
        t = per.get(s["chosen"] or s["slot"], {})
        pl = t.get("placement_start") or {}
        nodes = sorted({v for v in pl.values()}) if pl else []
        st = f"{s['status']}" + (f" ({s['rerun_status']})" if s.get("rerun_status") else "")
        q = s.get("quarantine") or []
        if q:
            st += " — Q: " + "; ".join(q)
        out.append(f"| {s['slot']} | {s['cond']} | {st} | {s['chosen'] or 'missing'} | "
                   f"{', '.join(x[-5:] for x in (t.get('targets') or []))} | "
                   f"{', '.join(n.split('-')[-1] for n in nodes) or '—'} ({len(pl)} pods) | "
                   f"{', '.join(n.split('-')[-1] for n in (t.get('reserved_nodes_start') or [])) or '—'} | "
                   f"{'; '.join(t.get('warnings') or []) or '—'} |")
    out.append("")

    for lvl, name in (("locked10", "locked SLI threshold 10 %"), ("prespec20", "pre-specified SLI threshold 20 %")):
        out.append(f"### Per-trial outcomes ({name})\n")
        out.append("| Trial | Cond | " + " | ".join(RULES) + " | R-unk / R-insuff min | SLI deg. frac fault→block / block→unblock |")
        out.append("|---|---|" + "---|" * len(RULES) + "---|---|")
        for s in slots:
            if not s["chosen"]:
                continue
            t = per[s["chosen"]]
            r = t["sli"][lvl]
            cells = []
            for rid in RULES:
                x = r[rid]
                if t["cond"] in ("A_a", "A_b"):
                    c = f"FR={x['FR']}"
                    if x.get("fr_latency_min") is not None:
                        c += f" @{f2(x['fr_latency_min'])} for {f2(x.get('fr_duration_min'))}"
                    c += f"; rel {f2(x.get('release_after_fault_off_min'))}"
                elif t["cond"] == "D":
                    c = f"{x.get('first_resolution_kind')} @{f2(x.get('first_resolution_after_block_min'))}" if x["fired"] else "not fired"
                elif t["cond"] == "B":
                    c = ("held" if (x["fired"] and x.get("firing_last2_before_fault_off") and not x.get("resolved_before_fault_off"))
                         else "NOT held") + f"; rel {f2(x.get('release_after_fault_off_min'))}"
                else:
                    c = "fired" if (x["fired"] or x["false_firings"]) else "silent"
                cells.append(c)
            sl = r["_sli"]
            out.append(f"| {t['id']} | {t['cond']} | " + " | ".join(cells) +
                       f" | {r['R-unk']['minutes_from_block']} / {r['R-insuff']['minutes_from_block']} | "
                       f"{pct(sl.get('deg_frac_fault_to_block'))} / {pct(sl.get('deg_frac_block_to_unblock'))} % |")
        out.append("")
        L = S["by_level"][lvl]
        out.append(f"### False resolution, k/n with exact 95 % CI ({name})\n")
        out.append("| Rule | A_a | A_b | A pooled | one-sided 95 % upper (pooled, if k = 0) | FR latencies after block, min | FR durations, min |")
        out.append("|---|---|---|---|---|---|---|")
        for rid in RULES:
            cells = []
            for path in ("A_a", "A_b", "A_pooled"):
                x = L[path][rid]
                ci = "—" if x["cp95"][0] is None else f"[{pct(x['cp95'][0])}, {pct(x['cp95'][1])}] %"
                cells.append(f"{x['k']}/{x['n']}" + (f" (+{x['ne']} NE)" if x["ne"] else "") + f" {ci}")
            x = L["A_pooled"][rid]
            up = pct(x["upper95_one_sided"]) + " %" if x["k"] == 0 and x["n"] else "—"
            out.append(f"| {rid} | " + " | ".join(cells) + f" | {up} | "
                       f"{', '.join(f2(v) for v in x['latencies_min']) or '—'} | "
                       f"{', '.join(f2(v) for v in x['fr_durations_min']) or '—'} |")
        out.append("")
        out.append("TM checks (pooled A; pass iff ≥ ⌈0.85 n⌉ latencies in the window): " + "; ".join(
            f"{k} {v['window']} → {v['inside']}/{v['n']} {'PASS' if v['pass'] else ('FAIL' if v['pass'] is False else 'n/a')}"
            for k, v in L["TM"].items()) + "\n")
        mc = L["MC"]
        out.append("Manipulation checks: " + "; ".join(
            f"MC-{k}: " + (", ".join(f"{x['id']} {'pass' if x['pass'] else 'FAIL'}" for x in v) or "none")
            for k, v in mc.items()) + "\n")
        out.append("Unknown / insufficient minutes (R-unk / R-insuff; birth-related Suff = 0 minutes; births): " + "; ".join(
            f"{u['id']} {u['unk_min']}/{u['insuff_min']} ({u['birth_related_suff0_min']}; {u['n_births']})"
            for u in L["unknown_minutes"]) + "\n")

    out.append("### Push-specific measures per trial (seconds unless stated)\n")
    out.append("| Trial | Cond | target: last sample − block; in-window samples; late; first after unblock − unblock; served Δ | "
               "present<4 / gate<3 / rate<4 after block (min) | Suff 0 after block / back to 1 after unblock (min) | Suff = 0 episodes (min from t0) | series births |")
    out.append("|---|---|---|---|---|---|---|")
    for s in slots:
        if not s["chosen"]:
            continue
        t = per[s["chosen"]]
        p = t.get("push", {})
        tg = []
        for pod in t.get("targets") or []:
            x = p.get(pod)
            if x:
                tg.append(f"{pod[-5:]}: {f2(x['last_sample_rel_block_s'], 1)}; {x['samples_in_(block+30s,unblock-15s]']}; "
                          f"{x['late_stamped_(unblock-15s,unblock]']}; {f2(x['first_sample_after_unblock_rel_s'], 1)}; "
                          f"{x['count_increase_across_gap']}")
        out.append(f"| {t['id']} | {t['cond']} | {'<br>'.join(tg) or '—'} | "
                   f"{f2(p.get('present_count_lt4_rel_block_min'))} / {f2(p.get('gate_count_lt3_rel_block_min'))} / "
                   f"{f2(p.get('rate_count_lt4_rel_block_min'))} | {f2(p.get('suff_0_rel_block_min'))} / "
                   f"{f2(p.get('suff_back_1_rel_unblock_min'))} | {p.get('suff_0_episodes_rel_t0_min')} | "
                   f"{'; '.join(b['pod'][-5:] + ' ' + str(b['status']) + ' ' + str(b['first_sample_rel']) for b in p.get('series_births', [])) or '—'} |")
    out.append("")
    open(sys.argv[2], "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")
    print(f"wrote {sys.argv[2]} ({len(out)} lines)")


if __name__ == "__main__":
    main()
