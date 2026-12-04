"""Post-run consistency check and promtool re-replay of the top-up reference rows (reads results; no search).

    python -B verify_topup.py      -> results/VERIFY_TOPUP.json

As mechanical_v2/verify_ref.py (declared contract, bound 4,000) for sample/TOPUP.jsonl and
results/ref_declared_topup.jsonl, plus: every top-up witness is re-replayed with promtool 3.15.0 (must SUCCEED;
file hashes unchanged) and, for each, a negative control in which the loss world's input series are replaced by the
control world's (copies under _spot/neg/; promtool must FAIL), as mechanical_v2/spot_replay.py.
"""
from __future__ import annotations

import os

import hashlib
import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
PROMTOOL = Path(os.environ.get("PROMTOOL", "promtool"))
BOUND, TAG = 4000, "v2d"


def rj(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run(path):
    p = subprocess.run([str(PROMTOOL), "test", "rules", path.name], cwd=str(path.parent), capture_output=True,
                       text=True, timeout=600)
    return p.returncode, (p.stdout + p.stderr)[-400:]


def main():
    sample = rj(HERE / "sample" / "TOPUP.jsonl")
    by_rid = {u["rule_id"]: u for u in sample}
    rows = rj(HERE / "results" / "ref_declared_topup.jsonl")
    problems = []
    ids = [r["rule_id"] for r in rows]
    dup = [k for k, v in Counter(ids).items() if v > 1]
    missing = sorted(set(by_rid) - set(ids))
    extra = sorted(set(ids) - set(by_rid))
    if dup or missing or extra:
        problems.append(f"dup {len(dup)} missing {len(missing)} extra {len(extra)}")
    wdir = HERE / "witnesses" / "declared"
    nchk = Counter()
    files, replays, negs = {}, [], []
    neg = HERE / "_spot" / "neg"
    for r in rows:
        u = by_rid.get(r["rule_id"])
        if u and r.get("unit_id") != u["unit_id"]:
            problems.append(f"{r['rule_id']}: unit_id mismatch")
        if r.get("contract") != "declared" or r.get("n_worlds_bound") != BOUND:
            problems.append(f"{r['rule_id']}: contract/bound {r.get('contract')}/{r.get('n_worlds_bound')}")
        st = r["status"]
        s = r.get("stats") or {}
        if st == "HAZARD-WITNESSED":
            w = r.get("witness") or {}
            f = wdir / str(w.get("file"))
            rf = wdir / f"{TAG}_{r['rule_id']}.rules.yml"
            ok = r.get("promtool_ok") is True and f.exists() and rf.exists()
            nchk["H_ok" if ok else "H_bad"] += 1
            if not ok:
                problems.append(f"{r['rule_id']}: H row without replayed witness files")
                continue
            files[r["rule_id"]] = {"test": sha(f), "rules": sha(rf)}
            before = sha(f)
            code, tail = run(f)
            replays.append({"rule_id": r["rule_id"], "stratum": u["stratum"] if u else None, "ok": code == 0,
                            "file_unchanged": before == sha(f), "tail": "" if code == 0 else tail})
            d = neg / "declared"
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy(rf, d / rf.name)
            doc = yaml.safe_load(f.read_text(encoding="utf-8"))
            ctl = [t for t in doc["tests"] if t.get("name") == "control"]
            for t in doc["tests"]:
                if t.get("name") != "control":
                    t["input_series"] = ctl[0]["input_series"]
            (d / f.name).write_text(yaml.safe_dump(doc, sort_keys=False, width=200), encoding="utf-8")
            code2, tail2 = run(d / f.name)
            negs.append({"rule_id": r["rule_id"], "failed_as_expected": code2 != 0, "tail": tail2[-200:]})
        elif st == "NONE-WITHIN-BOUND":
            ok = s.get("worlds", 0) >= 1 and "witness" not in r
            full = s.get("worlds", 0) + sum(s.get("build_errors", {}).values()) >= BOUND
            nchk["N_ok" if ok else "N_bad"] += 1
            nchk["N_truncated" if r.get("truncated") else ("N_full_bound" if full else "N_short_no_trunc")] += 1
            nchk["N_vacuous"] += int(s.get("fired", 0) == 0)
            if not ok:
                problems.append(f"{r['rule_id']}: N row inconsistent")
            if not full and not r.get("truncated"):
                problems.append(f"{r['rule_id']}: N with worlds+build_errors < bound and not truncated")
        elif st == "OUT-OF-MODEL":
            nchk["OOM_with_reason" if r.get("oom_reason") else "OOM_no_reason"] += 1
        else:
            nchk[f"other:{st}"] += 1
            problems.append(f"{r['rule_id']}: status {st}")
    on_disk = sorted(p.name for p in wdir.glob(f"{TAG}_*.yml") if not p.name.endswith(".rules.yml")) \
        if wdir.exists() else []
    out = {"n_sample": len(sample), "rows": len(rows), "duplicates": dup, "missing": missing, "extra": extra,
           "status": dict(Counter(r["status"] for r in rows)),
           "status_by_stratum": {f"{h}|{s}": n for (h, s), n in
                                 Counter((by_rid[r["rule_id"]]["stratum"], r["status"]) for r in rows).items()},
           "oom_reasons": dict(Counter(r.get("oom_reason") for r in rows if r["status"] == "OUT-OF-MODEL")),
           "checks": dict(nchk), "witness_files_on_disk": len(on_disk),
           "orphan_witness_files": sorted(set(on_disk) - {f"{TAG}_{k}.yml" for k in files}),
           "witness_sha256": files, "replays": replays, "negative_controls": negs,
           "replay_summary": {"replayed": len(replays), "success": sum(x["ok"] for x in replays),
                              "files_unchanged": sum(x["file_unchanged"] for x in replays),
                              "neg_failed_as_expected": sum(x["failed_as_expected"] for x in negs)},
           "problems": problems}
    (HERE / "results" / "VERIFY_TOPUP.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(out["rows"], out["status"], out["checks"], "OOM:", out["oom_reasons"], "replay:", out["replay_summary"])
    print("problems:", len(problems))
    for p in problems[:40]:
        print("  ", p)


if __name__ == "__main__":
    main()
