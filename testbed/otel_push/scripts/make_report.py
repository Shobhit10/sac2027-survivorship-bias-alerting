"""C6 report tables from per-trial analyses (descriptive). Usage:
  python make_report.py <results_dir> <out_json> <out_md_fragment>
Reads <results_dir>/<trial>/analysis.json (re-computed from raw data with analyze_otel.analyse for transparency) and
progress.json; picks the valid trial per plan slot (original or its re-run)."""
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_otel as A  # noqa: E402


def cp(k, n, alpha=0.05):
    """Clopper-Pearson two-sided interval and one-sided upper bound (for k = 0)."""
    from math import comb

    def cdf(x, n, p):
        return sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, x + 1))

    def solve(f, lo=0.0, hi=1.0):
        for _ in range(100):
            m = (lo + hi) / 2
            if f(m):
                lo = m
            else:
                hi = m
        return (lo + hi) / 2
    if n == 0:
        return None, None, None
    lower = 0.0 if k == 0 else solve(lambda p: 1 - cdf(k - 1, n, p) < alpha / 2)
    upper = 1.0 if k == n else solve(lambda p: cdf(k, n, p) > alpha / 2)
    up1 = 1.0 if k == n else solve(lambda p: cdf(k, n, p) > alpha)
    return lower, upper, up1


