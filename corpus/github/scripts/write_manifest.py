"""Write / check github/MANIFEST.sha256 with the pilot's make_manifest.py (imported, unchanged).

Usage: python -B scripts/write_manifest.py [--check]
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import GH_DIR, make_manifest  # noqa: E402

if __name__ == "__main__":
    check = "--check" in sys.argv[1:]
    sys.argv = ["make_manifest.py", "--out", str(GH_DIR)] + (["--check"] if check else [])
    make_manifest.main()
