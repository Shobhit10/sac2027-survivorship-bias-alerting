"""Protection replay: does `keep_firing_for` prevent the witnessed false resolution, or only delay it?

    python scripts\\protection_replay.py [--workers 6] [--kff 5m 10m]

For every L3 union rule with a confirmed promtool witness (checker/results/v14f/<c>_witness.jsonl), copy the witness's
rule file and hazard test into raw/protection_replay/kff<d>/<rule_id>/, set `keep_firing_for: <d>` on the witness
alert (keeping a longer existing value), drop the original per-minute expectations, and assert with promtool
3.15.0 that (1) the alert is RESOLVED (exp_alerts: []) at the end of the witness window, while the injected loss
and the hidden fault both persist (the witness's hazard input is unchanged), and (2) one minute before
t_resolve + kff the alert is still firing (an `exp_alerts: []` assertion there must fail with a `got:` list).
(1) and (2) together mean: `keep_firing_for` holds the alert for exactly its duration, then the false resolution
happens anyway. Rules whose window ends before t_resolve + kff are reported as `window_too_short`, not run.

Output: raw/protection_replay/results_kff<d>.jsonl and raw/protection_replay/summary.json.
"""
from __future__ import annotations

import os

import argparse
import collections
import concurrent.futures as cf
import json
import re
import shutil
import subprocess
from pathlib import Path

import yaml

LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
ROOT = BASE.parent
OUT = BASE / "raw" / "protection_replay"
PROMTOOL = Path(os.environ.get("PROMTOOL", "promtool"))
CORPORA = ("pilot", "pilot_mixins", "github")


def minutes(d):
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", str(d))
    if not m or not any(m.groups()):
        raise ValueError(d)
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 60 + mi + s / 60


def prepare(r, w, kff):
    wf = Path(w["witness_file"])
    tdoc = yaml.load(wf.read_text(encoding="utf-8"), Loader=LOADER)
    rules_name = tdoc["rule_files"][0]
    rdoc = yaml.load((wf.parent / rules_name).read_text(encoding="utf-8"), Loader=LOADER)
    alert = f"W{r['rule_id']}"
    found = False
    for g in rdoc["groups"]:
        for rule in g["rules"]:
            if rule.get("alert") == alert:
                found = True
                old = rule.get("keep_firing_for")
                if not old or minutes(old) < minutes(kff):
                    rule["keep_firing_for"] = kff
    if not found:
        return None, "alert_not_found"
    end = int(w["timeline"]["end"])
    if end < int(w["t_resolve"]) + minutes(kff):
        return None, "window_too_short"
    hz = [t for t in tdoc["tests"] if t.get("name") == "hazard"]
    if not hz:
        return None, "no_hazard_test"
    t = dict(hz[0])
    t.pop("promql_expr_test", None)
    t["alert_rule_test"] = [{"eval_time": f"{end}m", "alertname": alert, "exp_alerts": []}]
    d = OUT / f"kff{kff}" / r["rule_id"]
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    (d / "rules.yml").write_text(yaml.safe_dump(rdoc, sort_keys=False, allow_unicode=True, width=10_000),
                                 encoding="utf-8", newline="\n")
    test = {k: v for k, v in tdoc.items() if k not in ("tests", "rule_files")}
    test["rule_files"] = ["rules.yml"]
    test["tests"] = [t]
    (d / "test.yml").write_text(yaml.safe_dump(test, sort_keys=False, allow_unicode=True, width=10_000),
                                encoding="utf-8", newline="\n")
    return d, None


def promtool_test(d, name):
    p = subprocess.run([str(PROMTOOL), "test", "rules", name], cwd=d, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout + p.stderr).strip()


def run(r, w, kff):
    d, why = prepare(r, w, kff)
    base = {"rule_id": r["rule_id"], "corpus": r["corpus"], "alert_name": r["alert_name"], "kff": kff,
            "t_loss": w.get("t_loss"), "t_resolve": w.get("t_resolve"), "end": w["timeline"]["end"],
            "observed_manifestation": w.get("observed_manifestation")}
    if d is None:
        return {**base, "status": why}
    rc_end, out_end = promtool_test(d, "test.yml")
    # hold check: one minute before t_resolve + kff the alert must still be firing, so expecting [] must FAIL
    doc = yaml.load((d / "test.yml").read_text(encoding="utf-8"), Loader=LOADER)
    t_hold = int(w["t_resolve"] + minutes(kff) - 1)
    doc["tests"][0]["alert_rule_test"][0]["eval_time"] = f"{t_hold}m"
    (d / "test_hold.yml").write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=10_000),
                                     encoding="utf-8", newline="\n")
    rc_hold, out_hold = promtool_test(d, "test_hold.yml")
    held = rc_hold == 1 and "got:" in out_hold
    if rc_end == 0 and held:
        status = "held_then_falsely_resolved"
    elif rc_end == 0:
        status = "falsely_resolved_hold_unverified"
    else:
        status = "not_resolved_or_error"
    return {**base, "status": status, "exit_end": rc_end, "exit_hold": rc_hold, "t_hold_check": t_hold,
            "out": out_end[-600:] if rc_end else ""}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--kff", nargs="+", default=["5m", "10m"])
    args = ap.parse_args()
    union = [json.loads(x) for x in open(BASE / "raw" / "corpus" / "union_rules.jsonl", encoding="utf-8")]
    wit = {}
    for c in CORPORA:
        for x in open(ROOT / "checker" / "results" / "v14f" / f"{c}_witness.jsonl", encoding="utf-8"):
            x = json.loads(x)
            wit[(c, x["rule_id"])] = x
    todo = [(r, wit[(r["corpus"], r["rule_id"])]) for r in union
            if r["level"] == "L3" and r["witness_confirmed"]]
    OUT.mkdir(parents=True, exist_ok=True)
    summary = {"promtool": subprocess.run([str(PROMTOOL), "--version"], capture_output=True,
                                          text=True).stdout.splitlines()[0], "rules": len(todo)}
    for kff in args.kff:
        with cf.ThreadPoolExecutor(args.workers) as ex:
            res = list(ex.map(lambda rw: run(rw[0], rw[1], kff), todo))
        with open(OUT / f"results_kff{kff}.jsonl", "w", encoding="utf-8", newline="\n") as fh:
            for x in res:
                fh.write(json.dumps(x, ensure_ascii=False) + "\n")
        summary[f"kff{kff}"] = {
            "status": collections.Counter(x["status"] for x in res),
            "by_manifestation": collections.Counter(f"{x['observed_manifestation']}:{x['status']}" for x in res),
        }
        keep = set(json.loads((BASE / "raw" / "analysis" / "results.json").read_text(encoding="utf-8"))
                   .get("top10", [])) if (BASE / "raw" / "analysis" / "results.json").exists() else set()
        for d in (OUT / f"kff{kff}").iterdir():  # keep only the top-10 replay dirs (all are regenerable)
            if d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)
        print(kff, summary[f"kff{kff}"])
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
