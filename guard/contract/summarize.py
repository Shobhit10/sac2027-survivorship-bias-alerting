"""Summarise results/out_<family>_<variant>.json into results/SUMMARY.md and results/summary.json."""
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
ORDER = ["S0", "S0r", "N0", "N0r", "ML1", "ML2", "ML2r", "ML3", "PB1", "PB1r", "PB2", "PB3", "J1", "J1r", "J2", "J2r",
         "TR1", "TR1n1", "TR1n2", "TR2", "TRLs", "TRL1", "TRL2", "TR2L", "E5L1", "E5L2", "E5n1", "CR1", "CR2", "CR2r",
         "E2", "E3", "E4", "B1", "SD1", "SDs", "NS"]
PERT = {"TRLs": 720, "TRL1": 720, "TRL2": 720, "TR2L": 720, "E5L1": 720, "E5L2": 720}


def med(xs):
    return statistics.median(xs) if xs else None


def fam_summary(fam, v, d):
    cells = list(d.values())
    n = len(cells)
    o = [c["outcome"] for c in cells]
    t_pert = [PERT.get(fam, 600) + c["k"] if fam not in ("J1", "J1r", "J2", "J2r") else 600 for c in cells]
    lat = [x["latch_FR"] for x in o]
    hold = [x["hold_FR"] for x in o]
    s = {"family": fam, "variant": v, "n": n,
         "hazard": sum(x["hazard"] for x in o),
         "latch_fired": sum(x["latch_fired"] for x in o),
         "latch_FR_cells": sum(bool(x) for x in lat), "latch_FR_checks": sum(len(x) for x in lat),
         "hold_FR_cells": sum(bool(x) for x in hold), "hold_FR_checks": sum(len(x) for x in hold),
         "FC_cells": sum(bool(x["FC"]) for x in o), "FC_checks": sum(len(x["FC"]) for x in o),
         "FCstar_cells": (sum(bool(x["FCstar"]) for x in o) if all("FCstar" in x for x in o) else None),
         "first_latch_FR_after_pert_s": med([x[0] - tp for x, tp in zip(lat, t_pert) if x]),
         "suff0_checks_median": med([len(x["suff0"]) for x in o]),
         "unknown_checks_median": med([len(x["unknown"]) for x in o])}
    if fam.endswith("r") or fam in ("S0r", "N0r"):
        s["latch_release_delay_s"] = med([x["latch_released_at"] - x["ref_healthy_from"] for x in o
                                          if x["latch_released_at"] and x["ref_healthy_from"]])
        s["hold_release_delay_s"] = med([x["hold_released_at"] - x["ref_healthy_from"] for x in o
                                         if x["hold_released_at"] and x["ref_healthy_from"]])
        s["never_released"] = sum(1 for x in o if not x["latch_released_at"])
    if fam == "B1":
        s["suff0_checks_max"] = max(len(x["suff0"]) for x in o)
    return s


def main():
    rows = []
    for fam in ORDER:
        for v in ("v1", "v2"):
            p = RES / f"out_{fam}_{v}.json"
            if p.exists():
                rows.append(fam_summary(fam, v, json.loads(p.read_text(encoding="utf-8"))))
        pb = RES / f"out_cmp_{fam}_v2b.json"
        if pb.exists():
            rows.append(fam_summary(fam, "v2b", json.loads(pb.read_text(encoding="utf-8"))))
    (RES / "summary.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    cols = ["family", "variant", "n", "hazard", "latch_fired", "latch_FR_cells", "latch_FR_checks", "hold_FR_cells",
            "hold_FR_checks", "FC_cells", "FCstar_cells", "first_latch_FR_after_pert_s", "suff0_checks_median", "unknown_checks_median",
            "latch_release_delay_s", "hold_release_delay_s"]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        lines.append("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")
    (RES / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
