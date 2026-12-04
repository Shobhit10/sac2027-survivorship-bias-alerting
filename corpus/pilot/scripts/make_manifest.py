"""Write MANIFEST.sha256 (sha256 + relative path of every file in the pilot directory).

Usage: python scripts/make_manifest.py [--out DIR]
Verify later with: python scripts/make_manifest.py --check
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PILOT_DIR  # noqa: E402

NAME = "MANIFEST.sha256"


def entries(root: Path):
    for p in sorted(root.rglob("*"), key=lambda x: x.relative_to(root).as_posix()):
        if p.is_file() and p.name != NAME and "__pycache__" not in p.parts:
            yield hashlib.sha256(p.read_bytes()).hexdigest(), p.relative_to(root).as_posix()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PILOT_DIR))
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    root = Path(args.out)
    lines = [f"{h}  {rel}" for h, rel in entries(root)]
    if args.check:
        old = (root / NAME).read_text(encoding="utf-8").splitlines()
        if old != lines:
            diff = set(old) ^ set(lines)
            raise SystemExit(f"MANIFEST mismatch ({len(diff)} differing lines), e.g. {sorted(diff)[:3]}")
        print(f"OK: {len(lines)} files match {NAME}")
        return
    (root / NAME).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {NAME} with {len(lines)} entries")


if __name__ == "__main__":
    main()
