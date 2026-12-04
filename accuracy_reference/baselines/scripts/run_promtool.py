"""Run `promtool check rules --lint=all --lint-fatal` (Prometheus 3.15.0) on every generated rule file, one process
per file so that each verdict maps to exactly one rule.

    python scripts\\run_promtool.py [--promtool PATH] [--workers 8]

Output: raw/promtool/check_rules.jsonl (rule_id, corpus, exit code, stdout, stderr) and raw/promtool/summary.json.
Exit codes (promtool): 0 = valid and lint-clean, 1 = invalid rule file, 3 = lint problem with --lint-fatal.
"""
from __future__ import annotations

import os

import argparse
import collections
import concurrent.futures as cf
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
DEFAULT_PROMTOOL = Path(os.environ.get("PROMTOOL", "promtool"))
CMD = ["check", "rules", "--lint=all", "--lint-fatal"]


def run_one(promtool, row):
    p = subprocess.run([str(promtool), *CMD, row["rulefile"]], cwd=BASE / "raw", capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return {"rule_id": row["rule_id"], "corpus": row["corpus"], "rulefile": row["rulefile"], "exit": p.returncode,
            "stdout": p.stdout.strip(), "stderr": p.stderr.strip()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--promtool", default=str(DEFAULT_PROMTOOL))
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    rows = [json.loads(x) for x in open(BASE / "raw" / "corpus" / "union_rules.jsonl", encoding="utf-8")]
    ver = subprocess.run([args.promtool, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    out_dir = BASE / "raw" / "promtool"
    out_dir.mkdir(parents=True, exist_ok=True)
    with cf.ThreadPoolExecutor(args.workers) as ex:
        res = list(ex.map(lambda r: run_one(args.promtool, r), rows))
    with open(out_dir / "check_rules.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for r in res:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    summary = {"promtool": ver, "command": "promtool " + " ".join(CMD) + " <rulefile>  (cwd = baselines/raw)",
               "files": len(res), "exit_codes": dict(collections.Counter(r["exit"] for r in res))}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
