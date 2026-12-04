"""Post-run consistency check of the C1 reference outputs (written after the runs; reads results only; no search).

    python -B verify_ref.py            -> results/VERIFY_REF.json (+ printed summary)

Checks per contract: one row per sampled rule (no duplicates, unit_id/rule_id match SAMPLE.jsonl); status
vocabulary; H rows have promtool_ok true, a witness + rule file on disk whose SHA-256 is recorded; N rows have
>= 1 buildable world, no witness, worlds within the bound (or truncated flag); OOM rows carry a reason.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOUND = {"declared": 4000, "original": 2000}
TAG = {"declared": "v2d", "original": "v2o"}


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    sample = rj(HERE / "sample" / "SAMPLE.jsonl")
    by_rid = {u["rule_id"]: u for u in sample}
    out = {"n_sample": len(sample), "contracts": {}}
    problems = []
    for ref in ("declared", "original"):
        rows = rj(HERE / "results" / f"ref_{ref}.jsonl")
        c = {"rows": len(rows)}
        ids = [r["rule_id"] for r in rows]
        dup = [k for k, v in Counter(ids).items() if v > 1]
        missing = sorted(set(by_rid) - set(ids))
        extra = sorted(set(ids) - set(by_rid))
        c.update(duplicates=dup, missing=missing, extra=extra)
        if dup or missing or extra:
            problems.append(f"{ref}: dup {len(dup)} missing {len(missing)} extra {len(extra)}")
        c["status"] = dict(Counter(r["status"] for r in rows))
        c["oom_reasons"] = dict(Counter(r.get("oom_reason") for r in rows if r["status"] == "OUT-OF-MODEL"))
        wdir = HERE / "witnesses" / ref
        files = {}
        nchk = Counter()
        for r in rows:
            u = by_rid.get(r["rule_id"])
            if u and r.get("unit_id") != u["unit_id"]:
                problems.append(f"{ref} {r['rule_id']}: unit_id {r.get('unit_id')} != sample {u['unit_id']}")
            if r.get("contract") != ref or r.get("n_worlds_bound") != BOUND[ref]:
                problems.append(f"{ref} {r['rule_id']}: contract/bound {r.get('contract')}/{r.get('n_worlds_bound')}")
            st = r["status"]
            s = r.get("stats") or {}
            if st == "HAZARD-WITNESSED":
                w = r.get("witness") or {}
                f = wdir / str(w.get("file"))
                rf = wdir / f"{TAG[ref]}_{r['rule_id']}.rules.yml"
                ok = r.get("promtool_ok") is True and f.exists() and rf.exists() \
                    and w.get("file") == f"{TAG[ref]}_{r['rule_id']}.yml"
                nchk["H_ok" if ok else "H_bad"] += 1
                if not ok:
                    problems.append(f"{ref} {r['rule_id']}: H row without replayed witness files")
                else:
                    files[r["rule_id"]] = {"test": sha(f), "rules": sha(rf)}
                nchk["H_hidden_c3" if (w.get("selector_hidden") and w.get("c3_admissible")) else "H_not_hidden_c3"] += 1
                if s.get("worlds", 0) > BOUND[ref]:
                    problems.append(f"{ref} {r['rule_id']}: worlds {s.get('worlds')} > bound")
            elif st == "NONE-WITHIN-BOUND":
                ok = s.get("worlds", 0) >= 1 and "witness" not in r
                full = s.get("worlds", 0) + sum(s.get("build_errors", {}).values()) >= BOUND[ref]
                nchk["N_ok" if ok else "N_bad"] += 1
                nchk["N_truncated" if r.get("truncated") else ("N_full_bound" if full else "N_short_no_trunc")] += 1
                nchk["N_vacuous"] += int(s.get("fired", 0) == 0)
                if not ok:
                    problems.append(f"{ref} {r['rule_id']}: N row inconsistent")
                if not full and not r.get("truncated"):
                    problems.append(f"{ref} {r['rule_id']}: N with worlds+build_errors < bound and not truncated")
            elif st == "OUT-OF-MODEL":
                nchk["OOM_with_reason" if r.get("oom_reason") else "OOM_no_reason"] += 1
            else:
                nchk[f"other:{st}"] += 1
        on_disk = sorted(p.name for p in wdir.glob(f"{TAG[ref]}_*.yml") if not p.name.endswith(".rules.yml"))
        c["witness_files_on_disk"] = len(on_disk)
        c["witness_files_referenced"] = len(files)
        c["orphan_witness_files"] = sorted(set(on_disk) - {f"{TAG[ref]}_{k}.yml" for k in files})
        c["checks"] = dict(nchk)
        c["witness_sha256"] = files
        out["contracts"][ref] = c
    out["problems"] = problems
    (HERE / "results" / "VERIFY_REF.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    for ref, c in out["contracts"].items():
        print(ref, c["rows"], c["status"], c["checks"], "OOM:", c["oom_reasons"],
              "files", c["witness_files_on_disk"], "orphans", len(c["orphan_witness_files"]))
    print("problems:", len(problems))
    for p in problems[:40]:
        print("  ", p)


if __name__ == "__main__":
    main()
