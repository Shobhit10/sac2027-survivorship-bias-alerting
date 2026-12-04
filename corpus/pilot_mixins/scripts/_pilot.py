"""Import the frozen pilot scripts (corpus/pilot/scripts) without modifying them.

Bytecode writing is disabled so that importing never creates
corpus/pilot/scripts/__pycache__ (the pilot directory is frozen).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True

MIXINS_DIR = Path(__file__).resolve().parent.parent          # corpus/pilot_mixins
CORPUS_DIR = MIXINS_DIR.parent                                # corpus
PILOT_DIR = CORPUS_DIR / "pilot"
PILOT_SCRIPTS = PILOT_DIR / "scripts"

if str(PILOT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(PILOT_SCRIPTS))

import common  # noqa: E402,F401
import fetch_sources  # noqa: E402,F401
import build_corpus  # noqa: E402,F401
import analyze_corpus  # noqa: E402,F401
import make_manifest  # noqa: E402,F401
