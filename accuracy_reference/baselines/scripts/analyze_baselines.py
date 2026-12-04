"""Offline linter-baseline analysis for Paper S (BASELINE_LINTERS.md).

    python scripts\\analyze_baselines.py

Reuses the finished tool runs in raw/ (nothing is re-run here except the PromQL feature extractor):
  raw/corpus/union_rules.jsonl            8,311 union rules with checker v1.5 labels (scripts/build_corpus.py)
  raw/rulefiles/<c>/<rule_id>.yml         one rule file per union rule (recording deps + the alert)
  raw/pint/{default,strict,fragile_nofor,online_empty}.json   pint 0.89.2 runs
  raw/promtool/check_rules.jsonl          promtool 3.15.0 check rules --lint=all --lint-fatal
  raw/promruval/all_offline.json          promruval 3.13.0 validate (all offline validators)
  corpus/<c>/rules.jsonl                  every alerting rule of each source file (companion search)
  checker/results/v14f/<c>_checker.jsonl  checker v1.5 per-rule results (direction_path, for examples;
                                          v14f->v1.5 changed no classification)
  checker/results/v14f/<c>_witness.jsonl  promtool witnesses

Writes raw/naive/{exprs,features}.jsonl (Go extractor scripts/promql_features, Prometheus v3.15.0 parser),
raw/analysis/per_rule.jsonl (all per-rule verdicts), raw/analysis/results.json and raw/analysis/TABLES.md.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
import random
import re
import subprocess
from pathlib import Path

import yaml

LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
ROOT = BASE.parent
RAW = BASE / "raw"
OUT = RAW / "analysis"
NAIVE = RAW / "naive"
CORPORA = ("pilot", "pilot_mixins", "github")
FEATURES_EXE = HERE / "promql_features" / "promqlfeatures.exe"

ID_LABELS = ("instance", "pod", "node")


def read_jsonl(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (100 * max(0.0, c - h), 100 * min(1.0, c + h))


# ----------------------------------------------------------------------------------------------- inputs

def load_union():
    rows = read_jsonl(RAW / "corpus" / "union_rules.jsonl")
    for r in rows:
        r["is_L3"] = r["level"] == "L3"
        man = r.get("manifestation") or ""
        r["M_persist"] = "M-persist" in man
        r["M_vanish"] = "M-vanish" in man
        r["M_fallback"] = "M-fallback" in man
        cls = set(r.get("classes") or [])
        r["H2"] = "H2" in cls
        r["H3"] = "H3" in cls
        r["supported"] = r["level"] != "unsupported"
    return rows


_TEXTS = None


def texts():
    global _TEXTS
    if _TEXTS is None:
        import sys
        sys.path.insert(0, str(HERE))
        from rulefile_texts import regenerate
        _TEXTS = regenerate()
    return _TEXTS


def rulefile_rules(r):
    doc = yaml.load(texts()[r["rulefile"]], Loader=LOADER)
    return doc["groups"][0]["rules"]


def alert_line(rulefile):
    for i, line in enumerate(texts()[rulefile].splitlines(), 1):
        if re.match(r"^\s*-\s+alert:", line):
            return i
    raise ValueError(rulefile)


def build_features(union):
    """Extract PromQL features for every union alert expr, its recording deps, and every corpus alert."""
    NAIVE.mkdir(parents=True, exist_ok=True)
    items = []
    for r in union:
        for i, g in enumerate(rulefile_rules(r)):
            if "record" in g:
                items.append({"key": f"u|{r['rule_id']}|rec|{i}", "expr": g["expr"]})
            else:
                items.append({"key": f"u|{r['rule_id']}|alert", "expr": g["expr"]})
    for c in CORPORA:
        for s in read_jsonl(ROOT / "corpus" / c / "rules.jsonl"):
            items.append({"key": f"src|{c}|{s['rule_id']}", "expr": s["expr"]})
    text = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items)
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    exprs, feats, stamp = NAIVE / "exprs.jsonl", NAIVE / "features.jsonl", NAIVE / "exprs.sha256"
    if not (feats.exists() and stamp.exists() and stamp.read_text().strip() == sha):
        exprs.write_text(text, encoding="utf-8", newline="\n")
        subprocess.run([str(FEATURES_EXE), "-in", str(exprs), "-out", str(feats)], check=True)
        stamp.write_text(sha + "\n")
    return {f["key"]: f for f in read_jsonl(feats)}


# ----------------------------------------------------------------------------------------------- tool flags

FRAGILE_PARTIAL = "This alerting rule performs arithmetic operation on results of two aggregations"


def pint_check_name(p, run):
    rep = p["reporter"]
    if rep == "promql/fragile":
        branch = "partial-data" if p.get("details", "").startswith(FRAGILE_PARTIAL) else "sampling"
        return f"promql/fragile [{branch}]" + (" (for removed)" if run == "fragile_nofor" else "")
    if run == "strict" and rep == "promql/aggregate":
        return "promql/aggregate [keep instance] (strict policy)"
    if run == "strict" and rep == "rule/for":
        return "rule/for [keep_firing_for >= 10m] (strict policy)"
    return rep


def load_pint(union):
    by_path = {}
    for r in union:
        by_path[r["rulefile"].split("/", 1)[1]] = r
    aline = {r["rule_id"]: alert_line(r["rulefile"]) for r in union}
    flags = collections.defaultdict(lambda: collections.defaultdict(set))  # rule_id -> check -> {"alert","dep"}
    runs = {}
    for run in ("default", "strict", "fragile_nofor", "online_empty"):
        probs = json.load(open(RAW / "pint" / f"{run}.json", encoding="utf-8"))
        runs[run] = len(probs)
        for p in probs:
            rel = p["path"].replace("\\", "/").split("/", 2)[2]  # raw/rulefiles[_nofor]/<c>/<id>.yml
            r = by_path[rel]
            if run == "strict" and p["reporter"] not in ("promql/aggregate", "rule/for"):
                continue  # strict = default + 2 policies; the default checks are counted from the default run
            name = pint_check_name(p, run)
            where = "alert" if max(p.get("lines") or [0]) >= aline[r["rule_id"]] else "dep"
            if p["reporter"] == "group/interval":
                where = "alert"  # the alert's own group
            flags[r["rule_id"]][name].add(where)
    return flags, runs


def promruval_check_name(e):
    return e.split(":", 1)[0].strip()


def load_promruval(union):
    by_path = {r["rulefile"].split("/", 1)[1]: r for r in union}
    d = json.load(open(RAW / "promruval" / "all_offline.json", encoding="utf-8"))
    flags = collections.defaultdict(lambda: collections.defaultdict(set))
    file_errors = {}
    for f in d["files_reports"]:
        rel = f["file_name"].replace("\\", "/").split("/", 2)[2]
        r = by_path[rel]
        if f["errors"]:
            file_errors[r["rule_id"]] = f["errors"]
        for g in f.get("group_reports") or []:
            for e in g.get("errors") or []:
                flags[r["rule_id"]][promruval_check_name(e)].add("alert")
            for rr in g.get("rule_reports") or []:
                for e in rr.get("errors") or []:
                    if "failed to parse expression" in e and not e.startswith("expressionIsValidPromQL"):
                        name = "(parse failure)"
                    else:
                        name = promruval_check_name(e)
                    flags[r["rule_id"]][name].add("alert" if rr["rule_type"] == "Alert" else "dep")
    meta = {k: d[k] for k in ("files_count", "groups_count", "rules_count", "errors_count")}
    meta["files_with_load_errors"] = len(file_errors)
    return flags, meta, file_errors


def load_promtool():
    res = {x["rule_id"]: x for x in read_jsonl(RAW / "promtool" / "check_rules.jsonl")}
    cls = {}
    for rid, x in res.items():
        if x["exit"] == 0:
            cls[rid] = None
            continue
        msg = (x["stderr"] + "\n" + x["stdout"])
        if "could not parse expression" in msg or "parse error" in msg:
            cls[rid] = "invalid: PromQL parse error"
        elif "annotation" in msg or ("label" in msg and "template" in msg):
            cls[rid] = "invalid: label/annotation template"
        elif "duration" in msg:
            cls[rid] = "invalid: duration"
        else:
            cls[rid] = "invalid: other"
    return res, cls


# ----------------------------------------------------------------------------------------------- check catalogue

# (tool, check, loss_related, kind, prevents_FR_text)
CATALOGUE = [
    ("pint 0.89.2", "promql/fragile [partial-data]", True, "offline, default",
     "No. Targets restart-time partial data (sum/sum from different jobs) with `for` as the fix; skipped whenever `for > 0`; adding `for` does not hold a firing alert."),
    ("pint 0.89.2", "promql/fragile [partial-data] (for removed)", True, "offline, structural upper bound",
     "No. Same detector with `for` stripped: its structural reach, not a resolution guard."),
    ("pint 0.89.2", "alerts/absent", True, "online, empty local Prometheus",
     "No. Flags absent()-based alerts with too-short `for` (restart false positives); it inspects absence alerts, not L3 rules."),
    ("pint 0.89.2", "promql/rate", True, "online, empty local Prometheus",
     "No. Range < 2 scrape intervals (gap sensitivity of a single series); a longer range only lengthens the drain."),
    ("pint 0.89.2", "group/interval", True, "offline, default",
     "No. Group interval > 5 min staleness gaps; its fix (`keep_firing_for` >= interval) only delays."),
    ("pint 0.89.2", "promql/aggregate [keep instance] (strict policy)", True, "offline, configured policy",
     "No. Keeping `instance` turns pooled (hidden) loss into per-instance series loss (visible, L2); the instance alert still resolves when its series goes."),
    ("pint 0.89.2", "rule/for [keep_firing_for >= 10m] (strict policy)", True, "offline, configured policy",
     "No. Blanket policy (fires on 99.96% of rules); `keep_firing_for` delays the false resolution by a fixed time (RQ1, replay §4)."),
    ("promruval 3.13.0", "expressionDoesNotUseRangeShorterThan", True, "offline (limit 1m)",
     "No. Same gap-sensitivity idea as pint promql/rate."),
    ("promruval 3.13.0", "expressionDoesNotUseIrate", True, "offline",
     "No. irate uses only the last two samples (gap-sensitive); unrelated to pooled loss."),
    ("promtool 3.15.0", "lint=all (duplicate-rules)", False, "offline",
     "n/a. The only lint is duplicate rules; no missing-data check exists."),
    ("Grafana 13.2.3 (documented)", "NoData (query returns no series)", True, "documented semantics, per rule",
     "Only for M-vanish when the whole result empties (single-series output), and only with NoData=Alerting or Keep Last State; never for M-persist/M-fallback (RQ1 live)."),
    ("Grafana 13.2.3 (documented)", "MissingSeries (some series vanish)", True, "documented semantics",
     "No. The instance goes Normal (MissingSeries) and is resolved after 2 evaluations by default."),
    ("Grafana 13.2.3 (documented)", "Error (query failure)", True, "documented semantics",
     "No. Fires on query errors/timeouts only; the L3 query succeeds."),
]


# ----------------------------------------------------------------------------------------------- stats

def kappa(a, b):
    n = len(a)
    tp = sum(1 for x, y in zip(a, b) if x and y)
    tn = sum(1 for x, y in zip(a, b) if not x and not y)
    fp = sum(1 for x, y in zip(a, b) if x and not y)
    fn = sum(1 for x, y in zip(a, b) if not x and y)
    po = (tp + tn) / n
    pa = ((tp + fp) / n) * ((tp + fn) / n) + ((fn + tn) / n) * ((fp + tn) / n)
    k = (po - pa) / (1 - pa) if pa != 1 else float("nan")
    return {"n": n, "both": tp, "neither": tn, "naive_only": fp, "checker_only": fn, "po": po, "kappa": k,
            "precision": tp / (tp + fp) if tp + fp else float("nan"),
            "recall": tp / (tp + fn) if tp + fn else float("nan"),
            "f1": 2 * tp / (2 * tp + fp + fn) if tp else 0.0}


def kappa_ci(a, b, reps=2000, seed=20261013):
    rng = random.Random(seed)
    cells = [2 * bool(x) + bool(y) for x, y in zip(a, b)]  # 3 both, 2 a-only, 1 b-only, 0 neither
    n = len(cells)
    ks = []
    for _ in range(reps):
        c = collections.Counter(rng.choices(cells, k=n))
        tp, fp, fn, tn = c[3], c[2], c[1], c[0]
        po = (tp + tn) / n
        pa = ((tp + fp) / n) * ((tp + fn) / n) + ((fn + tn) / n) * ((fp + tn) / n)
        ks.append((po - pa) / (1 - pa))
    ks.sort()
    return (ks[int(0.025 * reps)], ks[int(0.975 * reps) - 1])


# ----------------------------------------------------------------------------------------------- companions

def matcher_set(s):
    return {tuple(m) for m in s["matchers"]}


def job_values(sels):
    vals = []
    for s in sels:
        for n, t, v in s["matchers"]:
            if n == "job" and t in ("=", "=~"):
                vals.append((t, v))
    return vals


def job_covered(up_sels, rule_jobs):
    """Does an `up` companion cover the rule's job(s)? A companion without a job matcher covers every job."""
    for s in up_sels:
        cj = [(t, v) for n, t, v in s["matchers"] if n == "job"]
        if not cj:
            return True
        if not rule_jobs:
            continue
        for ct, cv in cj:
            for rt, rv in rule_jobs:
                if cv == rv:
                    return True
                if ct == "=~" and rt == "=":
                    try:
                        if re.fullmatch(cv, rv):
                            return True
                    except re.error:
                        pass
                if ct == "=" and rt == "=~":
                    try:
                        if re.fullmatch(rv, cv):
                            return True
                    except re.error:
                        pass
    return False


