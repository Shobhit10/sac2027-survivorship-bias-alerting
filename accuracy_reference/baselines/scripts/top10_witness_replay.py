"""Re-run the promtool witnesses of the top-10 L3 rules that no tool flags (BASELINE_LINTERS.md §5).

    python scripts\\top10_witness_replay.py

Reads raw/analysis/results.json (top10) and checker/results/v14f/<c>_witness.jsonl; runs
`promtool test rules <witness>.yml` (Prometheus 3.15.0) in the witness directory, unchanged.
Output: raw/top10/witness_replay.jsonl (exit code, promtool output, witness metadata).
"""
from __future__ import annotations

import os

import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
ROOT = BASE.parent
PROMTOOL = Path(os.environ.get("PROMTOOL", "promtool"))
CORPORA = ("pilot", "pilot_mixins", "github")


def main():
    top = json.loads((BASE / "raw" / "analysis" / "results.json").read_text(encoding="utf-8"))["top10"]
    wit = {}
    for c in CORPORA:
        for x in open(ROOT / "checker" / "results" / "v14f" / f"{c}_witness.jsonl", encoding="utf-8"):
            x = json.loads(x)
            wit[x["rule_id"]] = x
    out = BASE / "raw" / "top10"
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "witness_replay.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for rid in top:
            w = wit[rid]
            wf = Path(w["witness_file"])
            p = subprocess.run([str(PROMTOOL), "test", "rules", wf.name], cwd=wf.parent, capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
            rec = {"rule_id": rid, "alert_name": w["alert_name"], "witness_file": str(wf.relative_to(ROOT)),
                   "promtool_exit": p.returncode, "promtool_output": (p.stdout + p.stderr).strip(),
                   "t_loss": w.get("t_loss"), "t_resolve": w.get("t_resolve"), "timeline": w.get("timeline"),
                   "entities_bad": w.get("entities_bad"), "entities_deleted": w.get("entities_deleted"),
                   "K": w.get("K"), "observed_manifestation": w.get("observed_manifestation"),
                   "target_class": w.get("target_class"), "l3_instance": w.get("l3_instance"),
                   "pre_samples": w.get("pre_samples")}
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(rid, w["alert_name"], "exit", p.returncode)


if __name__ == "__main__":
    main()
