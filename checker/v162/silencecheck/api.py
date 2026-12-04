"""Stable single entry point of the checker (see ../API.md).

`classify(expr, rec_index=None, identity=None, ...)` and `classify_rule(rule, ...)` return the same
classification as `run_checker.py`, plus the formal-model manifestations. Every call builds its own
`Analyzer`, so the functions keep no state between calls.
"""
from __future__ import annotations

from collections.abc import Mapping

from .analyzer import CHECKER_FIXES, Analyzer
from .config import (DEFAULT_CONTRACT, DEFAULT_IDENTITY_LABELS, DEFAULT_INSTANCE_RELABELLED,
                     DEFAULT_NONPINNING_LABELS)
from .contract import CONTRACTS, def_config, exp_config, ownership, selectors, stress_config
from .recording import RecordingIndex
from .tree import walk

API_VERSION = 1
M_ALIAS = {"L3a": "M-persist", "L3b": "M-vanish"}
SOURCE_FIELDS = ("source_key", "source_repo", "file_path")


def manifestation(subtype, classes=()):
    """Formal model v2 name of the L3 subtype (L3a -> M-persist, L3b -> M-vanish; H3-fallback -> M-fallback)."""
    if not subtype:
        return None
    parts = [M_ALIAS.get(x, x) for x in subtype.split("+")]
    if "H3-fallback" in (classes or ()):
        parts.append("M-fallback")
    return "+".join(parts)


def identity_config(identity=None):
    """(identity labels, non-pinning labels, instance_relabelled) from the `identity` argument (the "def" contract
    when None; api.classify* resolve None to the shipped default contract instead, see `resolve_contract`)."""
    if identity is None:
        return tuple(DEFAULT_IDENTITY_LABELS), tuple(DEFAULT_NONPINNING_LABELS), DEFAULT_INSTANCE_RELABELLED
    if isinstance(identity, Mapping):
        ids = identity.get("identity")
        nonpin = identity.get("nonpinning")
        rel = identity.get("instance_relabelled")
        return (tuple(DEFAULT_IDENTITY_LABELS if ids is None else ids),
                tuple(DEFAULT_NONPINNING_LABELS if nonpin is None else nonpin),
                DEFAULT_INSTANCE_RELABELLED if rel is None else bool(rel))
    if isinstance(identity, str):
        identity = [x.strip() for x in identity.split(",") if x.strip()]
    return tuple(identity), tuple(DEFAULT_NONPINNING_LABELS), DEFAULT_INSTANCE_RELABELLED


def _composite(identity):
    if isinstance(identity, Mapping) and identity.get("composite"):
        return {k: tuple(v) for k, v in identity["composite"].items()}
    return None


def recording_index(rec_index=None, source=None):
    """A RecordingIndex from None, a RecordingIndex, a list of records / (name, expr) pairs, or {name: expr}.
    Records without source fields get the rule's (`source`), so lookups from that rule find them."""
    if isinstance(rec_index, RecordingIndex):
        return rec_index
    source = source or {}
    if rec_index is None:
        items = []
    elif isinstance(rec_index, Mapping):
        items = [{"record": k, "expr": v} for k, v in rec_index.items()]
    else:
        items = list(rec_index)
    recs = []
    for i, r in enumerate(items):
        if isinstance(r, (tuple, list)):
            r = {"record": r[0], "expr": r[1], **({"labels": r[2]} if len(r) > 2 else {})}
        r = dict(r)
        r.setdefault("rule_id", f"rec{i}")
        for f in SOURCE_FIELDS:
            if r.get(f) is None:
                r[f] = source.get(f)
        recs.append(r)
    return RecordingIndex(recs)


def warn_pairs(an, row):
    """Warn(r) of theorem T2: the (class, manifestation) pairs of the hazard paths, class in {H2, H3}
    (H3-fallback is an H3 path with M-fallback). Empty unless the rule is L3."""
    last = getattr(an, "last", None)
    if row.get("level") != "L3" or not last:
        return []
    out = set()
    for h in last[1].hazards:
        c = "H2" if h.cls == "H2" else "H3"
        for s in h.subtypes:
            out.add((c, M_ALIAS.get(s, s)))
        if h.cls == "H3-fallback":
            out.add(("H3", "M-fallback"))
        if getattr(h, "fb", False):          # v1.6.1 XF1: a gate closing over a fallback leaf
            out.add((c, "M-fallback"))
    return [list(p) for p in sorted(out)]


def _run(rule, index, ids, nonpin, rel, composite):
    an = Analyzer(ids, index, nonpinning=nonpin, instance_relabelled=rel, fixes=CHECKER_FIXES, composite=composite)
    return an, an.analyze_rule(rule)


