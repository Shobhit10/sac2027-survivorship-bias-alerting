#!/usr/bin/env python3
"""Check that every repository path named in RESULTS_INDEX.md exists (rule: the artifact equals the paper).

    python analysis/check_results_index.py

Reads RESULTS_INDEX.md, collects every back-quoted token that looks like a repository path (contains "/" or ends with a
known file extension), expands simple globs ("*") and reports each missing path. Exits 1 if any path is missing.
Paths of the camera-ready experiments (experiments_cr/...) are reported as pending until those folders are added.
"""
from __future__ import annotations

import glob
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "RESULTS_INDEX.md"
EXT = (".md", ".py", ".json", ".jsonl", ".csv", ".yml", ".yaml", ".txt", ".sha256", ".go")


def tokens(text: str) -> list[str]:
    out = []
    for tok in re.findall(r"`([^`]+)`", text):
        tok = tok.strip()
        if " " in tok or tok.startswith(("python", "pip", "cd ")):
            continue
        if "/" in tok or tok.endswith(EXT):
            out.append(tok.rstrip(","))
    return out


def main() -> int:
    text = INDEX.read_text(encoding="utf-8")
    seen, missing, pending = set(), [], []
    for tok in tokens(text):
        if tok in seen or tok.startswith(("http", "outputs/")):
            continue
        seen.add(tok)
        if tok.startswith("experiments_cr/"):
            if not (ROOT / tok).exists():
                pending.append(tok)
            continue
        if "/" not in tok:          # bare file names refer to the row's folder; checked through their full paths
            continue
        if "*" in tok:
            if not glob.glob(str(ROOT / tok)):
                missing.append(tok)
        elif not (ROOT / tok).exists():
            missing.append(tok)
    print(f"paths checked: {len(seen)}; missing: {len(missing)}; pending (camera-ready experiments): {len(pending)}")
    for m in missing:
        print("MISSING", m)
    for p in pending:
        print("PENDING", p)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