UP_NAME = re.compile(r"(?i)(target|instance|exporter|scrape|job|service|host|node|endpoint)s?[_ -]?(is[_ -]?)?down")


def is_up_companion(f, alert_name):
    up_sels = [s for s in f["selectors"] if s["name"] == "up"]
    if not up_sels:
        return None
    cmp_ok = any((c["op"] == "==" and c["value"] == 0) or (c["op"] == "<" and c["value"] == 1)
                 or (c["op"] == "<=" and c["value"] == 0) or (c["op"] == "!=" and c["value"] == 1)
                 for c in f["scalar_cmps"])
    absent_up = any(a["name"] == "up" for a in f["absent_args"])
    if cmp_ok or absent_up or UP_NAME.search(alert_name or ""):
        return up_sels
    return None


def companions(union, feats):
    src = {}
    for c in CORPORA:
        for s in read_jsonl(ROOT / "corpus" / c / "rules.jsonl"):
            s["_c"] = c
            s["_repo"] = s.get("source_repo") or s.get("repo")
            src[(c, s["rule_id"])] = s
    by_file = collections.defaultdict(list)
    by_repo = collections.defaultdict(list)
    for (c, rid), s in src.items():
        by_file[(c, s["_repo"], s["file_path"])].append(s)
        by_repo[(c, s["_repo"])].append(s)
    out = {}
    for r in union:
        s = src[(r["corpus"], r["rule_id"])]
        sels = [x for f in [feats[f"u|{r['rule_id']}|alert"]] + [feats[k] for k in r["_rec_keys"]]
                for x in f["selectors"] if x["name"]]
        names = {x["name"] for x in sels}
        rjobs = job_values(sels)
        same_file = [o for o in by_file[(r["corpus"], s["_repo"], s["file_path"])] if o["rule_id"] != r["rule_id"]]
        same_group = [o for o in same_file if o.get("group_name") == s.get("group_name")
                      and o.get("group_index") == s.get("group_index")]
        same_repo = [o for o in by_repo[(r["corpus"], s["_repo"])] if o["rule_id"] != r["rule_id"]]

        def absent_hits(cands, strict):
            hits = []
            for o in cands:
                fo = feats[f"src|{o['_c']}|{o['rule_id']}"]
                for a in fo["absent_args"]:
                    if a["name"] not in names:
                        continue
                    if not strict or any(a["name"] == x["name"] and matcher_set(a) <= matcher_set(x) for x in sels):
                        hits.append(o["alert_name"])
                        break
            return hits

        def up_hits(cands, need_job):
            hits = []
            for o in cands:
                fo = feats[f"src|{o['_c']}|{o['rule_id']}"]
                ups = is_up_companion(fo, o["alert_name"])
                if ups is None:
                    continue
                if not need_job or job_covered(ups, rjobs):
                    hits.append(o["alert_name"])
            return hits

        own_f = feats[f"u|{r['rule_id']}|alert"]
        out[r["rule_id"]] = {
            "absent_group": absent_hits(same_group, False),
            "absent_file": absent_hits(same_file, False),
            "absent_file_strict": absent_hits(same_file, True),
            "absent_in_rule": bool(own_f["absent_args"]),
            "up_group_job": up_hits(same_group, True),
            "up_file_job": up_hits(same_file, True),
            "up_repo_job": up_hits(same_repo, True),
            "up_repo_any": up_hits(same_repo, False),
            "kff": r.get("keep_firing_for"),
            "rule_jobs": rjobs,
            "n_same_file": len(same_file), "n_same_repo": len(same_repo),
        }
    return out


