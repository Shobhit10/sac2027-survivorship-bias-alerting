#!/usr/bin/env python3
"""C8 freeze (PROTOCOL.md section 5.3): select kff* on the NON-CONFIRMATORY dev block.

kff* = the smallest keep_firing_for grid value whose simulated rule has NO false release (FR = 1 or n_false > 0 after
the loss) in ANY dev loss trial with an at-risk plain rule. Dev loss trials are used when the loss and fault
manipulations were achieved (loss_ok, fault_ok, serving_ok); their status label is not used because the dev Jobs ran the
pre-fix driver (settle timeout recorded as a status, pause lateness measured at the end of the 90 s pause).

python -B analysis/kff_select.py <dev analysis dir> <out json>
"""
import hashlib
import json
import os
import sys

KFF_GRID = [0, 60, 120, 180, 300, 420, 600, 720, 900, 1200, 1800]
LOSS = {"A", "Ap", "C", "R1", "O1", "O2", "O3", "K", "J", "S"}
src, out = sys.argv[1], sys.argv[2]
raw = open(os.path.join(src, "trials.json"), "rb").read()
T = json.loads(raw)
used, table = [], {}
for t in T:
    if t.get("error") or t["cond"] not in LOSS:
        continue
    m = t["manip"]
    if not (m.get("loss_ok") and m.get("fault_ok") is not False and m.get("serving_ok") is not False):
        continue
    if not t["rules"]["plain"]["at_risk"]:
        continue
    used.append(t["id"])
    for k in KFF_GRID:
        x = t["rules"][f"kff{k}s_sim"]
        bad = (x["FR"] == 1) or (x["n_false"] > 0)
        table.setdefault(k, {})[t["id"]] = {"FR": x["FR"], "n_false": x["n_false"], "false_s": x["false_dur_total_s"],
                                            "release_delay_s": x["release_delay_s"], "bad": bad}
kstar = next((k for k in KFF_GRID if not any(v["bad"] for v in table[k].values())), None)
res = {"rule": "smallest grid value with no false release in any dev loss trial with an at-risk plain rule",
       "grid_s": KFF_GRID, "dev_trials_used": used, "kff_star_s": kstar,
       "per_value": {k: {"n_bad": sum(1 for v in table[k].values() if v["bad"]), "trials": table[k]} for k in KFF_GRID},
       "source_trials_json_sha256": hashlib.sha256(raw).hexdigest(),
       "validation_mismatches": {t["id"]: t.get("kff_validation") for t in T if not t.get("error")}}
json.dump(res, open(out, "w"), indent=1)
print("dev trials used:", used)
for k in KFF_GRID:
    print(f"kff {k:>5}s  bad in {res['per_value'][k]['n_bad']}/{len(used)}  delays:",
          [v["release_delay_s"] if v["release_delay_s"] is None else round(v["release_delay_s"]) for v in table[k].values()])
print("kff* =", kstar)
