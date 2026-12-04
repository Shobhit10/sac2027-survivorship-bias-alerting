"""silencecheck: checker v0 for structural L3 resolution hazards in Prometheus alerting rules.

See ../CHECKER_V0_SPEC.md (specification), ../DECISIONS.md (interpretation decisions) and
../README.md (usage, design, limitations). v1.6: ../V16_REPORT.md, ../DECISIONS_v16.md. v1.6.1: ../v161/.
v1.6.2 (release candidate): ../v162/V162_REPORT.md, ../v162/DECISIONS_v162.md.
"""
from .config import DEFAULT_IDENTITY_LABELS, LEVELS, CLASSES  # noqa: F401
from .recording import RecordingIndex  # noqa: F401
from .analyzer import Analyzer, analyze_expr  # noqa: F401
from .api import API_VERSION, classify, classify_rule  # noqa: F401  (stable entry point, ../API.md)

__version__ = "0.1.6.2"  # v1.6.2 (release candidate): XG1, XW1, XV1, XA1 (checker/v162/DECISIONS_v162.md, D128-D132); v1.6.1: contract (iii) ownership from actual job values (F1) + assurance field (F2) (checker/v161/V161_REPORT.md); v1.6: XL1, XL2, XB1, XS1, XP1 + contract (iii) default (checker/v16/V16_REPORT.md); v1.5: holdout-1 fix XC2 (D107); v1.4: F_core + fuzzer convergence fixes (D83-D99); v1.3: K1-K12 (D66-D82); v1.2: D50-D65
