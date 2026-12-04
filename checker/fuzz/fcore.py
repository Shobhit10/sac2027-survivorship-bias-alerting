"""F_core membership of a generated case, computed by the checker's own construct tagger
(`silencecheck/core.py`, rq2_theory/F_CORE.md), so the fuzzer and the checker cannot disagree on the fragment.

The live `checker/silencecheck` package is loaded under a private module name, so this works in a process that
has loaded another checker version (a snapshot) as `silencecheck`.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

CHECKER_DIR = Path(__file__).resolve().parent.parent
_NAME = "_fcore_silencecheck"
_pkg = None
SRC = {"source_key": "fuzz", "source_repo": "fuzz", "file_path": "fuzz/rules.yml"}


def _load():
    global _pkg
    if _pkg is None:
        if _NAME in sys.modules:
            _pkg = sys.modules[_NAME]
        else:
            d = CHECKER_DIR / "silencecheck"
            spec = importlib.util.spec_from_file_location(_NAME, d / "__init__.py", submodule_search_locations=[str(d)])
            mod = importlib.util.module_from_spec(spec)
            sys.modules[_NAME] = mod
            spec.loader.exec_module(mod)
            _pkg = mod
        importlib.import_module(_NAME + ".core")
        importlib.import_module(_NAME + ".tree")
    return _pkg


def tags(expr, recs=(), identity=("instance", "pod")):
    """(construct tags, out-of-core tags) of an expression text with recording rules [{record, expr, labels}]."""
    _load()
    import promql_parser as pp
    core = sys.modules[_NAME + ".core"]
    tree = sys.modules[_NAME + ".tree"]
    RI = sys.modules[_NAME].RecordingIndex
    idx = RI([{"record": r["record"], "expr": r["expr"], "rule_id": f"rec{i}", **SRC,
               **({"labels": dict(r["labels"])} if r.get("labels") else {})} for i, r in enumerate(recs or ())])
    conv = tree.Converter(idx, sorted(identity), SRC["source_key"], SRC["source_repo"], SRC["file_path"],
                          name_matchers=True, name_regex_strict=True)
    root = conv.convert(pp.parse(expr))
    t = core.constructs(root, identity)
    return t, sorted(x for x in t if x in core.CORE_EXCLUDED)


def case_tags(case):
    ident = tuple(case.identity()["identity"])
    return tags(case.expr_text(), case.rec_list(), ident)
