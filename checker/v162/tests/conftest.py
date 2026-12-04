import os
import sys
from pathlib import Path

# v1.6: the v1.5 tests were written for the v1.0-v1.5 default identity contract ("def"); they run under it unless
# the caller sets SILENCECHECK_CONTRACT (the shipped default is "exp", contract (iii); test_v16.py pins its own).
os.environ.setdefault("SILENCECHECK_CONTRACT", "def")

CHECKER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CHECKER))
