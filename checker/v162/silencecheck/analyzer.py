"""Checker v0: direction calculus, gates, level/class assignment (spec sections 2-4 + addendum).

Two passes over the converted rule tree:
- `av(node)`: abstract value of every sub-expression (identity labels, direction set with causes,
  pooling, membership effects, lower bound, fallback information);
- `resolve(node)`: walks the alert's *output path* (the nodes whose elements become alert
  instances) and records how an admissible deletion can resolve an instance while the input
  selectors still return data (hazards H3 / H2 / H3-fallback, subtypes L3a / L3b).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import promql_parser as pp

from .absval import (AV, D, DOWN, EMPTY, FALLBACK, NOCAUSE, NONNEG, POOL, UP, d_both, d_causes,
                     d_empty, d_flip, d_str, d_union, lo_max, lo_positive, merge)
from .config import (ABSENCE_FNS, CMP_OPS, CONST_FNS, DEFAULT_IDENTITY_LABELS, DEFAULT_INSTANCE_RELABELLED,
                     DEFAULT_NONPINNING_LABELS, FAMILY_SUFFIXES,
                     FLIP_CMP, HISTOGRAM_FNS, KNOWN_FNS, MONOTONE_FNS, NATIVE_HIST_FNS,
                     NEGATIVE_DOMAIN_FNS, NONMONOTONE_FNS, RANGE_COUNTER_FNS, RANGE_FNS,
                     RANGE_INHERIT_FNS, RANGE_PRESENCE_FNS, SCRAPER_BOTH, SCRAPER_DOWN, SCRAPER_SYNTHETIC,
                     SET_OPS, SIGN_CHANGING_FNS, SUPPORTED_AGGS, TIME_OF_FNS,
                     UNSUPPORTED_AGGS, UNSUPPORTED_FNS)
from .core import out_of_core
from .tree import Converter, walk, walk_local

ELEMENT_FNS = MONOTONE_FNS | NONMONOTONE_FNS | {"label_replace", "label_join", "info", "timestamp"}
# Identity labels that name a role or port inside an entity rather than a unique entity.
WEAK_IDENTITY = frozenset({"container", "endpoint"})
MAX_DESC = 220
MAX_PATH = 900


def fmt(v):
    if v is None:
        return "?"
    if isinstance(v, str):
        return v
    if math.isfinite(v) and float(v).is_integer() and abs(v) < 1e15:
        return str(int(v))
    return f"{v:g}"


def family(name):
    if not name:
        return "{...}"
    if ":" in name:
        parts = name.split(":")
        return parts[1] if len(parts) >= 2 and parts[1] else name
    for suf in FAMILY_SUFFIXES:
        if name.endswith(suf) and len(name) > len(suf):
            return name[: -len(suf)]
    return name


def holds(x, op, t):
    return {">": x > t, ">=": x >= t, "<": x < t, "<=": x <= t, "==": x == t, "!=": x != t}[op]


def arith(op, x, y):
    try:
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op == "/":
            return x / y if y != 0 else (math.copysign(math.inf, x) if x != 0 else math.nan)
        if op == "%":
            return math.fmod(x, y) if y != 0 else math.nan
        if op == "^":
            return x ** y
        if op == "atan2":
            return math.atan2(x, y)
    except (OverflowError, ValueError, ZeroDivisionError):
        return None
    return None


def short(desc):
    return desc if len(desc) <= MAX_DESC else desc[: MAX_DESC - 1] + "…"


@dataclass
class Hazard:
    cls: str            # H3 | H2 | H3-fallback
    subtypes: set       # {"L3a", "L3b"}
    comparator: str
    path: str
    gate: str | None = None
    node: object = None   # comparison/aggregation node that carries the hazard (used by v1 witnesses)
    partners: tuple = ()  # D47: (matching node, partner side node) pairs whose loss resolves the alert
    fb: bool = False      # v1.6.1 XF1: the manifestation is M-fallback (an H2 gate closing over a fallback leaf)


@dataclass
class Res:
    hazards: list = field(default_factory=list)
    absence: bool = False
    pooled_rel: bool = False
    comparators: list = field(default_factory=list)
    explain: list = field(default_factory=list)
    fb_masks: bool = False
    fb_sides: set = field(default_factory=set)

    def add(self, other):
        self.hazards += other.hazards
        self.absence = self.absence or other.absence
        self.pooled_rel = self.pooled_rel or other.pooled_rel
        self.comparators += other.comparators
        self.explain += other.explain
        self.fb_masks = self.fb_masks or other.fb_masks
        self.fb_sides |= other.fb_sides
        return self


class _State:
    def __init__(self):
        self.memo = {}
        self.agg_pools = {}     # D107: id(aggregation node) -> whether that aggregation itself pools
        self.pooled_aggs = []
        self.flags = set()
        self.notes = []
        self.unsupported = set()
        self.out_of_core = []
        self.scrape_model = False

    def note(self, s):
        if s not in self.notes:
            self.notes.append(s)


TEMPLATE_VALUE = ("$value", ".Value")
# v1.2 fixes of the T2 discharge (rq2_theory/T2_DISCHARGE.md §5; DECISIONS D50-D64). Each one can be switched
# off for ablation (`Analyzer(fixes=...)`); with none the analyzer reproduces v1.1.
V12_FIXES = ("I", "C1b", "U", "O", "A", "S", "R", "Vi", "Vii", "T", "N", "Q", "B", "AT", "C3")
# v1.3 fixes of the v1.2 re-discharge (T2_DISCHARGE.md §10.2, gaps K1-K12; DECISIONS D67-D79). With
# `fixes=V12_FIXES` the analyzer reproduces v1.2.
V13_FIXES = ("K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9", "K10", "K11", "K12", "N2")
# v1.4 (convergence loop against the differential fuzzer, checker/fuzz/FUZZ_REPORT.md "Convergence"; DECISIONS
# D83+): fixes of the fuzzer mechanisms inside F_core. With `fixes=V12_FIXES + V13_FIXES` the analyzer
# reproduces v1.3.
#   FN1  (D86) a vector match between different selectors is a filter (FORMAL_MODEL A29)
#   FN2  (D87) constant clamp_max/clamp/round bounds in the lower-bound calculus
#   FN3  (D88) a partner in the vector threshold: M-persist (L3a), also next to a kept-side partner
#   FK2  (D89) a constant fallback stands in for a lost element only where the element has no labels
#   FN6  (D90) a constant fallback does not hide the identity labels of the operand it backs up
#   FN8  (D91) a fallback reached by one operand alone has no known side
#   FN11 (D92) a gate side with an unpinned join partner closes the gate (H2)
#   FN12 (D93) a per-target aggregation output whose elements a pooled/unpinned partner removes (M-vanish)
#   FN13 (D94) a constant `or` fallback inside an `unless` gate appears when its branch empties (H2)
#   FN14 (D95) a constant `or on()` fallback is dropped when its other branch gains an element
#   FN15 (D96) nested constant fallbacks: the inner one always provides the element
#   FN16 (D97) a constant `or on()` fallback of a keyed branch appears when the branch empties
#   XC1  (D101) exact class: an `and`/`unless` gate below a comparison or an entity-local aggregation is inside the
#        pre-threshold value; its closing removes the pre-threshold element (H2 with M-vanish as well as M-persist;
#        fuzz/attrib.py rule G1)
V14_FIXES = ("FN1", "FN2", "FN3", "FK2", "FN6", "FN8", "FN11", "FN12", "FN13", "FN14", "FN15", "FN16", "XC1")
# v1.5 (holdout 1 of the pre-registered fuzzing protocol; DECISIONS D106+):
#   XC2  (D107) XC1 tests the aggregation's own pooling, not the pooled flag inherited from its input (ceH02)
#   XC3  (D109) the scrape-failure model (D52) also counts scrape-produced series read inside absent()
#   XC4  (D110) an element that appears because an `and` gate side gained its match is gate class (H2)
V15_FIXES = ("XC2", "XC3", "XC4")
# v1.6 (post-hoc findings of the R0-response tasks; checker/v16/INVENTORY.md, DECISIONS_v16.md):
#   XL1  a pooling aggregation over vector-match elements whose partner other entities supply: the group can lose
#        all its own carriers while the partner survives (M-vanish; E3b s73021953, the N23 shape the CORE tag missed)
#   XL2  the carrier of a one-to-one match that drops every pinning label: its own loss removes an unpinned key
#        ("own" end point: H3 as well as H2; G-formal E5 (c))
#   XB1  a gate below a top-level `bool` comparison removes the compared element (M-vanish; G-formal E5 (b))
#   XS1  the self-join exemption needs window containment and the sample need (R4; scenario checker/v16/selfjoin)
#   XP1  a selector with equality matchers on pinning labels reads one target: no pooling (evalset E031, precision)
#   XU1  a series whose identity labels hold a whole composite key (contract (iii): `instance` and `job`) is per
#        target (`_strong`): its own filter removes elements, its loss is a presence gate (H2) (found in the deltas)
V16_FIXES = ("XL1", "XL2", "XB1", "XS1", "XP1", "XU1")
# v1.6.1 (G-formal follow-up, rq2_theory/v2/SYN_REPAIR.md; checker/v161/PREREG_V161.md Amendment A1):
#   XT1  repaired T-SYN: the scrape-failure model of scraper-synthetic selectors applies in every rule that reads one
#        (synthetic-only rules too; R1, R2), not only when the rule also reads scrape-produced series (D52/XC3 switch)
#   XF1  corrected W3 item 3: a spine gate that can close while a leaf below it holds through a fallback whose value
#        satisfies (or may satisfy) the leaf's comparison gives (H2, M-fallback) (R5)
V161_FIXES = ("XT1", "XF1")
# v1.6.2 (release candidate; B4 of checker/v161_release, defects D1-D3; checker/v162/DECISIONS_v162.md D128-D130):
#   XG1  (D1) a constant `or` fallback also stands in for an operand grouped only by labels that no series is
#        guaranteed to carry (not an identity label of the contract, not `job`): such a group is label-less where the
#        series lack those labels (N20 residual; `(group by (team) (q) or vector(0)) > 0.5`)
#   XW1  (D2) a vector-match partner that is a pooling `without` aggregation still carrying pinning labels (other
#        than `instance`) is pooled as well as per-target (A_core rule S: `without` over a carried identity label
#        pools)
#   XV1  (D3) an operand held by a constant fallback on the non-violated side, compared with a vector threshold that
#        can move across it, resolves through the fallback (M-fallback) (`(sum(x) or vector(0)) < sum(y)`)
# Further fixes of this release candidate are appended here (one tag each, ablatable) until the final freeze.
#   XA1  (D132; conformance_v2 CV-3, also CV-1/CV-2 under the legacy contract) the legacy 12-label default no longer
#        rests on premise C1a (every scrape-produced series carries every identity label): besides the C1a reading,
#        the rule is analysed with only the labels every series is known to carry as identity labels (`instance`,
#        plus identity labels that matchers on every selector force to be present) and the hazards of both readings
#        are warned (`sum by (pod) (x) >= 150` over series without `pod` is one label-less pooled group)
V162_FIXES = ("XG1", "XW1", "XV1", "XA1")
LEGACY_IDENTITY = frozenset(DEFAULT_IDENTITY_LABELS)
LEGACY_NONPINNING = frozenset(DEFAULT_NONPINNING_LABELS)   # XA1 applies to the exact legacy configuration only
ALL_FIXES = V12_FIXES + V13_FIXES + V14_FIXES + V15_FIXES + V16_FIXES + V161_FIXES + V162_FIXES
# D84: the calculus (`Analyzer()`, `analyze_expr`) analyses all of F; the checker's entry points (`api.classify*`,
# run_checker.py) add CORE, which makes rules with constructs outside F_core (rq2_theory/F_CORE.md) unsupported.
CHECKER_FIXES = ALL_FIXES + ("CORE",)
# K9 (D75): series written by alerting rules; FORMAL_MODEL §2.1 expands recording rules only
ALERT_SERIES = frozenset({"ALERTS", "ALERTS_FOR_STATE"})
# K7 (D73): element functions that map 0 to 0 and 1 to 1, so a 0/1 value that can only drop stays one
BIN01_FNS = frozenset({"round", "floor", "ceil", "sqrt", "sgn"})
# K6 (D72): element functions whose value is non-decreasing in their parameter arguments
PARAM_INCREASING_FNS = frozenset({"clamp_min", "clamp_max", "clamp", "histogram_quantile"})


def templated_labels(labels, query=True):
    """S-key (DECISIONS D61): a rule label whose template reads the value (`$value`, `.Value`) or the
    database (`query`) makes the alert key depend on data, not only on the output labels."""
    import re
    for v in (labels or {}).values():
        s = str(v)
        if any(t in s for t in TEMPLATE_VALUE):
            return True
        if not query:
            continue
        for body in re.findall(r"\{\{(.*?)\}\}", s, flags=re.S):
            if re.search(r"(^|[\s(|])query(\s|$|\")", body):
                return True
    return False


class Analyzer:
    def __init__(self, identity=DEFAULT_IDENTITY_LABELS, index=None, nonpinning=DEFAULT_NONPINNING_LABELS,
                 instance_relabelled=DEFAULT_INSTANCE_RELABELLED, fixes=ALL_FIXES, composite=None):
        self.identity = frozenset(identity)
        self.index = index
        self.fx = frozenset(fixes)
        if "C1b" not in self.fx:
            nonpinning, instance_relabelled, composite = (), False, None
        # v1.6: composite identity keys {label: co-labels}: the label pins a target only together with its
        # co-labels (e.g. {"pod": ("namespace",)}). A relabelled `instance` is the composite {"instance": ("job",)}.
        comp = {k: frozenset(v) for k, v in (composite or {}).items() if k in self.identity}
        if instance_relabelled:
            comp["instance"] = comp.get("instance", frozenset()) | {"job"}
        self.composite = comp
        self.nonpin = frozenset(nonpinning) | frozenset(comp)
        self.instance_relabelled = bool(instance_relabelled)
        self._args = (tuple(nonpinning), {k: tuple(v) for k, v in (composite or {}).items()})   # v1.6.2 XA1
        self.st = _State()

    def _pins(self, labs, ids):
        """C1b (D51): does a key holding the labels `labs` tie an element of a series with identity labels
        `ids` to one target? Non-pinning labels never do; a relabelled `instance` only together with `job`;
        v1.6: a composite label only together with its co-labels."""
        hit = frozenset(labs) & frozenset(ids)
        if hit - self.nonpin:
            return True
        labs = frozenset(labs)
        return any(lab in hit and co <= labs for lab, co in self.composite.items())

    # ================================================================================== API ====
    def analyze_rule(self, rule):
        try:
            core = self.analyze(rule["expr"], rule.get("source_key"), rule.get("source_repo"),
                                rule.get("file_path"))
        except Exception as exc:  # keep corpus runs going; surfaced as unsupported + note
            core = self._parse_failure(f"checker error: {type(exc).__name__}: {exc}")
            core["unsupported_features"] = ["checker_error"]
        if "B" in self.fx and templated_labels(rule.get("labels"), query="Q" in self.fx):
            # D61/D62: the alert key depends on data (S-key fails): outside F, so unsupported
            core["level"], core["l3_subtype"], core["classes"] = "unsupported", None, []
            core["unsupported_features"] = sorted(set(core["unsupported_features"]) | {"templated_label"})
        out = {
            "rule_id": rule.get("rule_id"),
            "source": rule.get("source_key"),
            "alert_name": rule.get("alert_name"),
        }
        out.update(core)
        out["file_path"] = rule.get("file_path")
        out["group_name"] = rule.get("group_name")
        out["origin_mixin"] = rule.get("origin_mixin")
        out["expr_family_key"] = rule.get("expr_family_key")
        out["expr"] = rule["expr"]
        return out

    def analyze(self, expr, source_key=None, source_repo=None, file_path=None):
        self.st = _State()
        conv = Converter(self.index, sorted(self.identity), source_key, source_repo, file_path,
                         name_matchers="N" in self.fx, name_regex_strict="N2" in self.fx)
        try:
            root = conv.convert(pp.parse(expr))
        except Exception as exc:
            return self._parse_failure(str(exc))
        self._scan_unsupported(root)
        self.st.out_of_core = out_of_core(root, self.identity)
        if "CORE" in self.fx:
            # D84: constructs outside F_core (rq2_theory/F_CORE.md) are unsupported
            self.st.unsupported.update(f"out_of_core:{t}" for t in self.st.out_of_core)
        for e in conv.expansions:
            if "B" in self.fx and (e.get("scope") in ("unresolved", "cycle") or e.get("n_used") == 0):
                # D62: a recording rule whose definition is unknown is outside F (T2 view = level)
                self.st.unsupported.add("recording_rule_name_inferred")
        names = [x.name for x in walk(root) if x.kind == "sel"] + \
                [x.sel.name for x in walk(root) if x.kind == "rec" and not x.defs]
        absent_only = {id(y) for x in walk(root) if x.kind == "call" and x.fname in ABSENCE_FNS
                       for y in walk(x)}
        present = [x.name for x in walk(root) if x.kind == "sel" and id(x) not in absent_only]
        # D52: a scrape failure loses something only if the rule also reads scrape-produced series (outside
        # absent(), whose argument contributes no surviving support)
        self.st.scrape_model = "U" in self.fx and any(nm in SCRAPER_SYNTHETIC for nm in names) and \
            any(nm not in SCRAPER_SYNTHETIC for nm in present)
        if "XC3" in self.fx and not self.st.scrape_model and any(nm in SCRAPER_SYNTHETIC for nm in names) and \
                any(nm not in SCRAPER_SYNTHETIC for nm in names):
            # D109 (XC3, bug hunt 2): an absent() argument is support (§2.1); when the rule reads scrape-produced
            # series only inside absent(), a scrape failure still moves the synthetic series it reads
            self.st.scrape_model = True
        if "XT1" in self.fx and "U" in self.fx and any(nm in SCRAPER_SYNTHETIC for nm in names):
            # v1.6.1 XT1 (A_core v2c T-SYN): a scrape failure moves every synthetic series it reads, in every rule
            self.st.scrape_model = True
        res = self.resolve(root, under_cmp=False, top=True)
        r0 = root
        while r0.kind == "paren":
            r0 = r0.expr
        snap = (set(self.st.flags), list(self.st.notes), len(self.st.pooled_aggs), set(self.st.unsupported))
        J = NOCAUSE if (r0.kind == "call" and r0.fname in ABSENCE_FNS) else self.av(root).jloss
        if not J:   # keep the v0 side effects (flags/notes) unchanged when D47 does not apply
            self.st.flags, self.st.notes = snap[0], snap[1]
            del self.st.pooled_aggs[snap[2]:]
            self.st.unsupported = snap[3]
        reported = {t for h in res.hazards for t in (("entity",) if h.gate == "join" else ())}
        reported |= {"pooled" for h in res.hazards if h.cls == "H3" and "pooled operand's group" in h.path}
        reported |= {"own" for h in res.hazards if h.cls == "H3" and "lost carrier" in h.path}
        for tag in sorted(J - reported):
            # D47: an output element (no comparison above it) can vanish with an unpinned join partner
            if tag == "own":
                # v1.6 XL2: ... or with its own carrier series, under an unpinned key ("own": H3 as well as H2)
                res.hazards.append(Hazard(
                    "H3", {"L3b"}, "(none: join output)",
                    f"{short(self.av(root).desc)}: lost carrier: an output element's own series can be lost while "
                    f"its unpinned key's partner still reports", node=root))
                continue
            res.hazards.append(Hazard(
                "H2" if tag == "entity" else "H3", {"L3b"},
                "join: (none: join output)" if tag == "entity" else "(none: join output)",
                f"{short(self.av(root).desc)}: an output element can vanish because a vector-matching "
                f"partner is matched without an entity identity label; deleting the entities that supply it "
                f"removes the element while the inputs still return data",
                gate="join" if tag == "entity" else None, node=root))
        if "XA1" in self.fx and self.identity == LEGACY_IDENTITY and self.nonpin == LEGACY_NONPINNING \
                and not self.instance_relabelled:
            self._xa1_reading(expr, (source_key, source_repo, file_path), root, res)
        self.last = (root, res, conv)
        if not any(n.kind == "bin" and n.op in CMP_OPS and not n.return_bool for n in walk_local(root)):
            self.st.note("no filter comparison in the expression: every returned element is an alert")
        if all(n.kind not in ("sel", "rec") for n in walk(root)):
            self.st.note("no selector: deletion-immune constant expression")

        classes = sorted({h.cls for h in res.hazards}, key=["H3", "H2", "H3-fallback"].index)
        subtypes = sorted(set().union(*[h.subtypes for h in res.hazards])) if res.hazards else []
        if res.hazards:
            level = "L3"
        elif res.absence:
            level = "absence-firing"
        elif res.pooled_rel:
            level = "deletion-safe"
        else:
            level = "L2-only"
        be_level, be_classes, be_sub = level, classes, subtypes
        if self.st.unsupported:
            level, classes, subtypes = "unsupported", [], []
        gate_ops = sorted({h.gate for h in res.hazards if h.gate})
        if res.hazards:
            path = " ;; ".join(dict.fromkeys(f"[{h.cls}/{'+'.join(sorted(h.subtypes))}] {h.path}"
                                             for h in res.hazards))
        else:
            path = " ;; ".join(dict.fromkeys(res.explain)) or "no pooled value on the output path"
        if len(path) > MAX_PATH:
            path = path[: MAX_PATH - 1] + "…"
        fb_side = None
        if res.fb_masks:
            fb_side = "healthy" if res.fb_sides == {"healthy"} else (
                "violated" if res.fb_sides == {"violated"} else "unknown/mixed")
        return {
            "level": level,
            "l3_subtype": "+".join(subtypes) if subtypes else None,
            "classes": classes,
            "comparator": " | ".join(dict.fromkeys(res.comparators)) or None,
            "pooled_aggs": self.st.pooled_aggs,
            "direction_path": path,
            "domain_flags": sorted(self.st.flags),
            "recording_rules_expanded": conv.expansions,
            "notes": self.st.notes,
            "fallback_masks_L1": bool(res.fb_masks),
            "fallback_value_side": fb_side,
            "gate_ops": gate_ops,
            "unsupported_features": sorted(self.st.unsupported),
            "out_of_core": list(self.st.out_of_core),
            "best_effort_level": be_level,
            "best_effort_l3_subtype": "+".join(be_sub) if be_sub else None,
            "best_effort_classes": be_classes,
        }

    def _parse_failure(self, msg):
        return {"level": "unsupported", "l3_subtype": None, "classes": [], "comparator": None,
                "pooled_aggs": [], "direction_path": "parse failure", "domain_flags": [],
                "recording_rules_expanded": [], "notes": [f"parse failure: {msg}"],
                "fallback_masks_L1": False, "fallback_value_side": None, "gate_ops": [],
                "unsupported_features": ["parse_failure"], "out_of_core": [], "best_effort_level": "unsupported",
                "best_effort_l3_subtype": None, "best_effort_classes": []}

    def _xa1_reading(self, expr, src, root, res):
        """v1.6.2 XA1 (D132): warn both readings of the legacy 12-label default. C1a (every scrape-produced series
        carries every identity label) is not assumed: the rule is also analysed with only the identity labels every
        series it reads is known to carry (`instance`, attached by Prometheus to every scraped series, and identity
        labels forced by matchers on every selector); that reading's hazards are added (node-less, so v1 witnesses
        use their generic targets), and its absence / pooled evidence sets the non-L3 level as the main reading's."""
        keep = (frozenset({"instance"}) | self._forced_identity(root)) & self.identity
        if not (self.identity - keep - self.nonpin):
            return
        nonpin, comp = self._args
        sub = Analyzer(keep, self.index, nonpinning=tuple(x for x in nonpin if x in keep),
                       instance_relabelled=self.instance_relabelled, fixes=self.fx - {"XA1"},
                       composite={k: v for k, v in comp.items() if k in keep} or None)
        sub.last = None
        try:
            sub.analyze(expr, *src)
        except Exception as exc:  # the main reading stands; reported
            self.st.note(f"v1.6.2 XA1: the reading without C1a failed ({type(exc).__name__}); main reading only")
            return
        if not sub.last:
            return
        sres = sub.last[1]
        have = {(h.cls, frozenset(h.subtypes), bool(h.fb)) for h in res.hazards}
        added = 0
        for h in sres.hazards:
            k = (h.cls, frozenset(h.subtypes), bool(h.fb))
            if k in have:
                continue
            have.add(k)
            added += 1
            res.hazards.append(replace(h, node=None, partners=(), path="[XA1: only `instance`" +
                                       (f", {', '.join(sorted(keep - {'instance'}))}" if keep - {"instance"} else "")
                                       + " carried] " + h.path))
        res.absence = res.absence or sres.absence
        res.pooled_rel = res.pooled_rel or sres.pooled_rel
        if added:
            self.st.note(f"v1.6.2 XA1: {added} hazard(s) of the reading without C1a (identity labels other than "
                         f"{', '.join(sorted(keep))} may be absent)")
        extra = set(sub.st.out_of_core) - set(self.st.out_of_core)
        if extra:
            self.st.note(f"v1.6.2 XA1: the reading without C1a is outside F_core ({', '.join(sorted(extra))}); its "
                         f"hazards are best-effort")

    def _forced_identity(self, root):
        """v1.6.2 XA1: identity labels that a matcher on every selector of the rule forces to be present (`l="v"` with
        v non-empty, `l!=""`, `l=~re` with re not matching "", `l!~re` with re matching "")."""
        import re as _re

        def forces(op, v):
            try:
                if op == "Equal":
                    return v != ""
                if op == "NotEqual":
                    return v == ""
                if op == "Re":
                    return _re.fullmatch(v, "") is None
                if op == "NotRe":
                    return _re.fullmatch(v, "") is not None
            except _re.error:
                return False
            return False
        out = None
        for x in walk(root):
            if x.kind == "rec" and not x.defs:
                return frozenset()
            if x.kind != "sel":
                continue
            f = {lab for (lab, op, v) in x.matchers if lab in self.identity and forces(op, v)}
            out = f if out is None else out & f
        return frozenset(out or ())

    def _scan_unsupported(self, root):
        for n in walk(root):
            if n.kind == "agg" and n.op in UNSUPPORTED_AGGS:
                self.st.unsupported.add(n.op + (f" (via {n.via[-1]})" if n.via else ""))
            elif n.kind == "agg" and n.op not in SUPPORTED_AGGS:
                self.st.unsupported.add(f"aggregation:{n.op}")
            elif n.kind == "call" and (n.fname in UNSUPPORTED_FNS or n.fname not in KNOWN_FNS):
                self.st.unsupported.add(n.fname)
            elif n.kind == "subq":
                self.st.unsupported.add("subquery")
            elif n.kind in ("sel", "rec"):
                s = n if n.kind == "sel" else n.sel
                if s.at and "AT" in self.fx:
                    self.st.unsupported.add("at_modifier")          # D63
                if getattr(s, "name_unsupported", None):
                    self.st.unsupported.add(s.name_unsupported)     # D60
                if "K9" in self.fx and self._reads_alert_series(s):
                    self.st.unsupported.add("alerts_series")        # D75 (K9)

    @staticmethod
    def _reads_alert_series(s):
        """D75 (K9): ALERTS / ALERTS_FOR_STATE are written by alerting rules, whose expressions FORMAL_MODEL
        §2.1 does not expand; a loss can make another rule fire and its ALERTS series appear. A selector reads
        them by name or through a `__name__` matcher that can match them."""
        if s.name in ALERT_SERIES:
            return True
        if s.name:
            return False
        import re
        for lab, op, v in s.matchers:
            if lab != "__name__":
                continue
            if op == "Equal" and v in ALERT_SERIES:
                return True
            if op == "Re":
                try:
                    if any(re.fullmatch(v, x) for x in ALERT_SERIES):
                        return True
                except re.error:
                    return True
            if op in ("NotEqual", "NotRe"):
                return True
        return False

    # ======================================================================= abstract values ===
    def av(self, n):
        key = id(n)
        r = self.st.memo.get(key)
        if r is None:
            r = self._av(n)
            self.st.memo[key] = r
        return r

    def _av(self, n):
        k = n.kind
        if k == "num":
            return AV(is_scalar=True, const=True, val=n.val, lo=(n.val, False), desc=fmt(n.val))
        if k == "str":
            return AV(is_scalar=True, const=True, desc=repr(n.val))
        if k == "paren":
            return self.av(n.expr)
        if k == "neg":
            a = self.av(n.expr)
            if not a.const:
                self.st.flags.add("unary_minus")
            fb = -a.fallback if isinstance(a.fallback, float) else a.fallback
            return a.with_(dirs=d_flip(a.dirs), val=(-a.val if a.val is not None else None), fallback=fb,
                           lo=((-a.val, False) if a.val is not None else None), desc=f"-{a.desc}")
        if k == "sel":
            return self._sel(n)
        if k == "rec":
            return self._rec(n)
        if k == "matrix":
            return self.av(n.sel)
        if k == "subq":
            return self.av(n.expr)
        if k == "agg":
            return self._agg(n)
        if k == "bin":
            a, b = self.av(n.lhs), self.av(n.rhs)
            if n.op in SET_OPS:
                return self._set(n, a, b)
            if n.op in CMP_OPS:
                return self._cmp(n, a, b)
            return self._arith(n, a, b)
        if k == "call":
            return self._call_post(n, self._call(n))
        raise ValueError(k)

    def _call_post(self, n, r):
        """v1.3 effects of a call that the per-function branches of `_call` do not model."""
        f = n.fname
        if "K7" in self.fx and r.bin01 and f not in BIN01_FNS and \
                f not in ("max_over_time", "min_over_time", "last_over_time", "scalar", "vector"):
            # D73 (K7): the 0/1 refinement of `up` (D52) holds only through functions that map 0 to 0 and 1
            # to 1; exp(0) = 1, ln(1) = 0, hour(1) = 0 ... break it
            r = r.with_(bin01=False)
        if "K6" in self.fx and f not in ("vector", "scalar") and f not in ABSENCE_FNS and len(n.args) > 1:
            r = self._with_params(n, r)
        return r

    def _with_params(self, n, r):
        """D72 (K6). P1 row (T2_DISCHARGE §10.5): a non-constant parameter argument of an element, range or
        histogram function moves the value. clamp_min/clamp_max/clamp and histogram_quantile's φ are
        non-decreasing in it (the parameter's directions carry over), histogram_fraction is non-increasing
        in its lower and non-decreasing in its upper bound, any other parameter (round's to_nearest,
        predict_linear's t, the smoothing factors) moves it either way. A parameter that is scalar(v) over a
        non-constant v can be NaN (D55), and NaN reaches the value (clamp_max(x, NaN) = NaN): {up, down}."""
        f = n.fname
        hist = f in HISTOGRAM_FNS
        vidx = len(n.args) - 1 if hist else 0
        d_add_ = EMPTY
        notes = []
        for i, p in enumerate(n.args):
            if i == vidx or p.kind in ("str", "matrix"):
                continue
            pv = self.av(p)
            if pv.const or not pv.is_scalar:
                continue
            if f in PARAM_INCREASING_FNS or (f == "histogram_fraction" and i == 1):
                dp = pv.dirs
            elif f == "histogram_fraction" and i == 0:
                dp = d_flip(pv.dirs)
            else:
                c = d_causes(pv.dirs)
                dp = d_both(c) if c else EMPTY
            if pv.sfn and not (self._leaves(p) == self._leaves(n.args[vidx])
                               and not (pv.filt or pv.vloss or pv.empt or pv.jloss or pv.gain)):
                dp = d_union(dp, d_both({POOL}))
            if not d_empty(dp):
                d_add_ = d_union(d_add_, dp)
                notes.append(f"param {i + 1} {d_str(dp)}")
        if d_empty(d_add_):
            return r
        d = d_union(r.dirs, d_add_)
        return r.with_(dirs=d, desc=f"{r.desc}[{'; '.join(notes)}]")

    # --- leaves ----------------------------------------------------------------------------------
    def _sel(self, n):
        if n.offset:
            self.st.flags.add("offset")
        if n.at:
            self.st.flags.add("at_modifier")
        if n.name in ("ALERTS", "ALERTS_FOR_STATE"):
            self.st.flags.add("alerts_meta_series")
        pin = None
        if "XP1" in self.fx:
            # v1.6 XP1: equality matchers on labels that pin (C1b) select the series of one target only
            eq = n.eq_matchers()
            if eq and self._pins(eq.keys(), self.identity):
                pin = frozenset(eq.items())
        if self.st.scrape_model and n.name in SCRAPER_SYNTHETIC:
            # D52 (gap U): under a scrape failure the target stays discovered; `up` and the sample counts
            # keep reporting with value 0 (a same-key move down), the duration moves either way
            self.st.flags.add("scrape_failure_modelled")
            d = D(down={POOL}) if n.name in SCRAPER_DOWN else d_both({POOL})
            return AV(ids=self.identity, families=frozenset({family(n.name)}), ksm=_is_ksm(n), dirs=d,
                      bin01=(n.name == "up"), pin=pin, desc=f"{n.name}[scrape failure: {d_str(d)}]")
        return AV(ids=self.identity, families=frozenset({family(n.name)}), ksm=_is_ksm(n), pin=pin,
                  desc=n.name or n.text())

    def _rec(self, n):
        if n.sel.offset:
            self.st.flags.add("offset")
        if n.defs:
            avs = [self.av(d.node) for d in n.defs]
            if "K8" in self.fx:
                # D74 (K8): a static label of the recording rule overwrites that label on every output series,
                # so an identity label it sets no longer tells targets apart
                avs = [a.with_(ids=a.ids - frozenset(d.labels)) if (a.ids & frozenset(d.labels)) else a
                       for a, d in zip(avs, n.defs)]
            m = merge(avs)
            inner = m.desc if len(n.defs) == 1 else f"{len(n.defs)} defs: " + m.desc
            return m.with_(desc=f"[{n.name} := {short(inner)}]")
        self.st.flags.add("recording_rule_unresolved")
        fam = frozenset({family(n.name)})
        if n.assumed_ids:
            return AV(ids=n.assumed_ids, families=fam,
                      desc=f"[{n.name}: unresolved, keeps {','.join(sorted(n.assumed_ids))}]")
        self.st.pooled_aggs.append({"op": "recorded(unresolved)", "grouping": f"level '{n.name.split(':')[0]}'",
                                    "identity_labels_pooled": "assumed (no identity label in level prefix)",
                                    "via": n.name, "dir": "{up,down}"})
        self.st.note(f"recording rule {n.name} unresolved: assumed pooled with unknown aggregation {{up,down}}")
        return AV(ids=frozenset(), pooled=True, dirs=d_both({POOL}), families=fam,
                  desc=f"[{n.name}: unresolved, level has no identity label => pooled{{up,down}}]")

    # --- aggregation -------------------------------------------------------------------------------
    def _agg(self, n):
        op = n.op
        inp = self.av(n.expr)
        ids_in = inp.ids
        already = False
        if inp.const:
            pools, pooled_ids, out_ids = False, frozenset(), frozenset()
        elif n.grouping is None:
            pools, pooled_ids, out_ids = True, ids_in, frozenset()
        elif n.grouping[0] == "by":
            labs = frozenset(n.grouping[1])
            present = labs & ids_in
            pools = not self._pins(labs, ids_in)     # C1b (D51): weak labels do not pin
            pooled_ids = ids_in if pools else frozenset()
            out_ids = present
            if present and present <= WEAK_IDENTITY:
                self.st.flags.add("weak_identity_grouping")
        else:
            labs = frozenset(n.grouping[1])
            rem = labs & ids_in
            pools, pooled_ids, out_ids = bool(rem), rem, ids_in - labs
        # v1.6 XP1: every input element comes from one target (equality matchers on pinning labels): no group
        # mixes targets, so the aggregation does not pool
        pinned1 = "XP1" in self.fx and inp.pin is not None and not inp.const
        if pinned1:
            pools, pooled_ids = False, frozenset()
        unpinned_in = (not self._strong(ids_in)) if "K10" in self.fx else (not ids_in)
        if not pools and inp.pooled and unpinned_in and not inp.const and not pinned1:
            # input elements are already pooled groups: merging them still pools (groups can vanish).
            # D76 (K10): "pooled" means no *pinning* identity label is left (C1b), not no identity label
            pools, already = True, True
        if op in ("topk", "bottomk", "limitk", "limit_ratio"):
            out_ids = ids_in
        self.st.agg_pools[id(n)] = pools
        loss = frozenset({POOL}) if pools else NOCAUSE
        g, v, di = inp.gain, inp.vloss, inp.dirs
        allc = loss | d_causes(di) | g | v
        if op == "sum":
            d = d_union(D(down=loss), di, D(up=g, down=v))
        elif op == "count":
            d = D(up=g, down=loss | v)
        elif op == "max":
            d = d_union(D(down=loss), di, D(up=g, down=v))
        elif op == "min":
            d = d_union(D(up=loss), di, D(down=g, up=v))
        elif op in ("avg", "stddev", "stdvar", "quantile"):
            d = d_both(allc) if allc else EMPTY
        elif op == "group":
            d = EMPTY
        elif op in ("topk", "bottomk", "limitk", "limit_ratio"):
            d = di
        elif op == "count_values":
            d = d_both(loss | g | v) if (loss | g | v) else EMPTY
        else:
            d = d_both(allc) if allc else EMPTY
        if op in ("count", "group", "count_values"):
            lo = (1.0, False)
        elif op == "sum":
            lo = inp.lo if (inp.lo is not None and inp.lo[0] >= 0) else None
        elif op in ("stddev", "stdvar"):
            lo = NONNEG
        else:
            lo = inp.lo
        selection = op in ("topk", "bottomk", "limitk", "limit_ratio") and pools
        vloss = inp.vloss | (loss if selection else NOCAUSE)
        gain = inp.gain | (loss if selection else NOCAUSE)
        empt = inp.empt or (pools and (inp.filt or bool(inp.vloss)))
        lost_carrier = False
        if "XL1" in self.fx and pools and inp.ext:
            # v1.6 XL1: the members' values come partly from a partner that other entities supply; the group can
            # lose all its own carriers while that partner (value-path support) survives. Exempt only a same-
            # selector partner whose groups are at least as fine as this aggregation's (its support is then
            # inside the group)
            asig = self._group_sig(n)
            lost_carrier = any(not (same and isinstance(psig, frozenset) and isinstance(asig, frozenset)
                                    and asig <= psig) for psig, same in inp.ext)
            empt = empt or lost_carrier
        filt = inp.filt if not pools else selection
        grp = n.grouping_text()
        if pools:
            if pooled_ids == self.identity:
                pl = "all identity labels"
            elif pooled_ids:
                pl = ",".join(sorted(pooled_ids))
            else:
                pl = "input already pooled"
            entry = {"op": op, "grouping": grp.strip() or "(none)", "identity_labels_pooled":
                     sorted(pooled_ids) if pooled_ids else ("input already pooled" if already else []),
                     "via": n.via[-1] if n.via else None, "dir": d_str(d)}
            if inp.filt or inp.vloss:
                entry["filtered_input"] = True
            self.st.pooled_aggs.append(entry)
            if inp.ksm:
                self.st.flags.add("ksm_object_entities")
            if (n.grouping is not None and n.grouping[0] == "without" and not already
                    and "instance" in out_ids):
                self.st.flags.add("without_pools_but_keeps_instance")
            tag = f"[pooled: {pl}{'; filtered input' if (inp.filt or inp.vloss) else ''}" \
                  f"{'; lost carrier' if lost_carrier else ''}]"
        else:
            tag = ""
        desc = f"{op}{grp}{tag}({short(inp.desc)}){d_str(d) if not d_empty(d) else ''}"
        if op in ("topk", "bottomk", "limitk", "limit_ratio"):
            nolab = inp.nolab
        else:
            nolab = n.grouping is None or (n.grouping[0] == "by" and not n.grouping[1])
        return AV(is_scalar=False, const=inp.const, val=None, ids=out_ids, dirs=d,
                  pooled=pools or inp.pooled, vloss=vloss, gain=gain, filt=filt, empt=empt,
                  absence=inp.absence, fallback=None, fb_idiom=inp.fb_idiom, lo=lo,
                  families=inp.families, ksm=inp.ksm, nolab=nolab,
                  jloss=NOCAUSE if pools else inp.jloss, ext=inp.ext, pin=inp.pin, desc=desc)

    # --- binary operators ---------------------------------------------------------------------------
    def _match_ids(self, n, a, b):
        card = n.card
        if card == "one_to_one":
            if n.matching is None:
                return a.ids
            labs = frozenset(n.matching[1])
            return a.ids & labs if n.matching[0] == "on" else a.ids - labs
        inc = frozenset(n.include)
        # D50 (gap I): labels copied from the "one" side are owned by the partner's target; they pin the
        # output only when the match itself is pinned
        if card == "many_to_one":
            return (a.ids - inc) if ("I" in self.fx and self._unpinned(n, b)) else a.ids | (inc & b.ids)
        if card == "one_to_many":
            return (b.ids - inc) if ("I" in self.fx and self._unpinned(n, a)) else b.ids | (inc & a.ids)
        return a.ids

    def _strong(self, ids):
        """Some identity label that pins a series to one target (C1b, D51). v1.6 XU1: a composite label pins when
        its co-labels are identity labels the series carries too (contract (iii): `instance` with `job`)."""
        ids = frozenset(ids)
        if ids - self.nonpin:
            return True
        return "XU1" in self.fx and any(lab in ids and co <= ids for lab, co in self.composite.items())

    def _unpinned(self, n, S):
        """D47/D51: S's matching element is not tied to the target of the element it is matched with.

        on(L) mirrors by(L): unpinned iff L holds no pinning identity label of S. ignoring(L) mirrors
        without(L): unpinned iff L drops one of S's identity labels or the remaining key holds no pinning
        label. Plain matching: unpinned iff S carries no pinning identity label (a pooled value)."""
        m = n.matching
        if m is not None and m[0] == "on":
            hit = frozenset(m[1]) & S.ids
            if hit and hit <= WEAK_IDENTITY:
                self.st.flags.add("weak_identity_matching")
            return not self._pins(m[1], S.ids)
        if m is not None and m[0] == "ignoring" and m[1]:
            labs = frozenset(m[1])
            return bool(labs & S.ids) or not self._pins(S.ids - labs, S.ids)
        return not self._pins(S.ids, S.ids)

    def _partners(self, n, a, b):
        """Sides whose matching element can vanish on its own while other support of the output survives.

        - role "partner" (D47): the `and` gate side; the "one" side of group_left/right; either side of a
          one-to-one join; a scalar(v) operand (D55). `or`/`unless` cannot resolve an element this way.
        - role "kept" (D58, gap V(ii)): the "many" side of group_left/right and the gated side of `and`,
          when it is a pooled value whose group can lose all its contributors while the partner's survive.
        - V(i) (D57): an empty match key no longer exempts a partner; only identical leaf selectors do.

        Returns (side, kind, role): kind "entity" = a per-target series matched without a pinning label;
        kind "pooled" = a pooled value whose group can vanish."""
        if n.op in ("or", "unless"):
            return []
        fx = self.fx
        out = []
        if not (a.vector and b.vector):
            if "S" not in fx:
                return []
            # D55 (gap S): scalar(v) is NaN unless v has exactly one element; a comparison with NaN is false
            for name, S, keep, sn, kn in (("lhs", a, b, n.lhs, n.rhs), ("rhs", b, a, n.rhs, n.lhs)):
                if S.sfn and not S.const and keep.vector and not keep.const:
                    if not (S.filt or S.vloss or S.empt or S.jloss or S.gain) and \
                            self._leaves(sn) == self._leaves(kn):
                        continue
                    out.append((name, "entity" if self._strong(S.ids) else "pooled", "partner"))
            return out
        kept = "Vii" in fx
        if n.op == "and" or n.card == "many_to_one":
            sides = [("rhs", b, a, "partner")] + ([("lhs", a, b, "kept")] if kept else [])
        elif n.card == "one_to_many":
            sides = [("lhs", a, b, "partner")] + ([("rhs", b, a, "kept")] if kept else [])
        else:
            sides = [("lhs", a, b, "partner"), ("rhs", b, a, "partner")]
        for name, S, keep, role in sides:
            if S.const:
                continue
            if "Vi" in fx and "K1" not in fx and keep.const:
                continue           # v1.2: a constant kept side exempted every partner
            if "K1" in fx and keep.const and (role == "kept" or not self._lossy_alone(S)):
                # D67 (K1): a constant kept side has no support of its own, so the output key's support is the
                # partner's; an unfiltered partner loses its element only with all its support (total loss).
                # A partner that can lose elements on its own (filter, flipped value, join) closes the gate.
                continue
            if "Vi" in fx and S.fallback is not None and ("K2" not in fx or self._key_empty(n, keep)):
                # constants and `or vector(c)` fallbacks never vanish; D68 (K2): the fallback element has no
                # labels, so it stands in only where the match key is empty
                continue
            if "A" in fx:
                if S.absence and (role == "kept" or not S.vloss):
                    continue       # absent(...) vanishes only when its argument gains elements (D54)
            elif S.absence or keep.absence:
                continue           # v1.1
            s_node, k_node = (n.rhs, n.lhs) if name == "rhs" else (n.lhs, n.rhs)
            # v1.6 XS1: the self-join exemptions below need k's element to imply s's (window containment)
            same_leaves = self._covers(k_node, s_node)
            if role == "kept":
                # only a pooled kept side can vanish while the partner's support survives (D58); with the
                # same selectors and (D69, K3) the same grouping, the partner's matching element vanishes
                # with it
                same_groups = same_leaves and ("K3" not in fx or self._same_groups(s_node, k_node))
                if self._strong(S.ids) or same_groups or keep.absence:
                    continue
                out.append((name, "pooled", role))
                continue
            if not self._unpinned(n, S):
                continue
            if "Vi" in fx:
                # a per-target partner also loses elements to its own filters; a pooled one only through
                # vloss/empt (a flip of its pooled value)
                lossy = S.vloss or S.empt or S.jloss or (S.filt and self._strong(S.ids))
            else:
                lossy = S.filt or S.vloss or S.empt or S.jloss
            if not lossy and same_leaves:
                # self-join over the same unfiltered selectors (e.g. x < on(L) count by (L) (x)): the kept
                # element's own series feeds the partner's matching element, so the partner cannot
                # vanish while the kept element survives. Post-drain, offsets do not matter.
                continue
            if "Vi" not in fx:     # v1.1: an empty match key exempted the partner (input presence)
                m = n.matching
                key_empty = (not m[1]) if (m is not None and m[0] == "on") else S.nolab
                if S.ids:
                    if key_empty and not (S.filt or S.vloss or S.empt):
                        continue
                elif key_empty:
                    continue
            kind = "entity" if self._strong(S.ids) else "pooled"
            out.append((name, kind, role))
            if kind == "entity" and "XW1" in fx and self._pooling_keeps_pins(s_node):
                # v1.6.2 XW1 (D2): `max without (instance, pod) (g)` keeps e.g. `node`, so it reads as per-target, but
                # where the series carry no other pinning label its groups pool across targets: the partner's loss
                # is then a pooled-group loss (H3) as well as an entity loss (H2)
                out.append((name, "pooled", role))
        return out

    def _leaves(self, node):
        return _leaf_keys(node) if "Vi" in self.fx else _leaf_keys_v11(node)

    def _covers(self, a_node, b_node):
        """v1.6 XS1 (covers, R4): b's matching element is present whenever a's is, because both read the same raw
        selector family and b's sample window contains a's with no greater sample need (one selector per side;
        with several, the windows must be identical). Without XS1: the v1.5 reading (same leaves; offsets and
        ranges ignored, "post-drain")."""
        if self._leaves(a_node) != self._leaves(b_node):
            return False
        if "XS1" not in self.fx:
            return True
        la, lb = _leaves_exact(a_node), _leaves_exact(b_node)
        if la is None or lb is None or not la or not lb:
            return False
        if len(la) == 1 and len(lb) == 1:
            return _window_covers(next(iter(la)), next(iter(lb)))
        return la == lb

    @staticmethod
    def _lossy_alone(S):
        """D67 (K1): can S lose elements while some of its own support survives (filter, flipped pooled value,
        unpinned join partner)?"""
        return bool(S.filt or S.vloss or S.empt or S.jloss)

    @staticmethod
    def _key_empty(n, other):
        """D68 (K2): does the label-less element of an `or vector(c)` fallback match `other`'s elements? Only
        under `on()` or when `other`'s elements carry no labels either."""
        m = n.matching
        if m is not None and m[0] == "on":
            return not m[1]
        return other.nolab

    def _same_groups(self, s_node, k_node):
        """D69 (K3): both sides have the same output label set (known signatures only)."""
        a = self._group_sig(s_node)
        return a is not None and a == self._group_sig(k_node)

    def _group_sig(self, n):
        """Output label set of n (frozenset), "raw" for raw selectors (all their labels), or None when
        unknown. Equal label sets over the same leaf selectors give the same element keys."""
        k = n.kind
        if k in ("paren", "neg"):
            return self._group_sig(n.expr)
        if k in ("sel", "matrix"):
            return "raw"
        if k == "rec":
            sigs = {self._group_sig(d.node) for d in n.defs}
            if len(sigs) == 1 and not any(d.labels for d in n.defs):
                return sigs.pop()
            return None
        if k == "agg":
            if n.grouping is None:
                return frozenset()
            if n.grouping[0] == "by":
                return frozenset(n.grouping[1])
            inner = self._group_sig(n.expr)
            return inner - frozenset(n.grouping[1]) if isinstance(inner, frozenset) else None
        if k == "call":
            f = n.fname
            if not n.args:
                return None
            if f in ELEMENT_FNS or f in TIME_OF_FNS or (f in RANGE_FNS and f not in ABSENCE_FNS):
                return self._group_sig(n.args[0])
            if f in HISTOGRAM_FNS:
                inner = self._group_sig(n.args[-1])
                return inner - {"le"} if isinstance(inner, frozenset) else None
            return None
        if k == "bin":
            a, b = self.av(n.lhs), self.av(n.rhs)
            if not (a.vector and b.vector):
                return self._group_sig(n.lhs if a.vector else n.rhs)
            if n.op in ("and", "unless"):
                return self._group_sig(n.lhs)
            if n.op == "or":
                sl = self._group_sig(n.lhs)
                return sl if sl == self._group_sig(n.rhs) else None
            if n.matching is not None:
                return None
            if n.card == "one_to_one":
                return self._group_sig(n.lhs)
        return None

    def _out_labels(self, n):
        """D89 (FK2): the label names n's output elements can carry (metric name excluded), as (True, U): at most the
        labels U, or (False, E): any labels except E. `sum by (job) (sum by (le) (x))` and
        `sum by (job) (max without (job) (x))` carry none, so a constant fallback stands in for their elements."""
        k = n.kind
        ALL = (False, frozenset())
        if k in ("paren", "neg"):
            return self._out_labels(n.expr)
        if k == "num":
            return (True, frozenset())
        if k in ("sel", "matrix", "subq"):
            return ALL
        if k == "rec":
            if not n.defs:
                return ALL
            outs = [self._out_labels(d.node) for d in n.defs]
            outs = [_lab_union(o, (True, frozenset(d.labels or ()))) for o, d in zip(outs, n.defs)]
            res = outs[0]
            for o in outs[1:]:
                res = _lab_union(res, o)
            return res
        if k == "agg":
            inner = self._out_labels(n.expr)
            if n.op in ("topk", "bottomk", "limitk", "limit_ratio"):
                return inner
            if n.grouping is None:
                return (True, frozenset())
            labs = frozenset(n.grouping[1])
            known, x = inner
            if n.grouping[0] == "by":
                return (True, labs & x) if known else (True, labs - x)
            return (True, x - labs) if known else (False, x | labs)
        if k == "call":
            f = n.fname
            if f == "vector" or f in CONST_FNS or f == "scalar" or not n.args:
                return (True, frozenset())
            if f in HISTOGRAM_FNS:
                known, x = self._out_labels(n.args[-1])
                return (True, x - {"le"}) if known else (False, x | {"le"})
            if f in ABSENCE_FNS:
                return ALL
            a0 = n.args[0]
            if a0.kind == "matrix":
                return self._out_labels(a0.sel) if a0.sel.kind == "rec" else ALL
            known, x = self._out_labels(a0)
            if f in ("label_replace", "label_join") and len(n.args) > 1 and n.args[1].kind == "str":
                dst = n.args[1].val
                return (True, x | {dst}) if known else (False, x - {dst})
            return (known, x)
        if k == "bin":
            a, b = self.av(n.lhs), self.av(n.rhs)
            if not (a.vector and b.vector):
                return self._out_labels(n.lhs if a.vector else n.rhs)
            if n.op in ("and", "unless"):
                return self._out_labels(n.lhs)
            if n.op == "or":
                return _lab_union(self._out_labels(n.lhs), self._out_labels(n.rhs))
            if n.card == "one_to_one":
                known, x = self._out_labels(n.lhs)
                m = n.matching
                if m is not None and m[0] == "on":
                    labs = frozenset(m[1])
                    return (True, labs & x) if known else (True, labs - x)
                if m is not None and m[0] == "ignoring":
                    labs = frozenset(m[1])
                    return (True, x - labs) if known else (False, x | labs)
                return (known, x)
            base = self._out_labels(n.rhs if n.card == "one_to_many" else n.lhs)
            return _lab_union(base, (True, frozenset(n.include)))
        return ALL

    def _no_labels(self, n):
        known, x = self._out_labels(n)
        return known and not x

    def _maybe_label_less(self, n):
        """v1.6.2 XG1 (D1): n's elements carry at most a known, non-empty set of labels none of which every series is
        guaranteed to carry (an identity label of the contract, or `job`, which Prometheus attaches to every scraped
        series): where the series lack them, `agg by (L)` returns a label-less element."""
        known, x = self._out_labels(n)
        return known and bool(x) and not (x & (self.identity | {"job"}))

    def _pooling_keeps_pins(self, n):
        """v1.6.2 XW1 (D2): n's value is (through parentheses, recording rules, element functions and vector-scalar
        arithmetic) a `without` aggregation that pools (it drops an identity label its input carries) while its output
        still carries a pinning identity label, so whether its groups are per-target depends on labels no series is
        guaranteed to carry (A_core rule S reads it as pooled). Not when the output keeps a pinning key made of the
        target labels Prometheus attaches to every scraped series (`instance`, with `job` where `instance` pins only
        with it): its groups are per-target (refined at resume after B2: `sum without (namespace, service,
        endpoint)` keeps `instance`)."""
        x = n
        while True:
            if x.kind == "paren":
                x = x.expr
            elif x.kind == "rec" and len(x.defs) == 1:
                x = x.defs[0].node
            elif x.kind == "call" and x.fname not in ABSENCE_FNS and x.args:
                vec = [y for y in x.args if y.kind not in ("str", "num") and self.av(y).vector]
                if len(vec) != 1:
                    return False
                x = vec[0]
            elif x.kind == "bin" and x.op not in ("and", "or", "unless") and \
                    self.av(x.lhs).vector != self.av(x.rhs).vector:
                x = x.lhs if self.av(x.lhs).vector else x.rhs
            else:
                break
        return (x.kind == "agg" and x.grouping is not None and x.grouping[0] == "without"
                and bool(self.st.agg_pools.get(id(x))) and self._strong(self.av(x).ids)
                and not self._strong(self.av(x).ids & frozenset({"instance", "job"})))

    def _fb_drop(self, n, a, b):
        """D95 (FN14): `e1 or on() vector(c)` (or a label-less e1): the constant element is output only while e1
        is empty, so it is dropped (or replaced by e1's value) when e1 gains an element under the loss."""
        if "FN14" not in self.fx or not (b.const and b.vector and not a.const) or not a.gain:
            return False
        m = n.matching
        return (m is not None and m[0] == "on" and not m[1]) or self._no_labels(n.lhs)

    def _or_subst(self, a, b):
        """D53 (gap O): `a or b` with two telemetry branches where a's element can vanish while b has its key.
        D70 (K4): also where a's element can *appear* at a key b holds (reverse substitution): a's value then
        replaces b's.

        P1 row (T2_DISCHARGE §10.5), `e1 or e2`: the value at a key of e2 is substituted when e1's element at
        that key can vanish (forward) or appear (reverse) under the loss: dir ∪= {up, down} (POOL)."""
        if "O" not in self.fx or a.const or b.const or not b.vector:
            return False
        fwd = not self._strong(a.ids) or bool(a.vloss) or a.empt or bool(a.jloss)
        return fwd or ("K4" in self.fx and bool(a.gain))

    def _subst_sides(self, n):
        """(or node, lhs) for every `or` substitution under n; v1 witnesses put the lhs on the lost entity."""
        return tuple((x, x.lhs) for x in walk_local(n)
                     if x.kind == "bin" and x.op == "or" and self._or_subst(self.av(x.lhs), self.av(x.rhs)))

    def _top_subst(self, n):
        """D78 (K12): (or node, lhs) for every substituting `or` whose value reaches the operands of the
        comparison n without passing an aggregation (an aggregated substitute only moves the aggregate:
        M-persist). Recording rules are expanded."""
        out = []

        def visit(x):
            k = x.kind
            if k in ("paren", "neg"):
                visit(x.expr)
            elif k == "rec":
                for d in x.defs:
                    visit(d.node)
            elif k == "matrix":
                visit(x.sel)
            elif k == "call":
                if x.fname not in ABSENCE_FNS:
                    for a in x.args:
                        if a.kind not in ("num", "str"):
                            visit(a)
            elif k == "bin":
                if x.op == "or":
                    if self._or_subst(self.av(x.lhs), self.av(x.rhs)):
                        out.append((x, x.lhs))
                    visit(x.lhs)
                    visit(x.rhs)
                elif x.op in ("and", "unless"):
                    visit(x.lhs)
                else:
                    visit(x.lhs)
                    visit(x.rhs)

        visit(n.lhs)
        visit(n.rhs)
        return tuple(dict.fromkeys(out))

    def _entity_partner_sides(self, n):
        """(matching node, partner side) for every unpinned per-entity partner under n (D47)."""
        out = []
        for x in walk_local(n):
            if x.kind == "bin" and x.op not in ("or", "unless"):
                a, b = self.av(x.lhs), self.av(x.rhs)
                for side, kind, role in self._partners(x, a, b):
                    if kind == "entity" and role == "partner":
                        out.append((x, x.rhs if side == "rhs" else x.lhs))
        return tuple(out)

    @staticmethod
    def _res_nolab(n, a, b):
        if not (a.vector and b.vector):
            return (a if a.vector else b).nolab
        if n.card == "one_to_one" and n.matching is not None and n.matching[0] == "on":
            return not n.matching[1]
        return b.nolab if n.card == "one_to_many" else a.nolab

    def _arith(self, n, a, b):
        op = n.op
        const = a.const and b.const
        val = arith(op, a.val, b.val) if (a.val is not None and b.val is not None) else None
        da, db = a.dirs, b.dirs
        if op == "+":
            d = d_union(da, db)
        elif op == "-":
            d = d_union(da, d_flip(db))
            if not const:
                self.st.flags.add("subtraction")
        elif op == "*":
            d = d_union(self._scaled(da, b), self._scaled(db, a))
        elif op == "/":
            if b.const and b.val is not None:
                d = d_flip(da) if b.val < 0 else da
            elif a.const and a.val is not None:
                d = EMPTY if a.val == 0 else (db if a.val < 0 else d_flip(db))
            else:
                d = d_union(da, d_flip(db))
        elif op == "^":
            if b.const and b.val is not None:
                d = da if b.val > 0 else (d_flip(da) if b.val < 0 else EMPTY)
            else:
                c = d_causes(da) | d_causes(db)
                d = d_both(c) if c else EMPTY
        else:  # % atan2
            c = d_causes(da) | d_causes(db)
            d = d_both(c) if c else EMPTY
            if c:
                self.st.flags.add("nonmonotone_op")
        if op in ("*", "/") and ((a.const and a.val is not None and a.val < 0 and not b.const)
                                 or (b.const and b.val is not None and b.val < 0 and not a.const)):
            self.st.flags.add("negative_constant")
        ratio = False
        if op == "/" and a.pooled and b.pooled and (a.families & b.families):
            d = d_union(d, d_both({POOL}))
            ratio = True
        if a.vector and b.vector:
            ids = self._match_ids(n, a, b)
            fb = None
            fbp = False
            if a.fallback is not None and b.fallback is not None:
                fb = (arith(op, a.fallback, b.fallback)
                      if isinstance(a.fallback, float) and isinstance(b.fallback, float) else "unknown")
                # D91 (FN8): the combined value needs both fallbacks; one operand's fallback can be active alone
                fbp = "FN8" in self.fx
        else:
            vec, sc = (a, b) if a.vector else (b, a)
            ids = vec.ids if not (a.is_scalar and b.is_scalar) else frozenset()
            fb = None
            fbp = False
            if isinstance(vec.fallback, float) and sc.val is not None:
                fb = arith(op, a.fallback if a.vector else a.val, b.fallback if b.vector else b.val)
            elif vec.fallback is not None:
                fb = "unknown"
        lo = self._lo_arith(op, a, b, val)
        mod = n.modifier_text()
        desc = f"({short(a.desc)} {op}{mod} {short(b.desc)})"
        if ratio:
            desc += "[ratio, same family]"
        jl = a.jloss | b.jloss
        parts = self._partners(n, a, b)
        if parts:
            jl = jl | frozenset(k for _, k, _r in parts)
            desc += "[unpinned join]"
        ext = a.ext | b.ext
        pin = (a.pin if a.pin == b.pin else None) if (a.vector and b.vector) else (a.pin if a.vector else b.pin)
        if a.vector and b.vector and not a.const and not b.const:
            jl, ext = self._carrier_effects(n, a, b, ids, parts, jl, ext)
            if "own" in jl:
                desc += "[lost carrier: own]"
        if not d_empty(d):
            desc += d_str(d)
        scalar_res = a.is_scalar and b.is_scalar
        # D71 (K5): scalar arithmetic on scalar(v) keeps its NaN (NaN op c = NaN). P1 row: `scalar(v)` acts as a
        # vanish for comparison parents when v can leave the one-element state (D55), also through arithmetic.
        sfn = scalar_res and "K5" in self.fx and (a.sfn or b.sfn) and not const
        return AV(is_scalar=scalar_res, const=const, val=val, ids=ids, dirs=d,
                  pooled=a.pooled or b.pooled, vloss=a.vloss | b.vloss | (frozenset({POOL}) if jl else NOCAUSE),
                  gain=a.gain | b.gain,
                  filt=a.filt or b.filt or self._join_filters(n, a, b), empt=a.empt or b.empt,
                  absence=a.absence or b.absence,
                  fallback=fb, fb_idiom=a.fb_idiom or b.fb_idiom, lo=lo,
                  families=a.families | b.families, ksm=a.ksm or b.ksm,
                  nolab=self._res_nolab(n, a, b), jloss=jl, sfn=sfn,
                  fb_partial=fbp or a.fb_partial or b.fb_partial, ext=ext, pin=pin, desc=desc)

    def _carrier_effects(self, n, a, b, ids, parts, jl, ext):
        """v1.6 XL1/XL2 for a vector-vector operator whose output keeps the carrier's elements (one-to-one: lhs;
        group_left: lhs; group_right: rhs) and takes part of its value from the partner (the other side).

        XL1: an unpinned partner (other entities can supply it) is recorded in `ext`; a pooling aggregation above
        can then lose all its own carriers while the partner survives (`_agg`).
        XL2: a one-to-one match whose output drops every pinning label of a per-target carrier makes the carrier's
        own loss remove an unpinned key ("own" end point, both classes); a partner's own loss stays a presence gate
        (H2, "entity")."""
        if n.card == "one_to_many":
            C, P, pnode, cname = b, a, n.lhs, "rhs"
        else:
            C, P, pnode, cname = a, b, n.rhs, "lhs"
        if "XL2" in self.fx:
            pj = P.jloss
            if "own" in pj:
                jl = (jl - {"own"}) | C.jloss | {"entity"}
            if n.card == "one_to_one" and self._strong(C.ids) and not self._strong(ids) and \
                    any(s == cname and k == "entity" for s, k, _r in parts):
                jl = jl | {"own"}
        if "XL1" in self.fx and P.vector and self._unpinned(n, P):
            same = self._leaves(n.lhs) == self._leaves(n.rhs)
            ext = ext | {(self._group_sig(pnode), same)}
        return jl, ext

    def _join_filters(self, n, a, b):
        """D86 (FN1, FORMAL_MODEL A29): a one-to-one or group_* match between operands over different selectors
        removes the elements whose partner is missing, as a filter does (sparse series, C1a). Under a pooling
        aggregation the group can then lose every element while the other side's series still report."""
        if not ("FN1" in self.fx and a.vector and b.vector and not a.const and not b.const):
            return False
        if "XS1" in self.fx:
            # v1.6 XS1: a match of the same selectors fails too when the partner's window does not cover the
            # carrier's (carrier: lhs; group_right: rhs)
            c_node, p_node = (n.rhs, n.lhs) if n.card == "one_to_many" else (n.lhs, n.rhs)
            return not self._covers(c_node, p_node)
        return self._leaves(n.lhs) != self._leaves(n.rhs)

    @staticmethod
    def _scaled(d, other):
        """Direction of x * other as seen from x's direction set d."""
        if other.const and other.val is not None:
            if other.val == 0:
                return EMPTY
            if other.val < 0:
                return d_flip(d)
        return d

    @staticmethod
    def _lo_arith(op, a, b, val):
        if val is not None:
            return (val, False)
        la, lb = a.lo, b.lo
        if la is None or lb is None:
            return None
        if op == "+":
            return (la[0] + lb[0], la[1] or lb[1])
        if op == "*":
            if la[0] >= 0 and lb[0] >= 0:
                strict = lo_positive(la) and lo_positive(lb) and (la[1] or lb[1])
                return (la[0] * lb[0], strict)
            return None
        if op == "/":
            if b.const and b.val is not None:
                return (la[0] / b.val, la[1]) if b.val > 0 else None
            if la[0] >= 0 and lb[0] >= 0:
                return (0.0, lo_positive(la))
            return None
        if op in ("%", "^"):
            return NONNEG if (la[0] >= 0 and lb[0] >= 0) else None
        return None  # '-', atan2

    def _cmp_effect(self, n, a, b):
        op = n.op
        if a.is_scalar and not b.is_scalar:
            X, Y, opn, flipped = b, a, FLIP_CMP[op], True
        else:
            X, Y, opn, flipped = a, b, op, False
        if opn in (">", ">="):
            eff = d_union(X.dirs, d_flip(Y.dirs))
            nv, vi, need = eff[DOWN], eff[UP], "down"
        elif opn in ("<", "<="):
            eff = d_union(X.dirs, d_flip(Y.dirs))
            nv, vi, need = eff[UP], eff[DOWN], "up"
        else:
            eff = d_union(X.dirs, d_flip(Y.dirs))   # direction of X relative to Y
            c = d_causes(eff)
            nv, vi, need = c, c, "any change"
            if X.bin01 and Y.const and Y.val in (0.0, 1.0) and not eff[UP]:
                # D52: a 0/1 value that can only drop (`up` under scrape failure) leaves `== 1`/`!= 0`
                # and enters `== 0`/`!= 1`, never the other way
                if (opn == "==") == (Y.val == 1.0):
                    nv, vi = eff[DOWN], NOCAUSE
                else:
                    nv, vi = NOCAUSE, eff[DOWN]
        return X, Y, opn, eff, nv, vi, need, flipped

    def _cmp(self, n, a, b):
        X, Y, opn, eff, nv, vi, need, flipped = self._cmp_effect(n, a, b)
        mod = n.modifier_text()
        parts = self._partners(n, a, b)
        jl = X.jloss | Y.jloss | frozenset(k for _, k, _r in parts)
        vv = a.vector and b.vector and not a.const and not b.const
        ext = X.ext
        if n.return_bool and vv:
            ext = a.ext | b.ext
            jl, ext = self._carrier_effects(n, a, b, self._match_ids(n, a, b), parts, jl, ext)
        elif "XL2" in self.fx and Y.vector and "own" in Y.jloss:
            # v1.6 XL2: an own loss inside the threshold side is a presence gate for X's element (H2)
            jl = (jl - {"own"}) | X.jloss | {"entity"}
        pin = (a.pin if a.pin == b.pin else None) if (a.vector and b.vector) else X.pin
        jv = frozenset({POOL}) if jl else NOCAUSE
        nolab = self._res_nolab(n, a, b)
        if n.return_bool:
            self.st.flags.add("bool_comparison")
            val = None
            if a.val is not None and b.val is not None:
                val = 1.0 if holds(a.val, n.op, b.val) else 0.0
            fb = None
            if isinstance(X.fallback, float) and Y.val is not None:
                fb = 1.0 if holds(X.fallback, opn, Y.val) else 0.0
            ids = (self._match_ids(n, a, b) if (a.vector and b.vector)
                   else (X.ids if X.vector else frozenset()))
            d = D(down=nv, up=vi) if not (X.const and Y.const) else EMPTY
            return AV(is_scalar=a.is_scalar and b.is_scalar, const=a.const and b.const, val=val,
                      ids=ids, dirs=d, pooled=X.pooled or Y.pooled, vloss=X.vloss | Y.vloss | jv,
                      gain=X.gain | Y.gain, filt=X.filt or Y.filt or self._join_filters(n, a, b),
                      empt=X.empt or Y.empt,
                      absence=X.absence or Y.absence, fallback=fb, fb_idiom=X.fb_idiom or Y.fb_idiom,
                      lo=(0.0, False) if val is None else (val, False),
                      families=X.families | Y.families, ksm=X.ksm or Y.ksm, nolab=nolab, jloss=jl, ext=ext, pin=pin,
                      desc=f"({short(a.desc)} {n.op}{mod} {short(b.desc)}){d_str(d) if not d_empty(d) else ''}")
        value = a if (a.vector and b.vector) else X
        lo = value.lo
        if value is X and Y.const and Y.val is not None:
            t = Y.val
            if opn == ">":
                lo = lo_max(lo, (t, True))
            elif opn == ">=":
                lo = lo_max(lo, (t, False))
            elif opn == "==":
                lo = (t, False)
        fb = None
        if isinstance(X.fallback, float) and Y.const and Y.val is not None and holds(X.fallback, opn, Y.val):
            fb = X.fallback
        ids = self._match_ids(n, a, b) if (a.vector and b.vector) else X.ids
        return AV(is_scalar=False, const=a.const and b.const, val=None, ids=ids, dirs=value.dirs,
                  pooled=value.pooled, vloss=X.vloss | Y.vloss | nv | jv, gain=X.gain | Y.gain | vi,
                  filt=True, empt=X.empt or Y.empt or bool(nv), absence=X.absence or Y.absence,
                  fallback=fb, fb_idiom=X.fb_idiom or Y.fb_idiom, lo=lo,
                  families=value.families, ksm=X.ksm or Y.ksm, nolab=nolab, jloss=jl, ext=ext, pin=pin,
                  desc=f"({short(a.desc)} {n.op}{mod} {short(b.desc)})")

    def _set(self, n, a, b):
        mod = n.modifier_text()
        if n.op == "and":
            gate_loss = frozenset({POOL}) if self._partners(n, a, b) else NOCAUSE
            return a.with_(vloss=a.vloss | b.vloss | gate_loss, gain=a.gain | b.gain, filt=True,
                           empt=a.empt or b.empt or bool(b.vloss) or bool(gate_loss), absence=a.absence,
                           fallback=a.fallback if b.const else None,
                           desc=f"({short(a.desc)} and{mod}{'[unpinned gate]' if gate_loss else ''} "
                                f"{short(b.desc)})")
        if n.op == "unless":
            return a.with_(vloss=a.vloss | b.gain,
                           gain=a.gain | (frozenset({POOL}) if not b.const else NOCAUSE),
                           filt=True, empt=a.empt or bool(b.gain),
                           desc=f"({short(a.desc)} unless{mod} {short(b.desc)})")
        # or
        idiom = b.const and b.vector and not a.const
        # D89 (FK2): the label-less fallback element stands in for a's element only where a's elements carry no
        # labels either; for a keyed a (by/without groups, raw series) a's key vanishes and the fallback is
        # another element
        compat = idiom and (self._no_labels(n.lhs) if "FK2" in self.fx else not a.ids)
        # v1.6.2 XG1 (D1): an operand grouped only by labels no series is guaranteed to carry is label-less wherever
        # the series lack them, and the fallback then stands in as well. Both readings are kept: the fallback
        # mechanism below (as for `compat`) and the keyed group's own vanish (`empt` stays a.empt)
        maybe = idiom and not compat and "XG1" in self.fx and self._maybe_label_less(n.lhs)
        d = d_union(a.dirs, b.dirs)
        fb = a.fallback
        # D96 (FN15): an operand that already has a constant fallback always has the element; a second fallback
        # never applies (`(x or vector(0)) or vector(1)` falls back to 0)
        dead = "FN15" in self.fx and (compat or maybe) and a.fallback is not None
        if (compat or maybe) and not dead:
            c = b.val
            d = d_union(d, D(down={FALLBACK}) if c == 0 else d_both({FALLBACK}))
            fb = c if c is not None else "unknown"
        subst = self._or_subst(a, b)
        if subst:
            # D53 (gap O): when e1's element can vanish while e2 has the same key, e2's value replaces it
            d = d_union(d, d_both({POOL}))
        drop = self._fb_drop(n, a, b)
        if drop:
            # D95 (FN14): e1 can gain an element where the fallback stood: e1's value replaces the constant (for a
            # keyed e1 too: e1 may itself hold a label-less element, e.g. through an inner `or on()` fallback)
            d = d_union(d, d_both({POOL}))
        desc = f"({short(a.desc)} or{mod} {short(b.desc)})"
        if idiom:
            desc += "[fallback" + ("" if compat else "; operand may be label-less" if maybe
                                   else ", label sets differ") + "]"
        if subst:
            desc += "[substitution]"
        # D90 (FN6): the fallback element carries no identity label, but a's elements keep theirs (an aggregation
        # above still pools them)
        ids = a.ids if (idiom and "FN6" in self.fx) else a.ids & b.ids
        # D95 (FN14): with a keyed e1 under `or on()`, the fallback element vanishes when e1 gains one
        kdrop = drop and not compat
        # D97 (FN16): with a keyed e1 under `or on()`, the fallback element appears when e1 empties; an aggregation
        # above that pools it with e1's groups sees an element appear
        m = n.matching
        ongain = "FN16" in self.fx and idiom and not compat and m is not None and m[0] == "on" and not m[1]
        return AV(is_scalar=False, const=a.const and b.const, val=None, ids=ids, dirs=d,
                  pooled=a.pooled or b.pooled, vloss=a.vloss | b.vloss | (frozenset({POOL}) if kdrop else NOCAUSE),
                  gain=a.gain | b.gain | (frozenset({POOL}) if ongain else NOCAUSE),
                  filt=a.filt or b.filt, empt=(False if compat else a.empt) or b.empt or kdrop,
                  absence=a.absence or b.absence, fallback=fb, fb_idiom=a.fb_idiom or b.fb_idiom or idiom,
                  lo=_lo_min(a.lo, b.lo), families=a.families | b.families, ksm=a.ksm or b.ksm,
                  nolab=a.nolab and b.nolab, jloss=a.jloss | b.jloss, ext=a.ext | b.ext,
                  pin=a.pin if a.pin == b.pin else None, desc=desc)

    # --- functions ----------------------------------------------------------------------------------
    def _call(self, n):
        f = n.fname
        args = n.args
        vec_args = [a for a in args if a.kind not in ("str",)]
        if f in CONST_FNS:
            return AV(is_scalar=True, const=True, val=(math.pi if f == "pi" else None), lo=NONNEG,
                      desc=f"{f}()")
        if f == "vector":
            a = self.av(args[0])
            return a.with_(is_scalar=False, ids=frozenset(), nolab=True, desc=f"vector({a.desc})")
        if f == "scalar":
            a = self.av(args[0])
            # D55 (gap S): NaN unless the argument has exactly one element. P1 row (T2_DISCHARGE §10.5): for a
            # comparison parent, scalar(v) acts as a vanish when v can leave the one-element state (handled in
            # `_partners`); the NaN survives scalar arithmetic (D71, K5, in `_arith`).
            return a.with_(is_scalar=True, ids=frozenset(), sfn="S" in self.fx and not a.const, desc=f"scalar({short(a.desc)})")
        if f in ABSENCE_FNS:
            inner = self.av(args[0])
            # D54 (gap A): the absent element vanishes when the argument gains an element and appears when
            # the argument empties (any non-constant argument can be emptied by a partial loss)
            return AV(is_scalar=False, const=False, ids=frozenset(), absence=True, lo=(1.0, False),
                      families=inner.families, vloss=inner.gain if "A" in self.fx else NOCAUSE,
                      gain=frozenset({POOL}) if (not inner.const and "A" in self.fx) else NOCAUSE,
                      desc=f"{f}({short(inner.desc)})")
        if f in RANGE_FNS:
            inner = self.av(args[0])
            if f in NEGATIVE_DOMAIN_FNS:
                self.st.flags.add(f)
            c = d_causes(inner.dirs)
            if not c:
                d = EMPTY
            elif f in RANGE_INHERIT_FNS:
                d = inner.dirs
            elif f in RANGE_PRESENCE_FNS:
                d = EMPTY
            else:  # counters (reset artefacts when a pooled counter shrinks) and others
                d = d_both(c)
            vl, gn = inner.vloss, inner.gain
            # P1 row (T2_DISCHARGE §10.5), range function over a recorded series: as over a raw selector, plus
            # the recorded series' membership effects inside the window (below); `resolve` and `_appear`
            # continue into the definition (D56)
            if "T" in self.fx and (vl or gn):
                # D59 (gap T): the window aggregates samples; a series that vanishes at some evaluations
                # and not at others (vloss) or appears (gain) moves count/sum/max down/up, min the reverse
                if f in ("count_over_time", "sum_over_time", "max_over_time"):
                    d = d_union(d, D(down=vl, up=gn))
                elif f == "min_over_time":
                    d = d_union(d, D(up=vl, down=gn))
                elif f != "present_over_time":
                    d = d_union(d, d_both(vl | gn))
            if f in RANGE_INHERIT_FNS:
                lo = inner.lo
            elif f in NEGATIVE_DOMAIN_FNS:
                lo = None
            else:
                lo = NONNEG
            return inner.with_(is_scalar=False, dirs=d, lo=lo,
                               bin01=inner.bin01 and f in ("max_over_time", "min_over_time", "last_over_time"),
                               desc=f"{f}({short(inner.desc)}){d_str(d) if not d_empty(d) else ''}")
        if f in HISTOGRAM_FNS:
            x = self.av(args[-1])
            d = d_both({POOL} | d_causes(x.dirs)) if x.pooled else x.dirs
            return x.with_(ids=x.ids - {"le"}, dirs=d, lo=NONNEG,
                           desc=f"{f}({short(x.desc)}){d_str(d) if not d_empty(d) else ''}")
        if f in NATIVE_HIST_FNS:
            x = self.av(args[0])
            d = d_both({POOL} | d_causes(x.dirs)) if x.pooled else x.dirs
            return x.with_(dirs=d, lo=NONNEG, desc=f"{f}({short(x.desc)})")
        if f in TIME_OF_FNS:
            # P1 row (T2_DISCHARGE §10.5), time-of functions: element-wise and label-keeping; membership as the
            # argument, dir = {up, down} for any cause of the argument; the walks descend (D77, K11)
            if not args:
                return AV(is_scalar=False, const=True, lo=NONNEG, desc=f"{f}()")
            x = self.av(args[0])
            c = d_causes(x.dirs)
            return x.with_(dirs=d_both(c) if c else EMPTY, lo=NONNEG, fallback=None, desc=f"{f}({short(x.desc)})")
        if f == "timestamp":
            x = self.av(args[0])
            return x.with_(dirs=EMPTY, lo=NONNEG, fallback=None, desc=f"timestamp({short(x.desc)})")
        if f in MONOTONE_FNS:
            x = self.av(args[0])
            if "C3" in self.fx and f in SIGN_CHANGING_FNS and not x.const:
                self.st.flags.add(f)          # D64: values may turn negative (outside A0)
            return x.with_(lo=self._lo_fn(f, x, args), fallback=None,
                           desc=f"{f}({short(x.desc)})")
        if f in NONMONOTONE_FNS:
            x = self.av(args[0])
            c = d_causes(x.dirs)
            if c:
                self.st.flags.add("nonmonotone_fn")
            if "C3" in self.fx and f in SIGN_CHANGING_FNS and not x.const:
                self.st.flags.add(f)          # D64
            return x.with_(dirs=d_both(c) if c else EMPTY, lo=NONNEG if f == "abs" else None,
                           fallback=None, desc=f"{f}({short(x.desc)})")
        if f in ("label_replace", "label_join"):
            x = self.av(args[0])
            dst = args[1].val if len(args) > 1 and args[1].kind == "str" else None
            ids = x.ids | ({dst} & self.identity) if dst else x.ids
            return x.with_(ids=frozenset(ids), desc=f"{f}({short(x.desc)})")
        # unknown / info(): best-effort pass-through of the first vector argument
        if not vec_args:
            return AV(is_scalar=True, const=True, desc=f"{f}()")
        xs = [self.av(a) for a in vec_args]
        c = frozenset().union(*[d_causes(x.dirs) for x in xs])
        x0 = xs[0]
        return x0.with_(dirs=d_both(c) if c else EMPTY, lo=None, fallback=None,
                        pooled=any(x.pooled for x in xs), desc=f"{f}({short(x0.desc)})")

    def _lo_fn(self, f, x, args):
        lo = x.lo
        cval = None
        if len(args) > 1:
            cv = self.av(args[1])
            cval = cv.val
        if f == "clamp_min" and cval is not None:
            return lo_max(lo, (cval, False))
        if "FN2" in self.fx and f in ("clamp_max", "clamp", "round") and len(args) > 1:
            # D87 (FN2): clamp_max(x, c) <= c and clamp(x, a, b) <= b, so the lower bound is min(lo, upper bound);
            # round(x, t) can round down to a multiple of t. A non-constant parameter (outside F_core): unknown
            if f == "round":
                if lo is None or cval is None or not cval > 0:
                    return None
                return (math.floor(lo[0] / cval) * cval, False)
            hi = cval if f == "clamp_max" else (self.av(args[2]).val if len(args) > 2 else None)
            if hi is None or (f == "clamp" and cval is None):
                return None
            low = lo_max(lo, (cval, False)) if f == "clamp" else lo
            return _lo_min(low, (hi, False))
        if f in ("clamp_max", "clamp"):
            return lo if f == "clamp_max" else (lo_max(lo, (cval, False)) if cval is not None else lo)
        if lo is None:
            return None
        if f in ("round", "floor"):
            return (math.floor(lo[0]), False)
        if f == "ceil":
            return (lo[0], False)
        if f == "sqrt":
            return (math.sqrt(lo[0]), lo[1]) if lo[0] >= 0 else None
        if f == "exp":
            try:
                return (math.exp(lo[0]), lo[1])
            except OverflowError:
                return None
        if f == "sgn":
            return (1.0, False) if lo_positive(lo) else (0.0, False) if lo[0] >= 0 else None
        if f in ("ln", "log2", "log10"):
            return None
        return lo

    # ===================================================================== output-path walk ===
    def resolve(self, n, under_cmp=False, top=True):
        k = n.kind
        if k == "paren":
            return self.resolve(n.expr, under_cmp, top)
        if k == "neg":
            return self.resolve(n.expr, under_cmp, False)
        if k == "bin":
            if n.op in SET_OPS:
                return self._resolve_set(n, under_cmp, top)
            if n.op in CMP_OPS and not n.return_bool:
                return self._resolve_cmp(n)
            r = Res()
            if n.op in CMP_OPS:  # bool comparison on the output path: every element is an alert
                r.pooled_rel = self.av(n.lhs).pooled or self.av(n.rhs).pooled
            for side in (n.lhs, n.rhs):
                if self.av(side).vector:
                    r.add(self.resolve(side, under_cmp, False))
            return r
        if k == "agg":
            A = self.av(n)
            # D107 (XC2): XC1 asks whether this aggregation itself pools, not whether its input carries a pooled
            # value (A.pooled is inherited, e.g. from a `count by (job)` partner below an entity-local `sum by (pod)`)
            local = not (self.st.agg_pools.get(id(n), A.pooled) if "XC2" in self.fx else A.pooled)
            if under_cmp:
                if "XC1" in self.fx and local:
                    # D101 (XC1): an entity-local aggregation is transparent for the gates in its argument: a gate
                    # that closes removes the group's member and so the group (H2, M-vanish)
                    sub = self.resolve(n.expr, True, False)
                    return Res(hazards=[replace(h, subtypes=set(h.subtypes) | {"L3b"})
                                        for h in sub.hazards if h.cls == "H2"])
                return Res()
            r = self.resolve(n.expr, False, False)
            if "XC1" in self.fx and local:
                r.hazards = [replace(h, subtypes=set(h.subtypes) | {"L3b"}) if h.cls == "H2" else h
                             for h in r.hazards]
            if A.pooled:
                r.pooled_rel = True
                if A.empt:
                    r.hazards.append(Hazard(
                        "H3", {"L3b"}, "(none: aggregation output)",
                        f"{short(A.desc)}: pooled aggregation over a filtered input is the alert output; "
                        f"deleting every entity that passes the filter empties the group while the "
                        f"other entities still report", node=n))
                else:
                    r.explain.append(f"{short(A.desc)}: pooled output without a threshold above it; "
                                     f"persists under admissible deletion")
            elif "FN12" in self.fx and A.empt and POOL in A.vloss:
                # D93 (FN12): a per-target group is the output, and an element under it can be removed by a
                # pooled or unpinned partner (gate, vector threshold, join) whose support other entities supply
                r.hazards.append(Hazard(
                    "H3", {"L3b"}, "(none: aggregation output)",
                    f"{short(A.desc)}: the aggregation output's elements can be removed by a partner that other "
                    f"entities supply; deleting them empties the group while its own series still report",
                    node=n))
            return r
        if k == "rec" and "R" in self.fx:
            # D56 (gap R): the output/threshold/gate path continues into the recording rule's definitions
            r = Res()
            for d in n.defs:
                r.add(self.resolve(d.node, under_cmp, top))
            return r
        if k == "call":
            f = n.fname
            if f in ABSENCE_FNS:
                r = Res(absence=True, explain=[f"{f}(...) fires only on total absence"])
                if "A" not in self.fx:
                    return r
                # D54 (gap A): the absent element vanishes when its argument gains an element
                arg = n.args[0].sel if n.args[0].kind == "matrix" else n.args[0]
                found = False
                for causes, comp, path, node, cls in self._appear(arg):
                    if causes & {POOL, FALLBACK}:
                        found = True
                        r.hazards.append(Hazard(cls, {"L3b"}, f"absent: {comp}",
                                                f"{f}(...) vanishes when its argument gains an element: {path}",
                                                gate="absent" if cls == "H2" else None, node=node))
                inner = self.av(n.args[0])
                if not found and inner.gain & {POOL, FALLBACK}:
                    r.hazards.append(Hazard("H3", {"L3b"}, "absent: argument can gain elements",
                                            f"{f}({short(inner.desc)}) vanishes when its argument gains an "
                                            f"element under a partial loss", node=n))
                return r
            if f in HISTOGRAM_FNS or f in NATIVE_HIST_FNS:
                if under_cmp:
                    return Res()
                r = self.resolve(n.args[-1], False, False)
                if self.av(n).pooled:
                    r.pooled_rel = True
                return r
            if f in ELEMENT_FNS or ("K11" in self.fx and f in TIME_OF_FNS and n.args):
                # D77 (K11): time-of functions (hour, minute, day_of_week, ...) map each element's value and
                # keep the element, so the output path continues into their argument. P1 row: a time-of
                # function moves its value either way and keeps membership.
                return self.resolve(n.args[0], under_cmp, False)
            if "R" in self.fx and n.args and n.args[0].kind == "matrix" and n.args[0].sel.kind == "rec":
                # D56 (gap R): a range function over a recorded series
                return self.resolve(n.args[0].sel, under_cmp, False)
            return Res()
        return Res()

    def _resolve_set(self, n, under_cmp, top):
        # v1.6 XB1: off the spine (below a top-level `bool` comparison, arithmetic, a function or a negation; `top`
        # is False there) the gate is inside the pre-threshold expression too: its closing removes that element
        offspine = "XB1" in self.fx and not top and not under_cmp
        if n.op == "or":
            r = self.resolve(n.lhs, under_cmp, top).add(self.resolve(n.rhs, under_cmp, top))
            if not under_cmp and self._fb_drop(n, self.av(n.lhs), self.av(n.rhs)):
                # D95 (FN14): the fallback element on the output is dropped when the other branch gains one
                r.hazards.append(Hazard(
                    "H2", {"L3a", "L3b"} if offspine else {"L3a"},
                    f"or{n.modifier_text()} fallback: dropped when the other branch gains an element",
                    f"{short(self.av(n).desc)}: the constant element is output only while the other branch is "
                    f"empty; the loss can make that branch gain an element (e.g. through `unless`), which drops it",
                    node=n))
            return r
        r = self.resolve(n.lhs, under_cmp, top)
        n0 = len(r.hazards)
        B = self.av(n.rhs)
        mod = n.modifier_text()
        # D101 (XC1): below a comparison the gate is inside the pre-threshold value: its closing removes the
        # pre-threshold element (M-vanish) as well as the output (M-persist reading of D14)
        gsub = {"L3a", "L3b"} if ((under_cmp and "XC1" in self.fx) or offspine) else {"L3a"}
        if n.op == "and":
            rb = self.resolve(n.rhs, False, False)
            for h in rb.hazards:
                r.hazards.append(Hazard("H2", set(gsub), f"and gate: {h.comparator}",
                                        f"gate `and{mod}` closes: {h.path}", gate="and", node=h.node))
            parts = self._partners(n, self.av(n.lhs), B)
            if any(role == "partner" for _s, _k, role in parts):
                gnode = n.rhs
                while gnode.kind == "paren":
                    gnode = gnode.expr
                if not (gnode.kind == "bin" and gnode.op in CMP_OPS and not gnode.return_bool):
                    gnode = n.lhs
                    while gnode.kind == "paren":
                        gnode = gnode.expr
                    if not (gnode.kind == "bin" and gnode.op in CMP_OPS and not gnode.return_bool):
                        gnode = n
                r.hazards.append(Hazard(
                    "H2", set(gsub), f"and gate: matched{mod} without an entity identity label",
                    f"gate `and{mod}`: {short(B.desc)} is matched without an entity identity label, so the "
                    f"gate element of a surviving entity can be supplied by other entities (pooled presence); "
                    f"deleting them closes the gate while the gated series still report", gate="and",
                    node=gnode, partners=((n, n.rhs),)))
            if any(role == "kept" for _s, _k, role in parts):
                # D58 (gap V(ii)): the gated pooled group can lose all its contributors while the gate's
                # matching element (other selectors) still reports
                knode = n.lhs
                while knode.kind == "paren":
                    knode = knode.expr
                r.hazards.append(Hazard(
                    "H3", {"L3b"}, f"and: gated pooled group can vanish",
                    f"`and{mod}`: the gated pooled value {short(self.av(n.lhs).desc)} can lose its whole group "
                    f"while the gate side's matching element still reports", node=knode))
            if "FN11" in self.fx and B.vector and B.jloss and not any(role == "partner" for _s, _k, role in parts):
                # D92 (FN11): the gate side's element can vanish with an unpinned join partner inside it (D47)
                # while the gated element and the gate side's own series still report: the gate closes
                r.hazards.append(Hazard(
                    "H2", set(gsub), f"and gate: gate side has an unpinned join partner",
                    f"gate `and{mod}`: {short(B.desc)} can lose its element because a vector-matching partner "
                    f"inside it is matched without an entity identity label; deleting the entities that supply "
                    f"it closes the gate while the gated series still report", gate="and", node=n,
                    partners=self._entity_partner_sides(n.rhs)))
            r.comparators += [f"and gate: {c}" for c in rb.comparators]
            r.explain += [f"and gate: {e}" for e in rb.explain]
            r.pooled_rel = r.pooled_rel or rb.pooled_rel or B.pooled
            r.fb_masks = r.fb_masks or rb.fb_masks
            r.fb_sides |= rb.fb_sides
            if not rb.hazards and B.vector and not parts:
                r.explain.append(f"and gate {short(B.desc)}: cannot close under admissible deletion")
            self._gate_fallback(n, r, n0, top, under_cmp)
            return r
        # unless: B suppresses A where B has matching elements; deletion must make B *appear*
        for causes, comp, path, node, _cls in self._appear(n.rhs):
            if causes & {POOL, FALLBACK}:
                r.hazards.append(Hazard("H2", set(gsub), f"unless gate: {comp}",
                                        f"gate `unless{mod}`: B can appear under deletion: {path}",
                                        gate="unless", node=node))
        r.pooled_rel = r.pooled_rel or B.pooled
        if top and self._absence_via_unless(n.lhs, n.rhs):
            r.absence = True
            r.explain.append(f"`unless` on presence of the primary series ({short(B.desc)}): fires on absence")
        self._gate_fallback(n, r, n0, top, under_cmp)
        return r

    def _gate_leaves(self, n):
        """The spine leaves below a gate's kept side (parentheses, and/unless left sides, both `or` branches,
        recording-rule definitions), as acore.spine."""
        while n.kind == "paren":
            n = n.expr
        if n.kind == "bin" and n.op in ("and", "unless"):
            return self._gate_leaves(n.lhs)
        if n.kind == "bin" and n.op == "or":
            return self._gate_leaves(n.lhs) + self._gate_leaves(n.rhs)
        if n.kind == "rec" and n.defs:
            return [x for d in n.defs for x in self._gate_leaves(d.node)]
        return [n]

    @staticmethod
    def _thr_reaches_fallback(opn, X, Y):
        """v1.6.2 XV1: can the vector threshold Y reach a value at which X's known fallback value violates `X opn Y`?
        Only lower bounds are tracked (values >= 0): under `<` the threshold must reach <= the fallback value, under
        `<=` strictly below it (`(x or vector(0)) <= y` never resolves through the fallback)."""
        fv = X.fallback
        if not isinstance(fv, float) or X.fb_partial or opn not in ("<", "<=") or Y.lo is None:
            return True
        lo, strict = Y.lo
        return (lo < fv or (lo == fv and not strict)) if opn == "<" else lo < fv

    def _holds_on_fallback(self, leaf):
        """XF1: the leaf can hold through a fallback: its (pre-threshold) value has the fallback mechanism and, for a
        filter with a known constant fallback and a constant threshold, the fallback value satisfies the comparison."""
        if self.av(leaf).const:
            return False
        if leaf.kind == "bin" and leaf.op in CMP_OPS and not leaf.return_bool:
            a, b = self.av(leaf.lhs), self.av(leaf.rhs)
            if a.vector and b.vector and not a.const and not b.const:
                return FALLBACK in d_causes(a.dirs)
            X, Y, opn = self._cmp_effect(leaf, a, b)[:3]
            if FALLBACK not in d_causes(X.dirs):
                return False
            if isinstance(X.fallback, float) and Y.const and Y.val is not None:
                return holds(X.fallback, opn, Y.val)
            return True
        return FALLBACK in d_causes(self.av(leaf).dirs)

    def _gate_fallback(self, n, r, n0, top, under_cmp):
        """v1.6.1 XF1 (A_core v2c, corrected W3 item 3): on the spine, a gate of `n` that can close (an H2 gate hazard
        was added at `n`) while a leaf below it holds through a fallback gives (H2, M-fallback) (R5)."""
        if "XF1" not in self.fx or under_cmp or not top:
            return
        if not any(h.cls == "H2" and h.gate in ("and", "unless") for h in r.hazards[n0:]):
            return
        if any(self._holds_on_fallback(x) for x in self._gate_leaves(n.lhs)):
            r.hazards.append(Hazard("H2", set(), f"{n.op} gate over a fallback leaf",
                                    f"gate `{n.op}{n.modifier_text()}` can close while the kept element holds "
                                    f"through a fallback that satisfies its comparison (M-fallback)",
                                    gate=n.op, node=n, fb=True))

    def _resolve_cmp(self, n):
        a, b = self.av(n.lhs), self.av(n.rhs)
        X, Y, opn, eff, nv, vi, need, flipped = self._cmp_effect(n, a, b)
        mod = n.modifier_text()
        ytxt = fmt(Y.val) if (Y.const and Y.val is not None) else short(Y.desc)
        comp = f"{opn}{mod} {ytxt}" + (" (scalar on the left; flipped)" if flipped else "")
        r = Res(comparators=[comp])
        if X.const and Y.const:
            r.explain.append(f"constant comparison {comp}")
            return r
        r.pooled_rel = X.pooled or Y.pooled
        head = f"{short(X.desc)} {opn}{mod} {ytxt}"
        # L3a: the pre-threshold value persists and moves towards "not violated"
        if POOL in nv:
            if self._lo_allows(opn, X, Y, eff):
                subst = self._subst_sides(n)
                r.hazards.append(Hazard("H3", {"L3a"}, comp,
                                        f"{head}: resolution needs {need}; dir={d_str(eff)} (pool) => reachable",
                                        node=n, partners=subst))
                top = self._top_subst(n) if "K12" in self.fx else ()
                if top:
                    # D78 (K12): an `or` branch whose value reaches the comparison unaggregated substitutes
                    # for a lost (or appearing) one: the substitute at the top is M-fallback (PROOFS T2,
                    # lemma 6), like a constant fallback (H3-fallback)
                    r.hazards.append(Hazard("H3-fallback", {"L3a"}, comp,
                                            f"{head}: an `or` branch substitutes its value for the other "
                                            f"branch's at the same key (telemetry fallback)",
                                            node=n))
            else:
                r.explain.append(f"{head}: dir={d_str(eff)} but lower bound {X.lo} keeps the existing value violated")
        # L3b: the pre-threshold value itself can vanish while the inputs still report
        if X.empt or (Y.vector and Y.empt):
            r.hazards.append(Hazard("H3", {"L3b"}, comp,
                                    f"{head}: pre-threshold value can vanish (pooled aggregation over a filtered "
                                    f"input emptied by deletion) while input selectors still return data",
                                    node=n))
        # D47: the compared element can vanish with an unpinned join partner. Manifestation follows the
        # v1 probe: a partner inside X makes the pre-threshold value vanish (L3b); a partner only in the
        # vector threshold Y removes the output while X persists (L3a).
        J = self.av(n).jloss
        own = self._partners(n, a, b)
        for tag in ("entity", "pooled"):
            if tag not in J:
                continue
            in_x = tag in X.jloss or any(s == "lhs" and k == tag for s, k, _r in own)
            sub = {"L3b"} if in_x else {"L3a"}
            if "FN3" in self.fx and in_x and Y.vector and (
                    tag in Y.jloss or any(s == "rhs" and k == tag for s, k, _r in own)):
                # D88 (FN3): the threshold side's element can vanish on its own too (M-persist)
                sub = {"L3a", "L3b"}
            where = "the pre-threshold value" if in_x else "the vector threshold"
            if tag == "entity":
                r.hazards.append(Hazard("H2", sub, f"join: {comp}",
                                        f"{head}: {where} can vanish because a vector-matching partner is matched "
                                        f"without an entity identity label (other entities supply it); deleting "
                                        f"them removes the output element while the inputs still return data",
                                        gate="join", node=n, partners=self._entity_partner_sides(n)))
            else:
                r.hazards.append(Hazard("H3", sub, comp,
                                        f"{head}: {where} can vanish because a pooled operand's group (matched on "
                                        f"non-identity labels) can lose all its contributors while other groups of "
                                        f"the same selectors still return data", node=n))
        if "XL2" in self.fx and "own" in X.jloss:
            # v1.6 XL2: the carrier of a one-to-one match that drops every pinning label loses its own series; the
            # unpinned key vanishes while the partner's entities still report ("own" end point: H3 as well as H2)
            r.hazards.append(Hazard("H3", {"L3b"}, comp,
                                    f"{head}: lost carrier: the pre-threshold element's own series can be lost "
                                    f"while its unpinned key's partner still reports", node=n))
        # fallback (`or <constant>`)
        if FALLBACK in nv:
            ok = True
            if isinstance(X.fallback, float) and Y.const and Y.val is not None and \
                    not (X.fb_partial and "FN8" in self.fx):
                ok = not holds(X.fallback, opn, Y.val)
            if ok:
                r.hazards.append(Hazard("H3-fallback", {"L3a"}, comp,
                                        f"{head}: an `or <constant>` branch keeps the output present with a "
                                        f"value on the non-violated side when its operand vanishes",
                                        node=n))
        elif "XV1" in self.fx and FALLBACK in d_causes(X.dirs) and Y.vector and not Y.const and \
                (d_causes(Y.dirs) if need == "any change" else d_flip(Y.dirs)[DOWN if need == "down" else UP]) and \
                self._thr_reaches_fallback(opn, X, Y):
            # v1.6.2 XV1 (D3; B4 rules 71011518, 71017357): the fallback value lies on the non-violated side (e.g. 0
            # under `<`), so the fallback alone never resolves; but the vector threshold can move across it after the
            # same loss, and the alert then resolves while its element exists only through the fallback (M-fallback)
            r.hazards.append(Hazard("H3-fallback", {"L3a"}, comp,
                                    f"{head}: the operand can be held by its `or <constant>` fallback while the vector "
                                    f"threshold moves across the fallback value",
                                    node=n))
        if X.fb_idiom or (Y.vector and Y.fb_idiom):
            r.fb_masks = True
            if isinstance(X.fallback, float) and Y.const and Y.val is not None:
                r.fb_sides.add("violated" if holds(X.fallback, opn, Y.val) else "healthy")
            else:
                r.fb_sides.add("unknown")
        if X.absence or (Y.vector and Y.absence):
            r.absence = True
            r.explain.append(f"{head}: compares absent(...)")
        if isinstance(X.fallback, float) and Y.const and Y.val is not None and holds(X.fallback, opn, Y.val):
            r.absence = True
            r.explain.append(f"{head}: fires on total absence (fallback value {fmt(X.fallback)} violates)")
        if not r.hazards and not r.absence:
            if d_empty(eff) and not X.pooled and not Y.pooled:
                r.explain.append(f"{head}: per-entity value (no pooled aggregation): deletion only removes instances")
            elif POOL not in nv:
                r.explain.append(f"{head}: resolution needs {need}; dir={d_str(eff)} => not reachable by deletion")
        for side in (n.lhs, n.rhs):
            if self.av(side).vector:
                sub = self.resolve(side, True, False)
                r.add(sub)
        return r

    @staticmethod
    def _lo_allows(opn, X, Y, eff):
        """Can the existing pre-threshold value reach the non-violated side (lower bound check)?

        Only lower bounds are tracked (domain assumption: values >= 0), so this can only rule out
        resolutions that need the value to *decrease* below the bound."""
        if not (X.vector and Y.const and Y.val is not None):
            return True
        lo, t = X.lo, Y.val
        if lo is None:
            return True
        up, down = POOL in eff[UP], POOL in eff[DOWN]
        below_ok = lo[0] < t                                  # some existing value < t
        at_ok = lo[0] < t or (lo[0] == t and not lo[1])       # some existing value <= t
        if opn == ">":
            return at_ok
        if opn == ">=":
            return below_ok
        if opn == "==":   # firing at X == t; resolution needs X != t
            return up or (down and below_ok)
        if opn == "!=":   # firing at X != t; resolution needs X == t
            return (up and below_ok) or (down and at_ok)
        return True

    def _appear(self, n):
        """(causes, comparator, path, node, class) for ways deletion can make elements of n appear."""
        k = n.kind
        if k in ("paren", "neg"):
            return self._appear(n.expr)
        if k == "rec" and "R" in self.fx:
            # D56 (gap R): the appear walk continues into the recording rule's definitions
            return [x for d in n.defs for x in self._appear(d.node)]
        if k == "bin":
            if n.op in ("and", "or"):
                rhs_app = self._appear(n.rhs)
                out = self._appear(n.lhs) + rhs_app
                if n.op == "and" and "XC4" in self.fx:
                    # D110 (XC4): the left element appears because the gate side gained its match: a gate conjunct
                    # (H2; fuzz/attrib.py APPEARED rule for `and`), also when the gate side appears by a value change
                    out += [(c, f"and gate: {comp}", f"gate `and{n.modifier_text()}` opens: {path}", node, "H2")
                            for c, comp, path, node, cls in rhs_app if cls != "H2"]
                if n.op == "or" and "FN13" in self.fx:
                    a, b = self.av(n.lhs), self.av(n.rhs)
                    m = n.matching
                    if b.const and b.vector and not a.const and (
                            (m is not None and m[0] == "on" and not m[1]) or self._no_labels(n.lhs)):
                        # D94 (FN13): the constant fallback element appears when the other branch loses its last
                        # element (all of its targets lost while the rule's other series still report)
                        out.append((frozenset({FALLBACK}), f"or{n.modifier_text()} fallback appears",
                                    f"{short(a.desc)} or{n.modifier_text()} {short(b.desc)}: the constant fallback "
                                    f"element appears when the other branch loses its last element", n, "H2"))
                return out
            if n.op == "unless":
                out = self._appear(n.lhs)
                if "A" in self.fx and self._unless_rhs_can_vanish(n):
                    # D54: an element of A appears when B's matching element vanishes on its own
                    out.append((frozenset({POOL}), f"unless{n.modifier_text()} B vanishes",
                                f"{short(self.av(n.lhs).desc)} unless{n.modifier_text()} "
                                f"{short(self.av(n.rhs).desc)}: B's matching element can vanish while A's survives",
                                n, "H2"))
                return out
            out = []
            if n.op in CMP_OPS and not n.return_bool:
                a, b = self.av(n.lhs), self.av(n.rhs)
                X, Y, opn, eff, nv, vi, need, flipped = self._cmp_effect(n, a, b)
                if vi:
                    ytxt = fmt(Y.val) if (Y.const and Y.val is not None) else short(Y.desc)
                    out.append((vi, f"{opn} {ytxt}",
                                f"{short(X.desc)} {opn} {ytxt}: dir={d_str(eff)} reaches the matching side", n,
                                "H3"))
            for side in (n.lhs, n.rhs):
                if self.av(side).vector:
                    out += self._appear(side)
            return out
        if k == "agg":
            return self._appear(n.expr)
        if k == "call" and n.fname in ABSENCE_FNS:
            A = self.av(n)
            if A.gain and "A" in self.fx:
                # D54 (gap A): absent(...) appears when its argument is emptied by a partial loss
                return [(A.gain, f"{n.fname}(...) appears",
                         f"{short(A.desc)} appears when its argument loses its last element", n, "H2")]
            return []
        if k == "call" and (n.fname in ELEMENT_FNS or n.fname in HISTOGRAM_FNS):
            return self._appear(n.args[-1] if n.fname in HISTOGRAM_FNS else n.args[0])
        if "K11" in self.fx and k == "call" and n.fname in TIME_OF_FNS and n.args:
            return self._appear(n.args[0])          # D77 (K11)
        if "R" in self.fx and k == "call" and n.args and n.args[0].kind == "matrix":
            return self._appear(n.args[0].sel)      # D56: range functions over recorded series
        return []

    def _unless_rhs_can_vanish(self, n):
        """Can B of `A unless B` lose its matching element while A's element survives?"""
        A, B = self.av(n.lhs), self.av(n.rhs)
        if B.const or not B.vector:
            return False
        if B.absence:
            return bool(B.vloss)
        if B.vloss or B.empt or B.jloss:
            return True
        if "XS1" in self.fx:
            return self._unpinned(n, B) and not self._covers(n.lhs, n.rhs)
        return self._unpinned(n, B) and _leaf_keys(n.rhs) != _leaf_keys(n.lhs)

    @staticmethod
    def _absence_via_unless(lhs, rhs):
        has_filter = any(x.kind == "bin" and x.op in CMP_OPS and not x.return_bool for x in walk_local(lhs))
        if not has_filter:
            return True
        past = {x.name for x in walk_local(lhs) if x.kind in ("sel",) and x.offset}
        past |= {x.name for x in walk_local(lhs) if x.kind == "rec" and x.sel.offset}
        now = {x.name for x in walk_local(rhs) if x.kind == "sel" and not x.offset}
        now |= {x.name for x in walk_local(rhs) if x.kind == "rec" and not x.sel.offset}
        return bool(past & now)


