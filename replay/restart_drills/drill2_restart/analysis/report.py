"""Build RESULTS.md (FINAL) numbers/tables from analysis\\summary.json, tables.md, mech.json, rule_diff.txt.
python -B report.py -> prints the key numbers used in RESULTS.md and LEDGER_PROPOSED.md (keys.json)"""
import json
import os
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))
S = json.load(open(os.path.join(HERE, "summary.json")))
inc = S["incidents"]
val = [r for r in inc if r["valid"]]
K = {"n_incidents": len(inc), "n_valid": len(val)}
CONDS = ["C", "P3", "P15", "P120", "PD"]


def sm(a, c):
    return S["summary"][a][c]


for a in ("paperS_latch", "paperS_latch_hold", "paperSP_latch", "paperSP_latch_hold", "Bl_cov_latch", "paperS_kff5m",
          "paperS_H3q_dest"):
    for c in CONDS + ["ALL"]:
        s = sm(a, c)
        K["%s|%s" % (a, c)] = "FR %d/%d [%s, %s]; stuck %d/%d [%s, %s]; D med %s (%s–%s)" % (
            s["FR"], s["n_fired"], s["FR_CI95"][0], s["FR_CI95"][1], s["stuck"], s["n_fired"], s["stuck_CI95"][0],
            s["stuck_CI95"][1], s["D_median"], s["D_min"], s["D_max"])
# v2c FR outside PD
from analyze import cp  # noqa: E402
nonpd = [r for r in val if r["cond"] != "PD"]
k = sum(1 for r in nonpd if r["alerts"]["paperS_latch"].get("FR"))
K["v2c_latch_FR_nonPD"] = "%d/%d %s" % (k, len(nonpd), cp(k, len(nonpd)))
K["v2c_latch_FR_times_rel_R_PD"] = [r["alerts"]["paperS_latch"].get("FR_rel_R") for r in val if r["cond"] == "PD"]
K["v2c_hold_FR_times_rel_R_PD"] = [r["alerts"]["paperS_latch_hold"].get("FR_rel_R") for r in val if r["cond"] == "PD"]
d = [r for r in S["paired_delay_diff"]]
dl = [x["dD_latch"] for x in d if x["dD_latch"] is not None]
dh = [x["dD_hold"] for x in d if x["dD_hold"] is not None]
K["dD_latch_range"] = (min(dl), max(dl), len(dl)) if dl else None
K["dD_hold_range"] = (min(dh), max(dh), len(dh)) if dh else None
pend = {}
for a in ("paperS_latch", "paperSP_latch"):
    for c in CONDS:
        xs = [r["alerts"][a].get("notfiring_s", {}).get("pending") for r in val if r["cond"] == c]
        pend["%s|%s" % (a, c)] = xs
K["pending"] = pend
K["refire_rel_R"] = {"%s|%s|%s" % (r["chain"], r["incident"], a): r["alerts"][a].get("refire_rel_R")
                     for r in val for a in ("paperS_latch", "paperSP_latch")}
K["outages"] = {c: [r["outages_s"] for r in inc if r["cond"] == c] for c in CONDS}
K["ready_rel_R"] = {c: [r.get("ready_rel_R") for r in inc if r["cond"] == c] for c in CONDS}
K["unknown_gap_after_first"] = {"%s|%s" % (r["chain"], r["incident"]): (r["unknown"]["paperS_unknown"][2],
                                                                       r["unknown"]["paperSP_unknown"][2]) for r in inc}
K["unknown_gap_protocol_window"] = {"%s|%s" % (r["chain"], r["incident"]): (r["unknown"]["paperS_unknown"][0],
                                                                           r["unknown"]["paperSP_unknown"][0]) for r in inc}
K["plain_FR_rel_L"] = [round(r["alerts"]["paperS_H3q_dest"]["FR_rel_R"] + (r["R_rel_L"]), 1)
                       if r["alerts"]["paperS_H3q_dest"].get("FR_rel_R") is not None else None for r in inc]
K["kff_FR_rel_R"] = {"%s|%s" % (r["chain"], r["incident"]): r["alerts"]["paperS_kff5m"].get("FR_rel_R") for r in inc}
K["L_rel_T0"] = [r["L_rel_T0"] for r in inc]
K["R_rel_L"] = [r["R_rel_L"] for r in inc]
K["first_fire_rel_T0"] = {a: [r["alerts"][a].get("first_fire_rel_T0") for r in inc]
                          for a in ("paperS_latch", "paperSP_latch")}
K["tsdb_v2c_last_before_E"] = {"%s|%s" % (r["chain"], r["incident"]): (r["tsdb"].get("paperS_latch") or {}).get(
    "last_before_E_rel_E") for r in inc}
json.dump(K, open(os.path.join(HERE, "keys.json"), "w"), indent=1)
for k_, v in K.items():
    print(k_, ":", v)
