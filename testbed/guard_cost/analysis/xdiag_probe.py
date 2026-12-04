"""C7 post-hoc diagnostic for the section-6 probe [post hoc, not in the protocol; 15 Oct 2026].

Same method as xdiag.py (re-create the deterministic exporter world from cell.json, approximate scrape offsets, check
obligation X on every destination bucket series over (t - 120 s, t]), applied to the probe window of L1 with the
probe's control file (churn pause, faults, losses) taken from probe_plan.json. Also counts catalogue pods by age.
  python xdiag_probe.py <L1 run dir>     -> prints a summary and writes <run dir>/../../../xdiag_probe.json
"""
import json
import math
import os
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "harness"))
import exporter  # noqa: E402


def main(d):
    cell = json.load(open(os.path.join(d, "cell.json")))
    meta = json.load(open(os.path.join(d, "meta.json")))
    s = meta["cell"]["s"]
    plan = json.load(open(os.path.join(d, "probe_plan.json")))
    pc = json.load(open(os.path.join(d, "probe_C.json")))
    T1 = plan["plan"][0][1]
    suff = [(float(t), float(v)) for t, v in pc["paperS:catalogue_suff"][0]["values"]]
    w = exporter.World(cell, 1)
    w.ctl = {"faults": plan["control"].get("faults", []), "losses": plan["control"].get("losses", []),
             "churn_off": plan["control"].get("churn_off", [])}
    rows = []
    last = None
    for t, v in suff:
        if last is not None and t - last < 29.5:
            continue
        last = t
        w.advance(t)
        bad = []
        ages = []
        for p in list(w.pods.values()):
            if p.kind != "catalogue" or (p.term is not None and p.term <= t):
                continue
            ages.append(t - p.created)
            off = (zlib.crc32(p.name.encode()) % (1000 * s)) / 1000.0
            taus = []
            k = 0
            while True:
                tau = math.floor((t - off) / s) * s + off - k * s
                if tau <= t - 120:
                    break
                if tau >= p.created and not w.lost(p.name, tau):
                    taus.append(tau)
                k += 1
            taus.sort()
            for src, code, share in exporter.COMBOS:
                if share is None:
                    share = 0.8 * (w.e if code == "503" else (1 - w.e))
                rate = p.rate * share
                for j, le in enumerate(w.les):
                    xs = []
                    for tau in taus:
                        eh, ef = w.exposure(p, tau)
                        if math.floor(rate * (eh + ef) + p.phase) < 1:
                            continue
                        xs.append(math.floor(rate * (w.F["h"][j] * eh + w.F["f"][j] * ef) + p.phase))
                    n = len(xs)
                    if n < 2:
                        continue
                    dlt = max(xs) - min(xs)
                    if dlt > 0 and min(xs) * (n - 1) < 1.1000001 * dlt:
                        bad.append((p.name, src, code, le, xs[:4]))
        ages.sort()
        rows.append({"t_rel": round(t - T1), "suff": v, "x_viol": len(bad), "example": bad[:2],
                     "pods": len(ages), "median_age_min": ages[len(ages) // 2] / 60 if ages else None,
                     "pods_older_than_3h": sum(1 for a in ages if a > 3 * 3600)})
    def summ(lo, hi):
        rr = [r for r in rows if lo <= r["t_rel"] < hi]
        return {"window_rel": [lo, hi], "evals": len(rr), "suff0": sum(r["suff"] == 0 for r in rr),
                "x_viol": sum(r["x_viol"] > 0 for r in rr),
                "both": sum(r["suff"] == 0 and r["x_viol"] > 0 for r in rr),
                "suff0_without_x": sum(r["suff"] == 0 and r["x_viol"] == 0 for r in rr),
                "x_without_suff0": sum(r["suff"] == 1 and r["x_viol"] > 0 for r in rr)}
    out = {"run": os.path.basename(d), "settle_and_E1": summ(-300, 1080), "E2": summ(1080, 2520), "E3": summ(2520, 4320),
           "rows": rows}
    first = rows[0]
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}))
    print("pods at probe start:", first["pods"], "median age (min): %.0f" % first["median_age_min"],
          "older than 3 h:", first["pods_older_than_3h"])
    for r in rows:
        if -300 <= r["t_rel"] <= 1080:
            print(r["t_rel"], r["suff"], r["x_viol"], r["example"][:1])
    json.dump(out, open(os.path.join(d, "..", "..", "..", "xdiag_probe.json"), "w"), indent=1)


if __name__ == "__main__":
    main(sys.argv[1])