def _lab_union(a, b):
    """Union of two `_out_labels` results."""
    (ka, xa), (kb, xb) = a, b
    if ka and kb:
        return (True, xa | xb)
    if ka:
        return (False, xb - xa)
    if kb:
        return (False, xa - xb)
    return (False, xa & xb)


def _lo_min(a, b):
    if a is None or b is None:
        return None
    if a[0] != b[0]:
        return a if a[0] < b[0] else b
    return (a[0], a[1] and b[1])


def _leaf_keys_v11(node):
    """v1.1 leaf keys: recording-rule references opaque, offsets included (kept for ablation)."""
    out = set()
    for x in walk_local(node):
        if x.kind == "sel":
            out.add(("sel", x.name, tuple(sorted(tuple(m) for m in x.matchers)), x.offset))
        elif x.kind == "rec":
            out.add(("rec", x.name, tuple(sorted(tuple(m) for m in x.sel.matchers)), x.sel.offset))
    return frozenset(out)


def _leaf_keys(node):
    """Raw leaf selectors of a sub-expression: recording-rule references are expanded into their
    definitions (with the reference's own matchers attached); unresolved references stay opaque.
    Offsets are ignored: post-drain, `x` and `x offset d` read the series of the same targets."""
    out = set()

    def visit(n, extra):
        for x in walk_local(n):
            if x.kind == "sel":
                out.add(("sel", x.name, tuple(sorted(tuple(m) for m in x.matchers)), extra))
            elif x.kind == "rec":
                em = extra + tuple(sorted(tuple(m) for m in x.sel.matchers if m[0] != "__name__"))
                if x.defs:
                    for d in x.defs:
                        visit(d.node, em)
                else:
                    out.add(("rec", x.name, em, ()))

    visit(node, ())
    return frozenset(out)


