"""WITNESS_SUMMARY.md writer for checker v1."""
from __future__ import annotations

import collections
import statistics
from datetime import datetime, timezone

from .report import pct, wilson

CORPUS_TITLES = {"pilot": "corpus/pilot", "pilot_mixins": "corpus/pilot_mixins", "github": "corpus/github"}
REASONS = ["regex", "time_function", "join_cardinality", "histogram", "threshold_from_series",
           "for_too_long", "search_exhausted", "parse", "other"]


def _tbl(header, rows):
    out = ["| " + " | ".join(header) + " |",
           "|" + "|".join("---" if i == 0 else "---:" for i in range(len(header))) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def _rate(rows):
    n = len(rows)
    k = sum(1 for r in rows if r.get("confirmed"))
    if not n:
        return "–"
    lo, hi = wilson(k, n)
    return f"{k}/{n} ({pct(k, n)}; CI {lo:.0f}–{hi:.0f}%)"


def _one(s, n=160):
    s = " ".join(str(s or "").split()).replace("|", "\\|")
    return s if len(s) <= n else s[: n - 1] + "…"


GROUPS = [
    ("has H3", lambda r: "H3" in (r.get("v0_classes") or [])),
    ("has H2", lambda r: "H2" in (r.get("v0_classes") or [])),
    ("H3 only", lambda r: (r.get("v0_classes") or []) == ["H3"]),
    ("H3+H2", lambda r: (r.get("v0_classes") or []) == ["H3", "H2"]),
    ("H2 only", lambda r: (r.get("v0_classes") or []) == ["H2"]),
    ("has H3-fallback", lambda r: "H3-fallback" in (r.get("v0_classes") or [])),
    ("predicted L3a", lambda r: r.get("v0_subtype") == "L3a"),
    ("predicted L3b", lambda r: r.get("v0_subtype") == "L3b"),
    ("predicted L3a+L3b", lambda r: r.get("v0_subtype") == "L3a+L3b"),
]


def write_witness_summary(results, path, meta, wdir=None):
    title = "# Checker v1: witnesses and promtool confirmation" + (f" ({meta['title']})" if meta.get("title") else "")
    L = [title, ""]
    L.append(f"- Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} by `run_witness.py`; "
             f"engine `{meta.get('promtool')}` (`promtool test rules`); runtime {meta.get('runtime_s')} s.")
    L.append("- Spec: `CHECKER_V1_SPEC.md`; decisions D27–D82 in `DECISIONS.md`. A rule is **confirmed** only if "
             "its final witness file passed promtool with exit code 0. That file holds the control and hazard "
             "tests and the input-presence and pre-threshold assertions. Its copy in `witnesses/` was replayed and "
             "passed as well.")
    if meta.get("replay"):
        rp = meta["replay"]
        L.append(f"- Independent replay of every witness file after the run: **{rp['passed']}/{rp['total']} "
                 f"exit code 0**.")
    if meta.get("domain"):
        dm = meta["domain"]
        L.append(f"- Domain audit (D46: every input sample ≥ 0, counters never decrease): "
                 f"**{dm['files'] - len(dm['negative_files'])}/{dm['files']}** witness files contain no negative "
                 f"sample" + (f"; violations: {', '.join(dm['negative_files'])}." if dm["negative_files"] else "."))
    L.append("- Criteria:")
    L.append("  1. the control fires and stays firing;")
    L.append("  2. after a strict subset of entities goes stale, the alert is not firing, and an instance that "
             "fired just before the loss carries no deleted entity's label (otherwise the resolution is L2);")
    L.append("  3. `absent(<each input selector>)` is empty at the probe time;")
    L.append("  4. the pre-threshold expression has a sample for that instance (L3a) or has none (L3b).")
    L.append("")
    if meta.get("v11"):
        rr = meta["v11"].get("rerun", {})
        L.insert(4, "- **v1.1 (D47, D49):** only rules whose classification changed against the v0 snapshot were re-run "
                    "with the v1.1 checker and generator (" + ", ".join(f"{CORPUS_TITLES.get(k, k)} {v}" for k, v in rr.items())
                    + f" rules; field `v11_rerun`; v1.1 runtime {meta['v11'].get('runtime_s_v11')} s). Every other row and "
                    "witness is the v1 result; both negative-control samples were run with v1.1.")
    if meta.get("v12"):
        m12 = meta["v12"]
        rr, dr = m12.get("rerun", {}), m12.get("dropped", {})
        names = [k for k in results if not k.startswith("negative")]
        L.insert(5 if meta.get("v11") else 4,
                 "- **v1.2 (D50-D65):** rules whose classification changed against v1.1 were re-run with the v1.2 "
                 "checker and generator (" + ", ".join(f"{CORPUS_TITLES.get(k, k)} {rr.get(k, 0)}" for k in names)
                 + " rules; field `v12_rerun`); rows of rules that are no longer L3 were dropped ("
                 + ", ".join(f"{CORPUS_TITLES.get(k, k)} {dr.get(k, 0)}" for k in names)
                 + f"); v1.2 runtime {m12.get('runtime_s_v12')} s. Both negative-control samples were re-run "
                 "with v1.2."
                 + (" **Second search pass (D65):** the re-runs left unconfirmed were searched again with the "
                    "full-first plan order (" + ", ".join(
                        f"{CORPUS_TITLES.get(k, k)} {m12['retry'].get(k, {}).get('confirmed', 0)}/"
                        f"{m12['retry'].get(k, {}).get('n', 0)} confirmed" for k in names)
                    + f"; field `v12_retry`; runtime {m12.get('runtime_s_v12_retry')} s); the negative controls "
                    "were re-run with it." if m12.get("retry") else ""))
    if meta.get("v13"):
        m13 = meta["v13"]
        rr, dr = m13.get("rerun", {}), m13.get("dropped", {})
        names = [k for k in results if not k.startswith("negative")]
        L.insert(4 + bool(meta.get("v11")) + bool(meta.get("v12")),
                 "- **v1.3 (D67-D82):** rules whose classification changed against v1.2 were re-run with the v1.3 "
                 "checker and generator (" + ", ".join(f"{CORPUS_TITLES.get(k, k)} {rr.get(k, 0)}" for k in names)
                 + " rules; field `v13_rerun`); rows of rules that are no longer L3 were dropped ("
                 + ", ".join(f"{CORPUS_TITLES.get(k, k)} {dr.get(k, 0)}" for k in names)
                 + f"); v1.3 runtime {m13.get('runtime_s_v13')} s."
                 + ("" if meta.get("v14") else " The negative controls were not re-run; their `current level` is "
                    "the v1.3 classification."))
    if meta.get("v14"):
        m14 = meta["v14"]
        rr, dr = m14.get("rerun", {}), m14.get("dropped", {})
        names = [k for k in results if not k.startswith("negative")]
        L.insert(4 + bool(meta.get("v11")) + bool(meta.get("v12")) + bool(meta.get("v13")),
                 "- **v1.4 (D83-D99):** rules whose classification changed against v1.3 and are L3 were re-run with "
                 "the v1.4 checker and generator (" + ", ".join(f"{CORPUS_TITLES.get(k, k)} {rr.get(k, 0)}"
                                                             for k in names)
                 + " rules; field `v14_rerun`); rows of rules that are no longer L3 (mostly `out_of_core:*`) were "
                 "dropped (" + ", ".join(f"{CORPUS_TITLES.get(k, k)} {dr.get(k, 0)}" for k in names)
                 + f"); v1.4 runtime {m14.get('runtime_s_v14')} s. Both negative-control samples were re-run with "
                 "v1.4; their `current level` is the v1.4 classification.")
    l3 = {k: v for k, v in results.items() if not k.startswith("negative")}
    allrows = [r for v in l3.values() for r in v]
    conf = [r for r in allrows if r.get("confirmed")]

    L.append("## 1. Confirmation rate")
    L.append("")
    rows = [["**all v0-L3 rules**", len(allrows), _rate(allrows)]]
    for name, rs in l3.items():
        rows.append([CORPUS_TITLES.get(name, name), len(rs), _rate(rs)])
        by_src = collections.defaultdict(list)
        for r in rs:
            by_src[r.get("source")].append(r)
        if len(by_src) > 1:
            for src, xs in sorted(by_src.items()):
                rows.append([f"— source `{src}`", len(xs), _rate(xs)])
    L += _tbl(["population", "L3 rules", "confirmed (Wilson 95% CI)"], rows)
    L.append("")
    L.append("### Per v0 class and predicted subtype")
    L.append("")
    rows = []
    for label, fn in GROUPS:
        xs = [r for r in allrows if fn(r)]
        if not xs:
            continue
        rows.append([label, len(xs), _rate(xs)] + [_rate([r for r in rs if fn(r)]) for rs in l3.values()])
    L += _tbl(["v0 group", "n", "confirmed (all)"] + [CORPUS_TITLES.get(k, k) for k in l3], rows)
    L.append("")
    tc = collections.Counter(f"{r.get('target_class')}{'/' + r['target_gate'] if r.get('target_gate') else ''}"
                             for r in conf)
    L.append("Hazard exercised by the confirming witness (the target of the first passing candidate): " +
             ", ".join(f"`{k}` {v}" for k, v in tc.most_common()) + ".")
    L.append("")

    L.append("## 2. Predicted (v0) vs observed subtype")
    L.append("")
    cm = collections.Counter((r.get("v0_subtype"), r.get("observed_subtype")) for r in conf)
    MF = {"L3a": "M-persist", "L3b": "M-vanish", "L3a+L3b": "M-persist+M-vanish"}
    rows = [[f"`{p}` ({MF[p]})", cm.get((p, "L3a"), 0), cm.get((p, "L3b"), 0),
             sum(cm.get((p, o), 0) for o in ("L3a", "L3b"))] for p in ("L3a", "L3b", "L3a+L3b")]
    L += _tbl(["predicted \\ observed", "L3a (M-persist)", "L3b (M-vanish)", "confirmed"], rows)
    agree = sum(1 for r in conf if r.get("observed_subtype") in (r.get("v0_subtype") or "").split("+"))
    L.append("")
    L.append(f"**Agreement (observed subtype ∈ predicted set): {agree}/{len(conf)} ({pct(agree, len(conf))}).**")
    L.append("")
    L.append("For `L3a+L3b` predictions, either observation agrees. The search tries partial deletions first "
             "for these rules. The observed subtype is therefore the first path found, not necessarily the only "
             "one.")
    dis = [r for r in conf if r.get("observed_subtype") not in (r.get("v0_subtype") or "").split("+")]
    if dis:
        L.append("")
        L.append("Disagreements:")
        L.append("")
        for r in dis:
            L.append(f"- {r['alert_name']} ({r['source']}): predicted `{r.get('v0_subtype')}`, observed "
                     f"`{r.get('observed_subtype')}`; pre-threshold `{_one(r.get('pre_expr'), 120)}` → "
                     f"{r.get('pre_samples') or 'empty'}")
    L.append("")
    delays = [r["t_resolve"] - r["t_loss"] for r in conf if r.get("t_resolve") is not None and r.get("t_loss")]
    if delays:
        dc = collections.Counter(delays)
        L.append("Resolution delay after the loss (t_resolve − t_loss, minutes):")
        L.append(f"- median {statistics.median(delays):g}, range {min(delays)}–{max(delays)}; distribution " +
                 ", ".join(f"{k}: {v}" for k, v in sorted(dc.items())) + ".")
        L.append("- 0 means the next evaluation (instant selectors with a staleness marker).")
        L.append("- Range functions take about the window length.")
        L.append("- `keep_firing_for` adds its hold.")
        L.append("")

    L.append("## 3. Unconfirmed rules: reasons")
    L.append("")
    rows = []
    for rsn in REASONS:
        cells, tot = [f"`{rsn}`"], 0
        for rs in l3.values():
            k = sum(1 for r in rs if not r.get("confirmed") and r.get("reason_unconfirmed") == rsn)
            cells.append(k)
            tot += k
        if tot:
            rows.append(cells + [tot])
    L += _tbl(["reason"] + [CORPUS_TITLES.get(k, k) for k in l3] + ["total"], rows)
    L.append("")
    L.append("Each unconfirmed rule is listed below. The detail column counts the first criterion that failed, "
             "per candidate.")
    L.append("")
    L.append("| corpus | rule | reason | expr | detail |")
    L.append("|---|---|---|---|---|")
    for name, rs in l3.items():
        for r in rs:
            if not r.get("confirmed"):
                L.append(f"| {name} | {r.get('alert_name')} | `{r.get('reason_unconfirmed')}` | "
                         f"`{_one(r.get('expr'), 110)}` | {_one(r.get('reason_detail'), 140)} |")
    L.append("")

    L.append("## 4. Example witnesses")
    L.append("")
    for r in _examples(conf, 10):
        L.append(f"### {r['alert_name']} ({r['source']}, `{r['rule_id']}`)")
        L.append("")
        L.append(f"- **Expr:** `{_one(r.get('expr'), 400)}`" + (f"; `for: {r.get('for')}`" if r.get("for") else ""))
        L.append(f"- **v0:** {r.get('v0_classes')}, predicted `{r.get('v0_subtype')}`; "
                 f"**observed `{r.get('observed_subtype')}`**")
        tl = r.get("timeline", {})
        L.append(f"- **Timeline:**")
        L.append(f"  - K={r.get('K')} entities; {r.get('entities_bad')} faulty from {tl.get('fault')}m;")
        L.append(f"  - {r.get('entities_deleted')} stale at t_loss={tl.get('t_loss')}m; end {tl.get('end')}m;")
        L.append(f"  - the alert fires from {r.get('first_firing')}m and resolves at {r.get('t_resolve')}m.")
        L.append("- **Values (fault phase):** " + "; ".join(_one(v, 150) for v in (r.get("values") or [])[:6]))
        L.append(f"- **Pre-threshold at the probe:** `{_one(r.get('pre_expr'), 160)}` → {r.get('pre_samples') or 'empty'}")
        L.append(f"- **Replay:** `promtool test rules {r['rule_id']}.yml` in `{meta.get('witness_rel', 'witnesses/')}`")
        L.append("")

    negs = [(k, v) for k, v in results.items() if k.startswith("negative")]
    if negs:
        L.append("## 5. Negative control (L2-only / deletion-safe samples)")
        L.append("")
        L.append("- **Search:** the same as for L3 rules, with generic targets: every comparison on the output "
                 "path and every pooled output. A witness for a rule that the *current* checker does not call L3 "
                 "is a false negative of the current checker.")
        L.append("")
    nm = meta.get("neg") or {}
    for si, (key, neg) in enumerate(negs, 1):
        info = nm.get(key, {})
        found = [r for r in neg if r.get("confirmed")]
        fn = [r for r in found if r.get("v0_level") != "L3"]
        lv = collections.Counter(r.get("v0_level") for r in neg)
        sub = {"negative": "negative_control", "negative2": "negative_control2"}.get(key, key)
        L.append(f"### 5.{si} Sample `{key}` (seed {info.get('seed')})")
        L.append("")
        L.append(f"- **Sample:** {len(neg)} rules drawn at random (seed {info.get('seed')}) from the "
                 f"{info.get('pool', '?')} {info.get('desc', 'L2-only / deletion-safe pilot rules')}. Their level "
                 f"under the current checker: {', '.join(f'{k} {v}' for k, v in lv.items())}.")
        L.append(f"- **Witnesses found: {len(found)}/{len(neg)}; false negatives of the current checker: "
                 f"{len(fn)}.**")
        L.append("")
        for r in found:
            L.append(f"  - **{r['alert_name']}** (`{r['rule_id']}`, current level {r.get('v0_level')}"
                     f"{', classes ' + '+'.join(r.get('v0_classes') or []) if r.get('v0_classes') else ''}): "
                     f"`{_one(r.get('expr'), 200)}`; observed {r.get('observed_subtype')}, deleted "
                     f"{r.get('entities_deleted')}; witness `witnesses/{sub}/{r['rule_id']}.yml`")
        if found:
            L.append("")
        nr = collections.Counter(r.get("reason_unconfirmed") for r in neg if not r.get("confirmed"))
        det = collections.Counter()
        for r in neg:
            for k, v in (r.get("candidate_failures") or {}).items():
                det[k] += v
        L.append("- **No-witness outcomes:** " + ", ".join(f"`{k}` {v}" for k, v in nr.most_common()) + ".")
        L.append("- **Candidate failure modes summed over the sample:** " +
                 ", ".join(f"{k} {v}" for k, v in det.most_common()) + ".")
        L.append("")
    L += meta.get("extra_sections") or []
    L += _v2_section(l3, meta)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(L) + "\n")


