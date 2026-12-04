"""Import the frozen pilot scripts (corpus/pilot/scripts) without modifying them
(bytecode writing disabled so nothing is created inside the frozen pilot)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True

GH_DIR = Path(__file__).resolve().parent.parent              # corpus/github
CORPUS_DIR = GH_DIR.parent                                   # corpus
PILOT_DIR = CORPUS_DIR / "pilot"
MIXINS_DIR = CORPUS_DIR / "pilot_mixins"
PILOT_SCRIPTS = PILOT_DIR / "scripts"

if str(PILOT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(PILOT_SCRIPTS))

import common  # noqa: E402,F401
import build_corpus  # noqa: E402,F401
import analyze_corpus  # noqa: E402,F401
import make_manifest  # noqa: E402,F401