# v1.6 XS1: sample windows of the raw selectors (rq2_theory/v2 WARNING_PATH_PROOF, covers / R4)
NEED_TWO_SAMPLES = frozenset({"rate", "irate", "increase", "delta", "idelta", "deriv", "predict_linear"})
LOOKBACK_S = 300.0


def _leaves_exact(node):
    """{(name, matchers, offset_s, window_s, samples needed)} of the raw selectors under node, or None when a
    window is not known (a recorded series, a subquery, `@`, absent())."""
    out = set()
    ok = [True]

    def visit(x, length, need):
        k = x.kind
        if k == "sel":
            if x.at:
                ok[0] = False
            out.add((x.name, tuple(sorted(tuple(m) for m in x.matchers)), getattr(x, "offset_s", 0.0),
                     length, need))
        elif k in ("rec", "subq"):
            ok[0] = False
        elif k == "call" and x.fname in ABSENCE_FNS:
            ok[0] = False
        elif k == "call" and x.fname in RANGE_FNS and x.args and x.args[0].kind == "matrix":
            visit(x.args[0].sel, x.args[0].range_s, 2 if x.fname in NEED_TWO_SAMPLES else 1)
            for a in x.args[1:]:
                visit(a, LOOKBACK_S, 1)
        else:
            for c in _kids(x):
                visit(c, LOOKBACK_S, 1)

    visit(node, LOOKBACK_S, 1)
    return frozenset(out) if ok[0] else None


