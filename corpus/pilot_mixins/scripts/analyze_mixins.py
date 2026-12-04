"""Run the pilot's analyze_corpus.py (unchanged logic) on the pilot_mixins corpus.

Usage: python -B scripts/analyze_mixins.py [--out DIR]
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import MIXINS_DIR, analyze_corpus  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(MIXINS_DIR))
    args = ap.parse_args()
    sys.argv = ["analyze_corpus.py", "--out", str(Path(args.out))]
    analyze_corpus.main()


if __name__ == "__main__":
    main()
