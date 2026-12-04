"""Thin adapter between the fuzzer and the checker under test.

`Checker(path)` loads the `silencecheck` package found in `path` (a frozen snapshot under `_snapshots/` or the
live `checker/` directory) and exposes `warn(expr, recs, identity)`:

    {"level", "classes", "subtype", "manifestations", "pairs", "pairs_strict", "version", "unsupported"}

- `pairs` is Warn(r) of T2: one (class, manifestation) pair per hazard path (API.md `warn_pairs`, v1.3); for
  v1.2, which has no `warn_pairs`, the identical computation over the analyzer's hazard list (`Analyzer.last`).
- `pairs_row` is the lenient row view: the classes (H3-fallback counts as H3) crossed with the manifestations.

Entry point used: `silencecheck.api.classify` when the package has it (v1.3, API.md); otherwise the
`Analyzer(...).analyze_rule(...)` call of run_checker.py (v1.2). Only one checker version can be loaded per
process (both are named `silencecheck`).
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER_DIR = HERE.parent
SNAPSHOTS = HERE / "_snapshots"
M_ALIAS = {"L3a": "M-persist", "L3b": "M-vanish"}
SRC = {"source_key": "fuzz", "source_repo": "fuzz", "file_path": "fuzz/rules.yml"}


def resolve_path(spec):
    """'v1.2' -> frozen snapshot; 'live' -> ../silencecheck; anything else is a directory."""
    if spec in (None, "", "live"):
        return CHECKER_DIR
    p = SNAPSHOTS / spec
    if p.exists():
        return p
    return Path(spec)


class Checker:
    def __init__(self, spec="v1.2", use_api=True):
        path = resolve_path(spec)
        if "silencecheck" in sys.modules and getattr(sys.modules["silencecheck"], "__file__", "") and \
                Path(sys.modules["silencecheck"].__file__).resolve().parent.parent != path.resolve():
            raise RuntimeError("another silencecheck is already loaded in this process")
        sys.path.insert(0, str(path))
        self.sc = importlib.import_module("silencecheck")
        self.path = path
        self.spec = spec
        self.version = getattr(self.sc, "__version__", "?")
        self.api = None
        if use_api:
            try:
                self.api = importlib.import_module("silencecheck.api")
            except ImportError:
                self.api = None
        from silencecheck import Analyzer, RecordingIndex  # noqa: E402
        self._Analyzer, self._RI = Analyzer, RecordingIndex

    def describe(self):
        return {"spec": self.spec, "path": str(self.path), "version": self.version,
                "entry": "silencecheck.api.classify" if self.api else "Analyzer.analyze_rule (run_checker.py)"}

    def _recs(self, recs):
        out = []
        for i, r in enumerate(recs or ()):
            d = {"record": r["record"], "expr": r["expr"], "rule_id": f"rec{i}", **SRC}
            if r.get("labels"):
                d["labels"] = dict(r["labels"])
            out.append(d)
        return out

    def warn(self, expr, recs=(), identity=None):
        identity = identity or {"identity": ["instance", "pod"], "nonpinning": []}
        ids, nonpin = tuple(identity["identity"]), tuple(identity.get("nonpinning", ()))
        rule = {"expr": expr, "rule_id": "fuzz", "alert_name": "A", "labels": {}, **SRC}
        strict = None
        if self.api is not None and hasattr(self.api, "classify_rule"):
            row = self.api.classify_rule(rule, self._recs(recs),
                                         {"identity": ids, "nonpinning": nonpin, "instance_relabelled": False})
        else:
            an = self._Analyzer(ids, self._RI(self._recs(recs)), nonpinning=nonpin, instance_relabelled=False)
            row = an.analyze_rule(rule)
            last = getattr(an, "last", None)
            if last and row["level"] == "L3":
                strict = set()
                for h in last[1].hazards:
                    c = "H2" if h.cls == "H2" else "H3"
                    for s in h.subtypes:
                        strict.add((c, M_ALIAS.get(s, s)))
                    if h.cls == "H3-fallback":
                        strict.add(("H3", "M-fallback"))
        level = row["level"]
        classes = list(row.get("classes") or [])
        ms = row.get("manifestations")
        if ms is None:
            sub = row.get("l3_subtype")
            ms = [M_ALIAS.get(x, x) for x in sub.split("+")] if sub else []
            if "H3-fallback" in classes:
                ms.append("M-fallback")
        pairs = set()
        if level == "L3":
            cs = {"H2" if c == "H2" else "H3" for c in classes}
            pairs = {(c, m) for c in cs for m in ms}
        row_pairs = pairs
        # Warn(r) of T2 = the per-hazard pairs (API.md `warn_pairs`, v1.3). For v1.2 the same computation is done
        # over Analyzer.last (identical to api.warn_pairs); the row cross product is kept as a lenient view.
        if row.get("warn_pairs") is not None:
            strict = {tuple(p) for p in row["warn_pairs"]}
        if strict is not None:
            pairs = strict
        return {"level": level, "classes": classes, "subtype": row.get("l3_subtype"), "manifestations": ms,
                "pairs": pairs, "pairs_row": row_pairs, "per_hazard": strict is not None, "version": self.version,
                "unsupported": row.get("unsupported_features") or []}
