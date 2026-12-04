"""v1.6.1 copy of checker/v16/holdout3/dual.py: the same dual evaluation, with checker v1.6.1 added.

- v1.5 is loaded exactly as the holdouts did: `adapter.Checker("v1.5")` (checker/fuzz/_snapshots/v1.5).
- v1.6 (frozen, checker/v16/silencecheck) under the alias `silencecheck16`; v1.6.1 (checker/v161/silencecheck) under
  `silencecheck161`; both wrapped with adapter.Checker's API warn() mapping. Explicit identity (the case's) unless
  `contract=True` (then the shipped default contract inference: identity=None).
- The property is the frozen one (prop.check / attrib.attribute / prop.finalize); one oracle pass per case.
- Class attribution pinning (attrib.PINNING): the case's declared pinning labels (identity minus non-pinning).
"""
from __future__ import annotations

import copy
import importlib.util
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
V161 = os.path.dirname(HERE)
CHK = os.path.dirname(V161)
V16 = os.path.join(CHK, "v16")
ROOT = os.path.dirname(CHK)
FUZZ = os.path.join(CHK, "fuzz")
MM = os.path.join(CHK, "metamorphic")
if FUZZ not in sys.path:
    sys.path.insert(0, FUZZ)

EARLY_EXCL = {"oracle_error", "engine_error", "C3", "dup_key"}
SRC = {"source_key": "fuzz", "source_repo": "fuzz", "file_path": "fuzz/rules.yml"}


def load_alias(alias, pkg_dir):
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, os.path.join(pkg_dir, "__init__.py"),
                                                  submodule_search_locations=[pkg_dir])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


class APIChecker:
    """adapter.Checker.warn (API branch) for a silencecheck package loaded under an alias."""

    def __init__(self, alias, pkg_dir, spec, contract=False):
        self.sc = load_alias(alias, pkg_dir)
        self.api = sys.modules[alias + ".api"]
        self.version = self.sc.__version__
        self.spec = spec
        self.contract = contract

    def warn(self, expr, recs=(), identity=None):
        identity = identity or {"identity": ["instance", "pod"], "nonpinning": []}
        ids, nonpin = tuple(identity["identity"]), tuple(identity.get("nonpinning", ()))
        rule = {"expr": expr, "rule_id": "fuzz", "alert_name": "A", "labels": {}, **SRC}
        rr = []
        for i, r in enumerate(recs or ()):
            d = {"record": r["record"], "expr": r["expr"], "rule_id": f"rec{i}", **SRC}
            if r.get("labels"):
                d["labels"] = dict(r["labels"])
            rr.append(d)
        ident = None if self.contract else {"identity": ids, "nonpinning": nonpin, "instance_relabelled": False}
        kw = {"with_assurance": False} if self.version in ("0.1.6.1", "0.1.6.2") else {}   # v1.6.2: R3
        row = self.api.classify_rule(rule, rr, ident, **kw)
        level = row["level"]
        classes = list(row.get("classes") or [])
        ms = row.get("manifestations") or []
        row_pairs = set()
        if level == "L3":
            cs = {"H2" if c == "H2" else "H3" for c in classes}
            row_pairs = {(c, m) for c in cs for m in ms}
        pairs = {tuple(p) for p in row["warn_pairs"]}
        return {"level": level, "classes": classes, "subtype": row.get("l3_subtype"), "manifestations": ms,
                "pairs": pairs, "pairs_row": row_pairs, "per_hazard": True, "version": self.version,
                "unsupported": row.get("unsupported_features") or []}


def checkers(contract_variants=False):
    import adapter
    c15 = adapter.Checker("v1.5")
    assert c15.version == "0.1.5", c15.version
    c16 = APIChecker("silencecheck16", os.path.join(V16, "silencecheck"), "v1.6")
    assert c16.version == "0.1.6", c16.version
    # v1.6.2 (release/TESTS_V162_EDITS.md R3): the "v161" slot holds this copy's package, 0.1.6.2 in checker/v162
    c161 = APIChecker("silencecheck161", os.path.join(V161, "silencecheck"), "v1.6.1")
    assert c161.version == "0.1.6.2", c161.version
    out = [("v15", c15), ("v16", c16), ("v161", c161)]
    if contract_variants:
        out += [("v16c", APIChecker("silencecheck16", os.path.join(V16, "silencecheck"), "v1.6 default", True)),
                ("v161c", APIChecker("silencecheck161", os.path.join(V161, "silencecheck"), "v1.6.1 default", True))]
    return out


def safe_warn(chk, c):
    try:
        return chk.warn(c.expr_text(), c.rec_list(), c.identity())
    except Exception as exc:      # a checker crash is reported, not hidden (as pipeline.evaluate)
        return {"level": "checker_error", "classes": [], "subtype": None, "manifestations": [], "pairs": set(),
                "pairs_row": set(), "per_hazard": False, "version": chk.version,
                "unsupported": [f"{type(exc).__name__}: {exc}"]}


def derive(v0, w):
    """The verdict prop.check would have returned with warning w, from the neutral verdict (warn=None)."""
    if w["level"] == "unsupported" and not (v0["status"] == "excluded" and v0.get("excl") in EARLY_EXCL):
        return {"id": v0["id"], "status": "unsupported", "excl": None, "firing": 0, "hazards": [], "transients": 0,
                "nonhazard": {}, "warn_level": w["level"], "detail": ",".join(w["unsupported"])}
    v = copy.deepcopy(v0)
    v["warn_level"] = w["level"]
    return v


def pinning(c):
    ident = c.identity()
    np_ = set(ident.get("nonpinning") or ())
    return tuple(lab for lab in ident["identity"] if lab not in np_)


def evaluate2(cases, chks, workers=4, aligned=True):
    """({name: [(verdict, warn)]}, plans, oracle results): one oracle pass 2 and one pass 3 per case."""
    import attrib
    from oracle_client import case_json, run_batch
    from prop import Plan, check, finalize
    warns = {name: [safe_warn(chk, c) for c in cases] for name, chk in chks}
    plans = [Plan(c) for c in cases]
    res = run_batch([case_json(c, p.exprs, p.subs) for c, p in zip(cases, plans)], workers=workers)
    neutral = [check(c, p, r, None) for c, p, r in zip(cases, plans, res)]
    # pass 3 only where some checker keeps the case (an `unsupported` verdict drops the hazards)
    need = [i for i, v in enumerate(neutral)
            if v["hazards"] and any(warns[n][i]["level"] != "unsupported" for n, _ in chks)]
    frozen_pin = attrib.PINNING
    groups = defaultdict(list)
    for i in need:
        groups[pinning(cases[i]) if aligned else frozen_pin].append(i)
    try:
        for pin, idx in groups.items():
            attrib.PINNING = pin
            attrib.attribute([cases[i] for i in idx], [neutral[i] for i in idx], workers=workers)
    finally:
        attrib.PINNING = frozen_pin
    out = {}
    for name, _chk in chks:
        lst = []
        for i, v0 in enumerate(neutral):
            w = warns[name][i]
            v = derive(v0, w)
            finalize(v, w)
            lst.append((v, w))
        out[name] = lst
    return out, plans, res