def _kids(x):
    k = x.kind
    if k in ("paren", "neg", "agg", "subq"):
        return [x.expr] + ([x.param] if k == "agg" and getattr(x, "param", None) is not None else [])
    if k == "bin":
        return [x.lhs, x.rhs]
    if k == "call":
        return list(x.args)
    if k == "matrix":
        return [x.sel]
    return []


def _window_covers(wa, wb):
    """Presence of the series in window wa (enough samples) implies its presence in window wb."""
    if wa[0] != wb[0] or wa[1] != wb[1]:
        return False
    a0, a1 = wa[2], wa[2] + wa[3]
    b0, b1 = wb[2], wb[2] + wb[3]
    return b0 <= a0 and a1 <= b1 and wb[4] <= wa[4]


def _is_ksm(sel):
    name = sel.name or ""
    if name.startswith("kube_state_metrics"):
        return False
    if name.startswith("kube_"):
        return True
    return sel.eq_matchers().get("job") == "kube-state-metrics"


def analyze_expr(expr, recording_rules=(), identity=DEFAULT_IDENTITY_LABELS, source_key="test",
                 source_repo="test", file_path="test.yaml"):
    """Convenience wrapper used by tests: analyse one expression (recording rules in the same file)."""
    from .recording import RecordingIndex
    recs = []
    for i, r in enumerate(recording_rules):
        if isinstance(r, tuple):
            r = {"record": r[0], "expr": r[1]}
        r = dict(r)
        r.setdefault("rule_id", f"rec{i}")
        r.setdefault("source_key", source_key)
        r.setdefault("source_repo", source_repo)
        r.setdefault("file_path", file_path)
        recs.append(r)
    an = Analyzer(identity, RecordingIndex(recs))
    return an.analyze(expr, source_key, source_repo, file_path)
