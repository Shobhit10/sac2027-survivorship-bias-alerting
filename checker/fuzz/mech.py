"""Heuristic mechanism labels for minimised counterexamples (report support; every label was checked by hand in
FUZZ_REPORT.md). K1-K12: the gaps of T2_DISCHARGE §10.2. N1-N9: mechanisms not among them (FUZZ_REPORT §5)."""
from __future__ import annotations

import re

TIME_FNS = ("hour(", "minute(", "month(", "year(", "day_of_month(", "day_of_week(", "day_of_year(", "days_in_month(")
RANGE_OVER_REC = re.compile(r"_over_time\(fz:r\d\[")


def labels(item, tier="A"):
    if tier == "B":
        return ["TB"]
    e = item["expr"]
    recs = item.get("recs") or []
    full = e + " " + " ".join(r["expr"] for r in recs)
    wl, wp, m = item["warn_level"], [tuple(p) for p in item["warn_pairs"]], item["m"]
    out = []
    if re.match(r"^vector\(\d+(\.\d+)?\) and on\(\)", e):
        out.append("K1")
    if any(r.get("labels") for r in recs):
        out.append("K8")
    if any(t in full for t in TIME_FNS):
        out.append("K11")
    if re.search(r"(clamp_min|clamp_max|clamp|round)\(.*scalar\(", full):
        out.append("K6")
    elif re.search(r"scalar\(.*\) [*/+-] ", full) or re.search(r"[*/+-] scalar\(", full):
        out.append("K5")
    if "unless" in full and re.search(r"unless on\([^)]*\) [^)]*\) or ", full):
        out.append("K4")
    if m == "M-fallback" and re.search(r"\) or sum by", full):
        out.append("K12")
    if "group_left" in full and re.search(r"sum by \((job, code|code)\)", full) and m == "M-vanish":
        out.append("K3")
    if re.search(r"(exp|sqrt|abs|ceil|round|sgn|floor)\(up\)", full):
        out.append("K7")
    if re.search(r"or (on\(\) )?vector\(", full):
        if re.search(r"without \(", full) and m == "M-persist":
            out.append("N6")
        elif m == "M-fallback" and re.search(r"/ \(.* or vector\(", full):
            out.append("N8")
        elif m == "M-vanish" or " and on(" in full or wl == "absence-firing":
            out.append("K2")
    elif re.search(r"without \(", full) and "container" in full:
        out.append("K10")
    if out:
        return out
    if "clamp" in full and m == "M-persist":
        return ["N2"]
    if RANGE_OVER_REC.search(e) and m == "M-vanish":
        return ["N9"]
    if m == "M-persist" and ("H3", "M-vanish") in wp and ("group_left" in full or "scalar(" in full):
        return ["N3"]
    if re.search(r" or on\([^)]*\) ", full) or (re.search(r"\) or [a-z_]", full) and m == "M-vanish"):
        return ["N5"]
    if m == "M-vanish" and wl in ("deletion-safe", "L2-only", "absence-firing") and \
            re.search(r"( \* | / | \+ | - | atan2 |group_right|group_left)", full):
        return ["N1"]
    if " and on()" in full and m == "M-persist":
        return ["N7"]
    if m == "M-vanish" and any(c == "H2" for c, _ in wp):
        return ["N4"]
    return ["?"]
