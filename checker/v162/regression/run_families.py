"""Run the PREREG_V161 regression families: v1.6.1 default, the legacy v1.6 inference (`exp-v16`, = frozen v1.6
default), the frozen v1.6 bytes themselves, and the engine replay. Writes regression/results/FAMILIES.json.

    python -B run_families.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
V161 = HERE.parent
sys.path.insert(0, str(V161))
sys.path.insert(0, str(HERE))

from families import CASES, GUARDS, engine, rec_index  # noqa: E402
from silencecheck import __version__  # noqa: E402
from silencecheck.api import classify  # noqa: E402


def load_v16():
    pkg = V161.parent / "v16" / "silencecheck"
    spec = importlib.util.spec_from_file_location("silencecheck16", pkg / "__init__.py",
                                                  submodule_search_locations=[str(pkg)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["silencecheck16"] = mod
    spec.loader.exec_module(mod)
    return sys.modules["silencecheck16.api"]


def brief(r):
    return {"level": r["level"], "warn_pairs": r["warn_pairs"], "R": r["identity_config"]["instance_relabelled"],
            **({"assurance": r["assurance"], "conditions": r["conditions"],
                "stress_warn_pairs": r["stress_warn_pairs"]} if "assurance" in r else {}),
            **({"ownership": r["ownership"]} if "ownership" in r else {})}


def main():
    api16 = load_v16()
    out = {"checker_version": __version__, "cases": [], "guards": []}
    ok_all = True
    for c in CASES:
        recs = rec_index(c)
        new = classify(c["expr"], recs)
        leg = classify(c["expr"], recs, contract="exp-v16")
        f16 = api16.classify(c["expr"], recs)
        eng = engine(c)
        if c["expect"] == "R":
            ok = new["level"] == "L3"
        else:
            ok = new["level"] == "L3" or (new["assurance"] == "conditional" and "target-key" in new["conditions"])
        ok = ok and eng["hazard"] and f16["level"] != "L3"
        ok_all &= ok
        out["cases"].append({"id": c["id"], "family": c["family"], "expr": c["expr"], "recs": c.get("recs"),
                             "expect": c["expect"], "v161": brief(new), "exp_v16": brief(leg),
                             "frozen_v16": brief(f16), "engine": eng, "pass": ok})
        print(f"{c['id']:6s} {c['expect']} v161={new['level']:8s} {new['assurance']:28s} {new['conditions']} "
              f"pairs={new['warn_pairs']} | v16={f16['level']} legacy={leg['level']} | engine hazard={eng['hazard']}"
              f" -> {'PASS' if ok else 'FAIL'}")
    for g in GUARDS:
        new = classify(g["expr"])
        ok = True
        if "level_not" in g:
            ok &= new["level"] != g["level_not"]
        if "assurance" in g:
            ok &= new["assurance"] == g["assurance"]
        if "conditions" in g:
            ok &= new["conditions"] == g["conditions"]
        if "ownership_reason" in g:
            ok &= new["ownership"]["reason"] == g["ownership_reason"] and new["identity_config"]["instance_relabelled"]
        eng = engine(g) if "series" in g else None
        ok_all &= ok
        out["guards"].append({"id": g["id"], "expr": g["expr"], "v161": brief(new), "engine": eng, "pass": ok})
        print(f"{g['id']:6s}   v161={new['level']:8s} {new['assurance']:28s} {new['conditions']} "
              f"own={new.get('ownership', {}).get('reason')} engine={eng and eng['hazard']} -> {'PASS' if ok else 'FAIL'}")
    out["all_pass"] = ok_all
    # Amendment A1: R1/R2/R5 (XT1/XF1); frozen v1.6 for contrast, both contracts
    syn = {"SYN-1 (R1)": ("((up * 1 == 1) or (scrape_samples_scraped * 1)) > 0.5", ["H3", "M-fallback"]),
           "SYN-2 (R2)": ("(sum(up == 1) or vector(0)) >= 0 and absent(up == 0)", ["H2", "M-fallback"]),
           "GFB-1 (R5)": ("(sum(x) or vector(0)) < 5 and sum(y) > 5", ["H2", "M-fallback"])}
    out["amendment_a1"] = []
    for k, (e, pair) in syn.items():
        row = {"id": k, "expr": e, "required": pair}
        for con in ("exp", "def"):
            new, old = classify(e, contract=con), api16.classify(e, contract=con)
            row[con] = {"v161": [new["level"], new["warn_pairs"]], "frozen_v16": [old["level"], old["warn_pairs"]],
                        "pass": pair in new["warn_pairs"] and pair not in old["warn_pairs"]}
        out["amendment_a1"].append(row)
        print(k, {c: row[c]["pass"] for c in ("exp", "def")}, row["exp"]["v161"])
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "FAMILIES.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("ALL PASS" if ok_all else "SOME FAIL")


if __name__ == "__main__":
    main()