def _closed_world(an):
    """C2 premise (closed world of recording rules): the rule expands a recording rule or reads an unresolved one."""
    last = getattr(an, "last", None)
    if not last:
        return False
    conv = last[2]
    if getattr(conv, "expansions", None):
        return True
    return any(x.kind == "rec" for x in walk(last[0]))


def assurance(rule, index, row, ids, nonpin, rel, comp, an):
    """v1.6.1 F2 (checker/v161/PREREG_V161.md section 2): "warn" (L3), "unknown" (unsupported), "conditional" (not L3,
    but the verdict needs an unverifiable premise: `target-key` = L3 under the hidden-target-key stress configuration;
    `closed-world` = recording rules expanded or unresolved), else "safe-under-declared-schema". The verdict is never
    "validated": the declared schema is not validated against the rule's deployment."""
    out = {"assurance": None, "conditions": [], "stress_level": None, "stress_warn_pairs": []}
    lv = row.get("level")
    if lv == "L3":
        out["assurance"] = "warn"
        return out
    if lv == "unsupported":
        out["assurance"] = "unknown"
        return out
    s_ids, s_np, s_rel, s_comp = stress_config(ids, nonpin, rel, comp)
    an_s, row_s = _run(rule, index, s_ids, s_np, s_rel, s_comp)
    out["stress_level"] = row_s["level"]
    if row_s["level"] == "L3":
        out["conditions"].append("target-key")
        out["stress_warn_pairs"] = warn_pairs(an_s, row_s)
    if _closed_world(an):
        out["conditions"].append("closed-world")
    out["assurance"] = "conditional" if out["conditions"] else "safe-under-declared-schema"
    return out


def classify_rule(rule, rec_index=None, identity=None, contract=None, with_assurance=True):
    """Classify a corpus-format rule dict (`expr`, optional `labels`, `rule_id`, `alert_name`, source fields).

    `identity` (explicit configuration) wins; otherwise `contract` ("exp", "def", "exp-nspod", "exp-v16"; default
    config.DEFAULT_CONTRACT = "exp") selects the identity contract (contract.py). v1.6.1: `assurance`,
    `conditions`, `stress_level`, `stress_warn_pairs` (F2) unless `with_assurance=False`; `ownership` for the
    contract (iii) variants (F1)."""
    src = {f: rule.get(f) for f in SOURCE_FIELDS}
    index = recording_index(rec_index, src)
    own = None
    if identity is not None:
        ids, nonpin, rel = identity_config(identity)
        comp = _composite(identity)
        an, row = _run(rule, index, ids, nonpin, rel, comp)
        used, fams = "custom", None
    else:
        used = contract or DEFAULT_CONTRACT
        if used not in CONTRACTS:
            raise ValueError(f"unknown identity contract {used!r} (one of {', '.join(CONTRACTS)})")
        d = def_config()
        an, row = _run(rule, index, d["identity"], d["nonpinning"], d["instance_relabelled"], None)
        fams = None
        if used != "def":
            # contract (iii): the families and job values of the rule's selectors (recording rules expanded by the
            # "def" pass); v1.6.1 F1 unless the legacy "exp-v16" inference is asked for
            sels = selectors(an)
            own = ownership(sels) if sels is not None else None
            d, fams = exp_config(sels, nspod=(used == "exp-nspod"), legacy=(used == "exp-v16"))
            an, row = _run(rule, index, d["identity"], d["nonpinning"], d["instance_relabelled"],
                           d["composite"] or None)
        ids, nonpin, rel, comp = d["identity"], d["nonpinning"], d["instance_relabelled"], d["composite"]
    m = manifestation(row.get("l3_subtype"), row.get("classes"))
    row["manifestation"] = m
    row["manifestations"] = m.split("+") if m else []
    row["warn_pairs"] = warn_pairs(an, row)
    row["identity_contract"] = used
    row["identity_config"] = {"identity": list(ids), "nonpinning": list(nonpin), "instance_relabelled": bool(rel),
                              "composite": {k: list(v) for k, v in (comp or {}).items()}}
    if fams is not None:
        row["contract_families"] = fams
    if own is not None:
        row["ownership"] = own
    if with_assurance:
        row.update(assurance(rule, index, row, ids, nonpin, rel, comp, an))
    from . import __version__
    row["checker_version"] = __version__
    return row


def classify(expr, rec_index=None, identity=None, *, labels=None, source_key=None, source_repo=None,
             file_path=None, rule_id=None, alert_name=None, contract=None, with_assurance=True):
    """Classify one alerting-rule expression. See ../API.md for the arguments and the result keys."""
    rule = {"expr": expr, "labels": labels or {}, "rule_id": rule_id, "alert_name": alert_name,
            "source_key": source_key, "source_repo": source_repo, "file_path": file_path}
    return classify_rule(rule, rec_index, identity, contract, with_assurance)