def main():
    root, out_json, out_md = sys.argv[1], sys.argv[2], sys.argv[3]
    prog = json.load(open(os.path.join(root, "progress.json")))
    slots = []
    for t in prog["plan"]:
        tid = t["id"]
        chosen = None
        for cand in (tid, tid + "-r"):
            if prog["status"].get(cand) == "valid":
                chosen = cand
                break
        slots.append({"slot": tid, "cond": t["cond"], "chosen": chosen,
                      "status": prog["status"].get(tid), "rerun_status": prog["status"].get(tid + "-r"),
                      "quarantine": prog["quarantine"].get(tid), "rerun_quarantine": prog["quarantine"].get(tid + "-r")})
    trials = {}
    for d in sorted(os.listdir(root)):
        p = os.path.join(root, d)
        if os.path.isdir(p) and os.path.exists(os.path.join(p, "meta.json")):
            try:
                trials[d] = A.analyse(p)
            except Exception as ex:  # noqa: BLE001
                trials[d] = {"id": d, "error": repr(ex)}
    summary = {"slots": slots, "per_trial": trials, "by_level": {}}
    md = []
    for lvl in A.SLI_LEVELS:
        S = {}
        valid = [trials[s["chosen"]] for s in slots if s["chosen"] and "sli" in trials.get(s["chosen"], {})]
        # FR counts per path and rule
        for path in ("A_a", "A_b", "A_pooled"):
            conds = ("A_a", "A_b") if path == "A_pooled" else (path,)
            rows = {}
            for rid in A.PAGE:
                vals = [t["sli"][lvl][rid]["FR"] for t in valid if t["cond"] in conds]
                k = sum(1 for v in vals if v == 1)
                n = sum(1 for v in vals if v in (0, 1))
                lo, hi, up1 = cp(k, n)
                lat = [t["sli"][lvl][rid].get("fr_latency_min") for t in valid if t["cond"] in conds
                       and t["sli"][lvl][rid].get("fr_latency_min") is not None]
                dur = [t["sli"][lvl][rid].get("fr_duration_min") for t in valid if t["cond"] in conds
                       and t["sli"][lvl][rid].get("fr_duration_min") is not None]
                rows[rid] = {"k": k, "n": n, "ne": len(vals) - n, "cp95": [lo, hi], "upper95_one_sided": up1,
                             "latencies_min": lat, "fr_durations_min": dur}
            S[path] = rows
        # TM checks (pooled A)
        tm = {}
        for rid, (lo_, hi_) in (("R-H3q-srv", (1.5, 3.0)), ("R-H2", (1.5, 3.0)), ("R-kff", (6.5, 8.0))):
            lat = S["A_pooled"][rid]["latencies_min"]
            inside = sum(1 for x in lat if lo_ <= x <= hi_)
            need = math.ceil(0.85 * len(lat)) if lat else None
            tm[rid] = {"window": [lo_, hi_], "n": len(lat), "inside": inside, "pass": (inside >= need) if lat else None}
        S["TM"] = tm
        # MC checks
        mc = {"B": [], "C": [], "D": []}
        for t in valid:
            r = t["sli"][lvl]
            if t["cond"] == "B":
                ok = all(r[rid]["fired"] and r[rid].get("firing_last2_before_fault_off")
                         and not r[rid].get("resolved_before_fault_off") for rid in A.PAGE)
                mc["B"].append({"id": t["id"], "pass": ok})
            elif t["cond"] == "C":
                fired = [rid for rid in A.PAGE if r[rid]["fired"] or r[rid]["false_firings"]]
                blk = (t["times_rel_t0_min"].get("block_off", 0) - t["times_rel_t0_min"].get("block_on", 0))
                ins = r["R-insuff"]["minutes_from_block"]
                unk = r["R-unk"]["minutes_from_block"]
                mc["C"].append({"id": t["id"], "pass": not fired and ins >= blk - 1 and unk == 0,
                                "fired": fired, "insuff_min": ins, "unk_min": unk, "block_min": blk})
            elif t["cond"] == "D":
                lim = {"R-hold": 7.5, "R-kff": 11}
                ok, det = True, {}
                for rid in A.PAGE:
                    x = r[rid]
                    if not x["fired"]:
                        continue
                    f1, k1 = x.get("first_resolution_after_block_min"), x.get("first_resolution_kind")
                    det[rid] = (f1, k1)
                    if f1 is None or k1 != "correct" or f1 > lim.get(rid, 6) or x["FR"] == 1:
                        ok = False
                s, l_, h = (r["R-H3q-srv"].get("first_resolution_after_block_min"),
                            r["R-latch"].get("first_resolution_after_block_min"),
                            r["R-hold"].get("first_resolution_after_block_min"))
                d1 = (l_ - s) if (l_ is not None and s is not None) else None
                d2 = (h - l_) if (h is not None and l_ is not None) else None
                ok = ok and d1 is not None and -0.5 <= d1 <= 0.5 and d2 is not None and 0 <= d2 <= 1.5
                mc["D"].append({"id": t["id"], "pass": ok, "first_resolutions": det, "latch_minus_srv": d1,
                                "hold_minus_latch": d2})
        S["MC"] = mc
        # Unknown / insufficient minutes per trial (from the block; B: from fault-on), with and without the Suff = 0
        # episodes that start <= 60 s after a series birth (PROTOCOL §6)
        um = []
        for t in valid:
            r, pm = t["sli"][lvl], t.get("push", {})
            c = t.get("confirmed_abs", {})
            t0 = t.get("t0")
            a0 = c.get("block_on") or c.get("fault_on")
            births = []
            for b in pm.get("series_births", []):
                k, v = next(iter(b["first_sample_rel"].items()), (None, None))
                if k in c:
                    births.append(c[k] + v)
            birth_min = 0.0
            for s0, s1 in pm.get("suff_0_episodes_rel_t0_min", []):
                st = t0 + 60 * s0
                en = t0 + 60 * s1 if s1 is not None else None
                if a0 is not None and st >= a0 - 1 and any(bt - 5 <= st <= bt + 60 for bt in births):
                    birth_min += ((en - st) / 60) if en else 0.0
            um.append({"id": t["id"], "cond": t["cond"], "unk_min": r["R-unk"]["minutes_from_block"],
                       "insuff_min": r["R-insuff"]["minutes_from_block"], "birth_related_suff0_min": round(birth_min, 2),
                       "n_births": len(births)})
        S["unknown_minutes"] = um
        summary["by_level"][lvl] = S
    json.dump(summary, open(out_json, "w"), indent=1, default=str)

    # ---- markdown fragment
    L = summary["by_level"]
    md.append("| Rule | Path | FR k/n (10 %) | CP 95 % (10 %) | FR k/n (20 %) | CP 95 % (20 %) | latencies after block, min (10 %) |")
    md.append("|---|---|---|---|---|---|---|")
    for rid in A.PAGE:
        for path in ("A_a", "A_b", "A_pooled"):
            a, b = L["locked10"][path][rid], L["prespec20"][path][rid]
            f = lambda r: f"{r['k']}/{r['n']}" + (f" (+{r['ne']} NE)" if r["ne"] else "")
            c = lambda r: "—" if r["cp95"][0] is None else f"[{100*r['cp95'][0]:.1f}, {100*r['cp95'][1]:.1f}] %"
            md.append(f"| {rid} | {path} | {f(a)} | {c(a)} | {f(b)} | {c(b)} | "
                      f"{', '.join(f'{x:.2f}' for x in a['latencies_min']) or '—'} |")
    open(out_md, "w").write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