# ----------------------------------------------------------------------------------------------- main

COLS = [("L3", "is_L3"), ("M-persist", "M_persist"), ("M-vanish", "M_vanish"), ("M-fallback", "M_fallback"),
        ("H2", "H2"), ("H3", "H3")]


def pct(k, n):
    return f"{100 * k / n:.1f}%" if n else "–"


def row_cells(union, pred):
    L3 = [r for r in union if r["is_L3"]]
    cells = []
    for _, key in COLS:
        sub = [r for r in L3 if r[key]]
        k = sum(1 for r in sub if pred(r))
        cells.append(f"{k} ({pct(k, len(sub))})")
    non = [r for r in union if not r["is_L3"]]
    nons = [r for r in non if r["supported"]]
    kn = sum(1 for r in non if pred(r))
    kns = sum(1 for r in nons if pred(r))
    cells.append(f"{kn} ({pct(kn, len(non))})")
    cells.append(f"{kns} ({pct(kns, len(nons))})")
    return cells


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    union = load_union()
    feats = build_features(union)
    for r in union:
        r["_rec_keys"] = sorted(k for k in (f"u|{r['rule_id']}|rec|{i}" for i in range(r["n_recording_deps"] + 1))
                                if k in feats)
    chk = {}
    for c in CORPORA:
        for x in read_jsonl(ROOT / "checker" / "results" / "v14f" / f"{c}_checker.jsonl"):
            chk[(c, x["rule_id"])] = x
    wit = {}
    for c in CORPORA:
        for x in read_jsonl(ROOT / "checker" / "results" / "v14f" / f"{c}_witness.jsonl"):
            wit[(c, x["rule_id"])] = x

    pint_flags, pint_runs = load_pint(union)
    pr_flags, pr_meta, pr_file_errors = load_promruval(union)
    pt_res, pt_cls = load_promtool()

    # ---------------- per-rule verdicts
    for r in union:
        rid = r["rule_id"]
        fa = feats[f"u|{rid}|alert"]
        fr = [feats[k] for k in r["_rec_keys"]]
        r["parse_ok"] = fa["ok"]
        r["naive"] = fa["naive_id"] or any(f["naive_id"] for f in fr)
        r["naive_alert_only"] = fa["naive_id"]
        r["naive_instance"] = fa["naive_instance"] or any(f["naive_instance"] for f in fr)
        r["single_output"] = fa["ok"] and fa["single_output"]
        r["pint"] = {k: sorted(v) for k, v in pint_flags.get(rid, {}).items()}
        r["promruval"] = {k: sorted(v) for k, v in pr_flags.get(rid, {}).items()}
        r["promruval_load_error"] = rid in pr_file_errors
        r["promtool"] = pt_cls[rid]
        r["grafana_nodata"] = bool(r["is_L3"] and r["M_vanish"] and r["single_output"])
        r["grafana_nodata_any"] = bool(r["single_output"])  # would enter NoData if the whole output empties

    loss_pint = [c for t, c, lr, *_ in CATALOGUE if t.startswith("pint") and lr]
    loss_pr = [c for t, c, lr, *_ in CATALOGUE if t.startswith("promruval") and lr]
    blanket = "rule/for [keep_firing_for >= 10m] (strict policy)"

    def has(r, tool, check):
        return check in r[tool]

    for r in union:
        r["pint_loss_any"] = any(has(r, "pint", c) for c in loss_pint)
        r["pint_loss_any_nonblanket"] = any(has(r, "pint", c) for c in loss_pint if c != blanket)
        r["pint_default_loss_any"] = any(has(r, "pint", c) for c in
                                         ("promql/fragile [partial-data]", "group/interval"))
        r["promruval_loss_any"] = any(has(r, "promruval", c) for c in loss_pr)
        r["any_tool_loss"] = (r["pint_loss_any_nonblanket"] or r["promruval_loss_any"] or r["grafana_nodata"])
        r["oob_loss_any"] = (any(has(r, "pint", c) for c in ("promql/fragile [partial-data]", "group/interval",
                                                             "alerts/absent", "promql/rate"))
                             or r["promruval_loss_any"])
        r["any_tool_any"] = bool(r["pint"]) or bool(r["promruval"]) or r["promtool"] is not None

    # ---------------- tables
    L3 = [r for r in union if r["is_L3"]]
    nonL3 = [r for r in union if not r["is_L3"]]
    hdr = "| Tool / check | " + " | ".join(f"{n} (n={sum(1 for r in L3 if r[k])})" for n, k in COLS) + \
          f" | non-L3 noise (n={len(nonL3)}) | non-L3 supported (n={sum(1 for r in nonL3 if r['supported'])}) |"
    sep = "|" + "---|" * (len(COLS) + 3)
    md = []
    md.append("## Table A: loss-related checks, % of L3 rules flagged (rule's file = alert + its recording deps)\n")
    md.append(hdr)
    md.append(sep)
    tool_rows = []
    for tool, check, lr, kind, prev in CATALOGUE:
        if not lr:
            continue
        if tool.startswith("pint"):
            pred = (lambda c: lambda r: c in r["pint"])(check)
        elif tool.startswith("promruval"):
            pred = (lambda c: lambda r: c in r["promruval"])(check)
        elif check.startswith("NoData"):
            pred = lambda r: r["grafana_nodata"]
        else:
            pred = lambda r: False
        cells = row_cells(union, pred)
        md.append(f"| {tool}: `{check}` | " + " | ".join(cells) + " |")
        tool_rows.append({"tool": tool, "check": check, "kind": kind, "prevents": prev,
                          "L3_flagged": sum(1 for r in L3 if pred(r)),
                          "nonL3_flagged": sum(1 for r in nonL3 if pred(r))})
    md.append("| **pint, any loss-related check** | " + " | ".join(row_cells(union, lambda r: r["pint_loss_any"])) + " |")
    md.append("| **pint, any loss-related check except the blanket keep_firing_for policy** | " +
              " | ".join(row_cells(union, lambda r: r["pint_loss_any_nonblanket"])) + " |")
    md.append("| **pint default config (no policy), any loss-related** | " +
              " | ".join(row_cells(union, lambda r: r["pint_default_loss_any"])) + " |")
    md.append("| **promruval, any loss-adjacent validator** | " +
              " | ".join(row_cells(union, lambda r: r["promruval_loss_any"])) + " |")
    md.append("| **Out of the box: pint default + config-only online, promruval range/irate (no policy, `for` kept)** | " +
              " | ".join(row_cells(union, lambda r: r["oob_loss_any"])) + " |")
    md.append("| **promtool, any loss-related lint** | " + " | ".join(row_cells(union, lambda r: False)) + " |")
    md.append("| **Grafana NoData-protectable (M-vanish & single-series output)** | " +
              " | ".join(row_cells(union, lambda r: r["grafana_nodata"])) + " |")
    md.append("| **Any tool, any loss-related check (excl. blanket policy)** | " +
              " | ".join(row_cells(union, lambda r: r["any_tool_loss"])) + " |")
    md.append("")

    # all checks that fired (noise context)
    md.append("## Table B: every check that fired at least once (loss-related or not)\n")
    md.append(hdr)
    md.append(sep)
    allchecks = collections.Counter()
    for r in union:
        for c in r["pint"]:
            allchecks[("pint", c)] += 1
        for c in r["promruval"]:
            allchecks[("promruval", c)] += 1
        if r["promtool"]:
            allchecks[("promtool", r["promtool"])] += 1
    for (tool, c), _ in sorted(allchecks.items(), key=lambda x: (x[0][0], -x[1])):
        key = tool if tool != "promtool" else None
        if key:
            pred = (lambda t, cc: lambda r: cc in r[t])(key, c)
        else:
            pred = (lambda cc: lambda r: r["promtool"] == cc)(c)
        md.append(f"| {tool}: `{c}` | " + " | ".join(row_cells(union, pred)) + " |")
    md.append("| **promruval: file not loadable (templated duration)** | " +
              " | ".join(row_cells(union, lambda r: r["promruval_load_error"])) + " |")
    md.append("| **any tool, any problem at all** | " + " | ".join(row_cells(union, lambda r: r["any_tool_any"])) + " |")
    md.append("")

    # ---------------- naive detector
    def agree(pop, field="naive"):
        a = [r[field] for r in pop]
        b = [r["is_L3"] for r in pop]
        k = kappa(a, b)
        k["kappa_ci95"] = kappa_ci(a, b)
        return k

    sup = [r for r in union if r["supported"]]
    naive_res = {
        "supported_closure": agree(sup),
        "all_closure": agree(union),
        "supported_alert_only": agree(sup, "naive_alert_only"),
        "supported_instance_only": agree(sup, "naive_instance"),
        "parse_fail_alert": sum(1 for r in union if not r["parse_ok"]),
        "parse_fail_alert_supported": sum(1 for r in sup if not r["parse_ok"]),
    }
    md.append("## Table C: NAIVE detector vs checker v1.5 (reference = checker L3)\n")
    md.append("| population | variant | n | both | naive only | checker only | neither | agreement | κ (95% bootstrap CI) | precision | recall | F1 |")
    md.append("|---|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|")
    for name, pop, var in (("supported (non-unsupported)", "supported_closure", "instance/pod/node, alert + deps"),
                           ("all 8,311 (unsupported = not L3)", "all_closure", "instance/pod/node, alert + deps"),
                           ("supported", "supported_alert_only", "instance/pod/node, alert expr only"),
                           ("supported", "supported_instance_only", "instance only, alert + deps")):
        k = naive_res[pop]
        md.append(f"| {name} | {var} | {k['n']} | {k['both']} | {k['naive_only']} | {k['checker_only']} | "
                  f"{k['neither']} | {100 * k['po']:.1f}% | {k['kappa']:.3f} ({k['kappa_ci95'][0]:.3f}–"
                  f"{k['kappa_ci95'][1]:.3f}) | {100 * k['precision']:.1f}% | {100 * k['recall']:.1f}% | "
                  f"{k['f1']:.3f} |")
    md.append("")
    # disagreement breakdowns
    fp = [r for r in sup if r["naive"] and not r["is_L3"]]
    fn = [r for r in sup if not r["naive"] and r["is_L3"]]
    naive_res["naive_only_by_level"] = collections.Counter(r["level"] for r in fp)
    naive_res["checker_only_by_class"] = collections.Counter("+".join(r["classes"]) for r in fn)
    naive_res["checker_only_by_manifestation"] = collections.Counter(r["manifestation"] for r in fn)

    def reason_fn(r):
        fa = feats[f"u|{r['rule_id']}|alert"]
        if not fa["ok"]:
            return "alert expr does not parse"
        aggs = fa["aggs"] + [a for k in r["_rec_keys"] for a in feats[k]["aggs"]]
        if not aggs:
            return "no aggregation operator"
        how = []
        keeps = sorted({g for a in aggs if not a["without"] for g in a["grouping"] if g in ID_LABELS})
        if keeps:
            how.append("by keeps " + ", ".join(keeps))
        if any(a["without"] and not a["drops_id"] for a in aggs):
            how.append("without(...) leaves them")
        if any(a["op"] in ("topk", "bottomk", "limitk", "limit_ratio") for a in aggs):
            how.append("topk-like")
        return f"every aggregation keeps an identity label ({'; '.join(how)})"

    cats = collections.Counter(reason_fn(r).split(" (")[0] for r in fn)
    naive_res["checker_only_naive_reason"] = cats
    naive_res["checker_only_naive_reason_detail"] = collections.Counter(reason_fn(r) for r in fn)

    # the strict pint aggregate policy as a detector, and its histogram_quantile blind spot
    agg_name = "promql/aggregate [keep instance] (strict policy)"
    for r in union:
        r["pint_aggregate"] = agg_name in r["pint"]
    naive_res["pint_aggregate_vs_checker_supported"] = kappa([r["pint_aggregate"] for r in sup],
                                                             [r["is_L3"] for r in sup])
    hq = [r for r in L3 if "histogram_quantile" in r["expr"]]
    naive_res["L3_histogram_quantile"] = {"n": len(hq), "naive": sum(1 for r in hq if r["naive"]),
                                          "pint_aggregate": sum(1 for r in hq if r["pint_aggregate"])}

    # linter files vs the checker's recording-rule expansion (transitive chains)
    short = collections.Counter()
    for r in union:
        rre = chk[(r["corpus"], r["rule_id"])].get("recording_rules_expanded") or []
        if len(rre) > r["n_recording_deps"]:
            short[f"{'L3' if r['is_L3'] else 'nonL3'}|{'supported' if r['supported'] else 'unsupported'}|"
                  f"naive={r['naive']}"] += 1
    naive_res["linter_file_fewer_recording_rules_than_checker"] = short

    def fp_reason(r):
        k = chk[(r["corpus"], r["rule_id"])]
        return k.get("direction_path") or ""

    def pick(rows, n=5, key=None):
        rows = sorted(rows, key=lambda r: (0 if r["corpus"] == "pilot" and r["source_key"] == "kube-prometheus" else
                                           1 if r["corpus"] == "pilot_mixins" else
                                           2 if r["corpus"] == "pilot" else 3, -(r.get("stars") or 0), r["rule_id"]))
        seen, outl = set(), []
        for r in rows:
            k = key(r) if key else r["source_key"]
            if k in seen:
                continue
            seen.add(k)
            outl.append(r)
            if len(outl) == n:
                break
        return outl

    ex_fp = pick(fp, key=lambda r: r["level"] + "|" + (fp_reason(r).split(":")[-1][:40]))
    ex_fn = pick(fn, key=lambda r: reason_fn(r).split(" (")[0] + "|" + "+".join(r["classes"]) + "|" + r["source_key"])

    def short(e, n=170):
        e = " ".join(l for l in e.splitlines() if not l.strip().startswith("#"))
        e = re.sub(r"\s+", " ", e).strip()
        return e if len(e) <= n else e[: n - 1] + "…"

    md.append("### Naive-only (naive flags, checker does not flag L3): 5 examples\n")
    md.append("| rule | source | expr (abridged) | checker level and reason |")
    md.append("|---|---|---|---|")
    for r in ex_fp:
        md.append(f"| `{r['alert_name']}` ({r['rule_id']}) | {r['source_key']} | `{short(r['expr'])}` | "
                  f"{r['level']}: {short(fp_reason(r), 200)} |")
    md.append("")
    md.append("### Checker-only (checker L3, naive silent): 5 examples\n")
    md.append("| rule | source | expr (abridged) | checker class/manifestation | why naive misses |")
    md.append("|---|---|---|---|---|")
    for r in ex_fn:
        md.append(f"| `{r['alert_name']}` ({r['rule_id']}) | {r['source_key']} | `{short(r['expr'])}` | "
                  f"{'+'.join(r['classes'])} / {r['manifestation']} | {reason_fn(r)} |")
    md.append("")

    # ---------------- companions
    comp = companions(union, feats)
    for r in union:
        c = comp[r["rule_id"]]
        r["comp"] = c
        r["c_absent_group"] = bool(c["absent_group"])
        r["c_absent_file"] = bool(c["absent_file"])
        r["c_absent_file_strict"] = bool(c["absent_file_strict"])
        r["c_absent_in_rule"] = c["absent_in_rule"]
        r["c_up_file_job"] = bool(c["up_file_job"])
        r["c_up_repo_job"] = bool(c["up_repo_job"])
        r["c_up_repo_any"] = bool(c["up_repo_any"])
        r["c_kff"] = bool(c["kff"])
        r["c_any"] = r["c_absent_file"] or r["c_up_repo_job"] or r["c_kff"] or r["c_absent_in_rule"]
    md.append("## Table D: companion and protection adoption\n")
    md.append(hdr)
    md.append(sep)
    for label, f in (("absent()/absent_over_time() alert on a same-metric selector, same group", "c_absent_group"),
                     ("… same file (metric name match)", "c_absent_file"),
                     ("… same file, same metric and absent matchers ⊆ rule matchers (strict)", "c_absent_file_strict"),
                     ("`or absent(...)` inside the rule itself", "c_absent_in_rule"),
                     ("`up == 0`/TargetDown-style alert covering the rule's job, same file", "c_up_file_job"),
                     ("… same repository (job-matched or job-agnostic)", "c_up_repo_job"),
                     ("… same repository, any `up` companion (job ignored)", "c_up_repo_any"),
                     ("`keep_firing_for` set on the rule", "c_kff"),
                     ("**any of: absent (file), up (repo, job), kff, in-rule absent**", "c_any")):
        md.append(f"| {label} | " + " | ".join(row_cells(union, (lambda ff: lambda r: r[ff])(f))) + " |")
    md.append("")
    kffv = collections.Counter(r["keep_firing_for"] for r in L3 if r["keep_firing_for"])
    md.append(f"`keep_firing_for` values on L3 rules: {dict(kffv)}.\n")

    # absent() on every input selector is part of the witness confirmation criterion (checker/silencecheck/witness.py,
    # criterion 3: "absent(<each input selector>) is empty at the probe time"), asserted by promtool in the final
    # witness file; so in every confirmed witness an absent() companion on the rule's own selectors is silent.
    abs_w = {"confirmed_L3_witnesses": sum(1 for r in L3 if r["witness_confirmed"]),
             "absent_silent_by_construction": sum(1 for r in L3 if r["witness_confirmed"])}
    md.append(f"Witnesses: in all {abs_w['confirmed_L3_witnesses']} confirmed L3 witnesses promtool asserts "
              f"absent(<each input selector>) is empty at the check time (witness.py criterion 3).\n")

    # ---------------- top-10 unflagged
    unflagged = [r for r in L3 if not r["any_tool_loss"] and r["witness_confirmed"]]

    def tier(r):
        if r["corpus"] == "pilot" and r["source_key"] == "kube-prometheus":
            return 0
        if r["corpus"] == "pilot_mixins":
            return 1
        if r["corpus"] == "pilot":
            return 2
        return 3

    # prominence ranking: kube-prometheus (3), monitoring mixins (3, distinct mixins), awesome-prometheus-alerts (2),
    # GitHub by stars (2, distinct repos); one rule per expression family; ties by alert name
    caps = {0: 3, 1: 3, 2: 2, 3: 2}
    top, used_fam, used_src, per_tier = [], set(), set(), collections.Counter()
    for r in sorted(unflagged, key=lambda r: (tier(r), -(r.get("stars") or 0), r["alert_name"])):
        t = tier(r)
        k = chk[(r["corpus"], r["rule_id"])]
        fam = k.get("expr_family_key")
        src = (t, k.get("origin_mixin") if t == 1 else r["repo"])
        if per_tier[t] >= caps[t] or fam in used_fam or (t in (1, 3) and src in used_src):
            continue
        used_fam.add(fam)
        used_src.add(src)
        per_tier[t] += 1
        top.append(r)
        if len(top) == 10:
            break

    res = {
        "counts": {"union": len(union), "L3": len(L3), "nonL3": len(nonL3),
                   "nonL3_supported": sum(1 for r in nonL3 if r["supported"]),
                   **{k: sum(1 for r in L3 if r[f]) for k, f in COLS}},
        "pint_runs_problem_counts": pint_runs,
        "promruval_meta": pr_meta,
        "promtool_invalid": collections.Counter(v for v in pt_cls.values() if v),
        "tool_rows": tool_rows,
        "out_of_the_box_loss_any": {"L3": sum(1 for r in L3 if r["oob_loss_any"]),
                                    "nonL3": sum(1 for r in nonL3 if r["oob_loss_any"]),
                                    "L3_promql_rate": sum(1 for r in L3 if "promql/rate" in r["pint"])},
        "naive": naive_res,
        "unflagged_L3_confirmed": len(unflagged),
        "unflagged_L3": sum(1 for r in L3 if not r["any_tool_loss"]),
        "top10": [r["rule_id"] for r in top],
        "witness_absent_assertion": abs_w,
        "companion_L3": {f: sum(1 for r in L3 if r[f]) for f in
                         ("c_absent_group", "c_absent_file", "c_absent_file_strict", "c_absent_in_rule",
                          "c_up_file_job", "c_up_repo_job", "c_up_repo_any", "c_kff", "c_any")},
        "companion_nonL3": {f: sum(1 for r in nonL3 if r[f]) for f in
                            ("c_absent_group", "c_absent_file", "c_absent_file_strict", "c_absent_in_rule",
                             "c_up_file_job", "c_up_repo_job", "c_up_repo_any", "c_kff", "c_any")},
        "grafana": {"L3_single_output": sum(1 for r in L3 if r["single_output"]),
                    "L3_Mvanish_single_output": sum(1 for r in L3 if r["grafana_nodata"]),
                    "L3_pure_Mvanish": sum(1 for r in L3 if r["M_vanish"] and not r["M_persist"]),
                    "L3_pure_Mvanish_single": sum(1 for r in L3 if r["M_vanish"] and not r["M_persist"]
                                                  and r["single_output"])},
    }
    (OUT / "results.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    md.append("## Top-10 candidates (unflagged by every loss-related check, witness-confirmed)\n")
    md.append(f"Unflagged L3: {res['unflagged_L3']} of {len(L3)}; witness-confirmed and unflagged: {len(unflagged)}.\n")
    for r in top:
        w = wit[(r["corpus"], r["rule_id"])]
        md.append(f"- {r['rule_id']} `{r['alert_name']}` [{r['source_key']}; {r['file_path']}] "
                  f"{'+'.join(r['classes'])}/{r['manifestation']} t_loss={w['t_loss']} t_resolve={w['t_resolve']} "
                  f"naive={r['naive']} other_flags={sorted(r['pint']) + sorted(r['promruval'])}")
    (OUT / "TABLES.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    keep = ("rule_id", "corpus", "source_key", "repo", "alert_name", "level", "classes", "manifestation",
            "supported", "parse_ok", "naive", "naive_alert_only", "naive_instance", "single_output", "pint",
            "promruval", "promruval_load_error", "promtool", "grafana_nodata", "pint_loss_any",
            "pint_loss_any_nonblanket", "promruval_loss_any", "any_tool_loss", "any_tool_any", "comp",
            "witness_confirmed")
    with open(OUT / "per_rule.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for r in union:
            fh.write(json.dumps({k: r[k] for k in keep}, ensure_ascii=False) + "\n")
    print(json.dumps(res, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