def _v2_section(l3, meta):
    """Formal model v2 accounting, kept separate from the confirmation results above."""
    L = ["## 6. Formal model v2 accounting (separate; confirmation results unchanged)", ""]
    L.append("- **Aliases:** `L3a` ≡ **M-persist**, `L3b` ≡ **M-vanish** (rq2_theory/FORMAL_MODEL.md §2.3). The "
             "jsonl rows carry both: `observed_subtype` / `observed_manifestation` and `v0_subtype` / "
             "`v0_manifestation`.")
    allrows = [r for rs in l3.values() for r in rs]
    heur = [r for r in allrows if r.get("name_inferred_recording")]
    vt = [r for r in allrows if r.get("value_templated_labels")]
    inside = [r for r in allrows if not r.get("name_inferred_recording") and not r.get("value_templated_labels")]
    L.append(f"- **Heuristic bucket:** v0-L3 rules whose classification depends on a NAME-INFERRED recording rule "
             f"(unknown definition): **{len(heur)}**. For T2 they count as `unsupported`. Confirmed: "
             f"{sum(1 for r in heur if r.get('confirmed'))}.")
    if meta.get("v12"):
        L.append("  - Since v1.2 (D62) such rules, and rules with data-templated labels, have `level: unsupported` "
                 "(`best_effort_level` keeps the heuristic class). They are no longer L3 and have no witness row, "
                 "so both counts here are 0 by construction. Their v1.1 rows are in `results/v11/`.")
    for r in heur[:20]:
        L.append(f"  - {r['alert_name']} ({r.get('source')}): confirmed={r.get('confirmed')}, "
                 f"reason={r.get('reason_unconfirmed')}")
    if len(heur) > 20:
        L.append(f"  - … and {len(heur) - 20} more (field `name_inferred_recording` in the jsonl).")
    L.append(f"- **Value-templated rule labels** (`$value` / `.Value` in `labels:`; out of scope under S-key): "
             f"**{len(vt)}** v0-L3 rules. Confirmed: {sum(1 for r in vt if r.get('confirmed'))}.")
    L.append(f"- **Confirmation rate inside the T2 fragment** (excluding both groups): {_rate(inside)}.")
    pdc = meta.get("postdrain")
    if pdc:
        L.append(f"- **Post-drain check:** every confirmed witness was re-run with extra assertions at "
                 f"t_post = t_check + 3 = t_loss + `keep_firing_for` + max window + 6. That is past the drain "
                 f"phase W(r) = max window + lookback (5m) of §3. The extra assertions are:")
        L.append("  - the alert is not firing at t_post and at the end;")
        L.append("  - `absent(<input>)` is empty;")
        L.append("  - `count(pre-threshold)` is unchanged.")
        L.append(f"  - **Result: {pdc['passed']}/{pdc['total']} pass.**" +
                 (f" Failed: {', '.join(pdc['failed'])}." if pdc.get("failed") else ""))
    L.append("")
    return L


def _examples(conf, k):
    picked, seen = [], set()
    for r in sorted(conf, key=lambda r: (r.get("source") or "", r.get("alert_name") or "")):
        key = (r.get("source"), r.get("observed_subtype"), tuple(r.get("v0_classes") or []))
        if key in seen:
            continue
        seen.add(key)
        picked.append(r)
        if len(picked) >= k:
            return picked
    for r in sorted(conf, key=lambda r: r.get("rule_id") or ""):
        if r not in picked:
            picked.append(r)
        if len(picked) >= k:
            break
    return picked
