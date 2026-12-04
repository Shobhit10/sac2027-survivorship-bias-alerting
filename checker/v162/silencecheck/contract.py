"""Identity contracts (which labels identify and pin a scrape target, C1a/C1b). v1.6.1: ownership from actual job
values (review R1 N2; checker/v161/PREREG_V161.md section 2).

- "exp" (the shipped default): the per-rule contract (iii) of checker/applicability/APPLICABILITY.md, PREREG 2.1,
  with the v1.6.1 ownership rule F1. The family table is `contracts_exp.json` (byte-identical to
  checker/applicability/contracts.json, SHA-256 114bf5c8...dad1). The first family whose regex fully matches the
  selector's metric name wins; I = {instance, job} U intersection(present_f); P = {instance} U intersection(pins_f);
  N = I - P. **F1:** `instance` pins alone (R = false) iff (1) the rule reads at least one selector and has no
  unresolved recording rule, (2) every selector has a `job` equality matcher with a non-empty value and all these
  values are identical, (3) no selector is in family `scraper`. Otherwise `instance` pins only with `job` (the
  composite target key). Selectors are the scraped leaf selectors after recording-rule expansion (from a first
  analysis under "def"); matchers on recorded-series references and static recording-rule labels are not used. The
  families' `single_job` flags are not used: a metric-name family never certifies that one job owns an endpoint.
- "exp-v16": the v1.6 inference (R = false iff every selector is in a single-job family or has *a* `job` equality
  matcher and is not in family `scraper`). LEGACY, for comparison only: unsound for endpoints shared by several jobs
  (review R1 N2: `(x{job="a"} > 1) and on(instance) (y{job="b"} > 0)`).
- "def": the v1.0-v1.5 default (12 identity labels, `container`/`endpoint` non-pinning, `instance` pins alone).
- "exp-nspod": "exp" plus `pod` as an identity label that pins only together with `namespace` (a composite key) for
  rules whose selectors are all kube-state-metrics or cAdvisor series. NOT validated; a sensitivity option only.

`stress_config` (F2) gives the hidden-target-key configuration used for the assurance field of api.classify*.
"""
from __future__ import annotations

import json
import os
import re

from .config import DEFAULT_IDENTITY_LABELS, DEFAULT_INSTANCE_RELABELLED, DEFAULT_NONPINNING_LABELS, HIDDEN_KEY_LABEL
from .tree import walk

CONTRACTS = ("exp", "def", "exp-nspod", "exp-v16")
_FAMILIES = None
NSPOD_FAMILIES = frozenset({"kube-state-metrics", "cadvisor"})


def families():
    global _FAMILIES
    if _FAMILIES is None:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "contracts_exp.json"),
                  encoding="utf-8") as fh:
            fam = json.load(fh)["families"]
        _FAMILIES = [(f["id"], re.compile(f["regex"]), frozenset(f["present"]), frozenset(f["pins"]),
                      bool(f["single_job"])) for f in fam]
    return _FAMILIES


def family_of(name):
    return next(f for f in families() if f[1].fullmatch(name or ""))


def def_config():
    return {"identity": tuple(DEFAULT_IDENTITY_LABELS), "nonpinning": tuple(DEFAULT_NONPINNING_LABELS),
            "instance_relabelled": DEFAULT_INSTANCE_RELABELLED, "composite": {}}


def selectors(an):
    """Scraped leaf selectors after recording-rule expansion, from the analyzer's last tree (read-only); None if no
    tree. Each: name, `job` (the value of a non-empty `job` equality matcher, else None), `job_eq` (v1.6 flag: some
    `job` equality matcher), `unresolved_rec`."""
    if getattr(an, "last", None) is None:
        return None
    root = an.last[0]
    sels = []
    for x in walk(root):
        if x.kind == "sel":
            eq = [v for (lab, op, v) in x.matchers if lab == "job" and op == "Equal"]
            job = eq[0] if (len(set(eq)) == 1 and eq[0] != "") else None
            sels.append({"name": x.name or "", "job": job, "job_eq": bool(eq)})
        elif x.kind == "rec" and not x.defs:
            sels.append({"name": x.sel.name or "", "job": None, "job_eq": False, "unresolved_rec": True})
    return sels


def ownership(sels):
    """F1: is one job established as the owner of every series the rule reads? {established, job, reason}."""
    if not sels:
        return {"established": False, "job": None, "reason": "no-selector"}
    if any(s.get("unresolved_rec") for s in sels):
        return {"established": False, "job": None, "reason": "unresolved-recording-rule"}
    if any(family_of(s["name"])[0] == "scraper" for s in sels):
        return {"established": False, "job": None, "reason": "scraper-family"}
    vals = [s.get("job") for s in sels]
    if any(v is None for v in vals):
        return {"established": False, "job": None, "reason": "selector-without-job-value"}
    if len(set(vals)) > 1:
        return {"established": False, "job": None, "reason": "different-job-values"}
    return {"established": True, "job": vals[0], "reason": "one-job-value"}


def _legacy_rel(sels):
    rel = False
    for s in sels:
        fid, _rx, _pr, _pn, single = family_of(s["name"])
        if not (single or (s["job_eq"] and fid != "scraper")):
            rel = True
    return rel


def exp_config(sels, nspod=False, legacy=False):
    """Per-rule contract (iii) from the selectors' families; (config, family ids). `legacy`: the v1.6 R rule."""
    if sels is None:          # parse failure: the most conservative contract (unsupported anyway)
        return {"identity": ("instance", "job"), "nonpinning": ("job",), "instance_relabelled": True,
                "composite": {}}, ["(parse failure)"]
    own = ownership(sels)
    sels = sels or [{"name": "", "job": None, "job_eq": False}]
    present, pins, used = None, None, []
    for s in sels:
        fid, _rx, pr, pn, _single = family_of(s["name"])
        used.append(fid)
        present = pr if present is None else present & pr
        pins = pn if pins is None else pins & pn
    rel = _legacy_rel(sels) if legacy else not own["established"]
    present = present or frozenset()
    pins = pins or frozenset()
    ident = frozenset({"instance", "job"}) | present
    pin = frozenset({"instance"}) | pins
    composite = {}
    if nspod and used and set(used) <= NSPOD_FAMILIES:
        ident = ident | {"pod"}
        composite = {"pod": ("namespace",)}
    cfg = {"identity": tuple(sorted(ident)), "nonpinning": tuple(sorted(ident - pin - set(composite))),
           "instance_relabelled": rel, "composite": composite}
    return cfg, sorted(set(used))


def stress_config(ids, nonpin, rel, composite):
    """F2: the hidden-target-key configuration S_H. A reserved label H (present on every series, named by no rule)
    joins the identity set, and every declared pinning label pins only together with its declared co-labels and H.
    (ids, nonpin, rel, composite) -> (ids', nonpin', rel', composite')."""
    h = HIDDEN_KEY_LABEL
    ids = tuple(ids)
    comp = {k: frozenset(v) for k, v in (composite or {}).items() if k in ids}
    if rel and "instance" in ids:
        comp["instance"] = comp.get("instance", frozenset()) | {"job"}
    for lab in ids:
        if lab not in nonpin or lab in comp:
            comp[lab] = comp.get(lab, frozenset()) | {h}
    return (tuple(sorted(set(ids) | {h})), tuple(sorted(set(nonpin) | {h})), False,
            {k: tuple(sorted(v)) for k, v in sorted(comp.items())})
