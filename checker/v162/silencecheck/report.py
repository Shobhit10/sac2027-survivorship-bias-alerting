"""SUMMARY.md and AGREEMENT_50.md writers."""
from __future__ import annotations

import collections
import json
import math
from datetime import datetime, timezone

from .config import LEVELS

HAND_MAP = {"L3-H3": "L3", "L3-H2": "L3", "L3": "L3", "L2": "L2-only", "L2-safe-min": "deletion-safe",
            "ABSENCE": "absence-firing"}


def pct(a, b):
    return f"{100.0 * a / b:.1f}%" if b else "–"


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (100 * max(0.0, c - h), 100 * min(1.0, c + h))


def _groups(rows, key="source"):
    g = collections.OrderedDict()
    g["ALL"] = rows
    for src in sorted({r.get(key) or "?" for r in rows}):
        g[src] = [r for r in rows if (r.get(key) or "?") == src]
    return g


def _table(header, lines):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---:" if i else "---" for i in range(len(header))) + "|"]
    out += ["| " + " | ".join(str(c) for c in line) + " |" for line in lines]
    return out


def _count_table(groups, keys, fn, first_col="level"):
    header = [first_col] + [f"{g} (n={len(rs)})" for g, rs in groups.items()]
    lines = []
    for k in keys:
        row = [f"`{k}`"]
        for g, rs in groups.items():
            n = sum(1 for r in rs if fn(r, k))
            row.append(f"{n} ({pct(n, len(rs))})")
        lines.append(row)
    return _table(header, lines)


def write_summary(rows, path, meta, by_field=None):
    groups = _groups(rows)
    L = [f"# Checker v0 results (classification v1.4, D47 + D50-D64 + D67-D79 + F_core D83-D98): "
         f"{meta.get('title', 'pilot corpus')}", ""]
    L.append(f"- Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} by `run_checker.py` "
             f"(silencecheck {meta.get('version')}, promql-parser {meta.get('parser_version')}).")
    L.append(f"- Inputs: `{meta.get('rules')}` ({len(rows)} alerting rules), `{meta.get('recording')}` "
             f"({meta.get('n_recording')} recording rules).")
    L.append(f"- Identity labels: {', '.join(meta.get('identity', []))}. Non-pinning (C1b, D51): "
             f"{', '.join(meta.get('nonpinning', [])) or 'none'}"
             f"{'; `instance` pins only with `job`' if meta.get('instance_relabelled') else ''}.")
    L.append("- Unit = one alerting rule (not deduplicated); a distinct-expression table is at the end.")
    L.append("- Percentages are of the column's rule count. `L3` = structural hazard (spec §2 + addendum); "
             "`unsupported` rules contain a feature outside the v0 fragment anywhere in the "
             "recording-rule-expanded expression (their best-effort level is reported separately).")
    L.append("")

    L.append("## 1. Levels")
    L.append("")
    L += _count_table(groups, LEVELS, lambda r, k: r["level"] == k)
    L.append("")
    L.append("L3 prevalence with Wilson 95% CI:")
    L.append("")
    for g, rs in groups.items():
        k = sum(1 for r in rs if r["level"] == "L3")
        lo, hi = wilson(k, len(rs))
        L.append(f"- {g}: {k}/{len(rs)} = {pct(k, len(rs))} (CI {lo:.1f}–{hi:.1f}%)")
    L.append("")

    L.append("## 2. Hazard classes (rules with the class; a rule can have several)")
    L.append("")
    L += _count_table(groups, ["H3", "H2", "H3-fallback"], lambda r, k: k in r["classes"], "class")
    L.append("")
    combos = collections.Counter("+".join(r["classes"]) for r in rows if r["level"] == "L3")
    L.append("Class combinations among L3 rules (all sources): " +
             ", ".join(f"`{k}` {v}" for k, v in combos.most_common()) + ".")
    L.append("")
    gates = collections.Counter(g for r in rows if r["level"] == "L3" for g in r.get("gate_ops", []))
    only_unless = sum(1 for r in rows if r["level"] == "L3" and r["classes"] == ["H2"] and r["gate_ops"] == ["unless"])
    L.append(f"H2 gate operators: " + (", ".join(f"`{k}` {v}" for k, v in gates.most_common()) or "none") +
             f". L3 rules whose only hazard is an `unless` gate (see DECISIONS D2; L2 under the spec's "
             f"literal unless sentence): {only_unless}.")
    L.append("")

    L.append("## 3. L3 subtypes (addendum: L3a value persists; L3b pre-threshold value vanishes)")
    L.append("")
    subs = ["L3a", "L3b", "L3a+L3b"]
    L += _count_table(groups, subs, lambda r, k: r["level"] == "L3" and r.get("l3_subtype") == k, "l3_subtype")
    L.append("")
    L.append("Rows are exclusive (`L3a` = L3a only). Any-L3a = L3a + L3a+L3b; any-L3b = L3b + L3a+L3b.")
    L.append("")

    L.append("## 4. Fallback idiom (`X or vector(c)` feeding a comparison): `fallback_masks_L1`")
    L.append("")
    L += _count_table(groups, ["fallback_masks_L1"], lambda r, k: r.get("fallback_masks_L1"), "flag")
    L.append("")
    fb = [r for r in rows if r.get("fallback_masks_L1")]
    if fb:
        L.append("| rule | source | level | value side at total loss | expr |")
        L.append("|---|---|---|---|---|")
        for r in fb:
            L.append(f"| {r['alert_name']} | {r['source']} | {r['level']} | {r.get('fallback_value_side')} | "
                     f"`{_one(r['expr'], 160)}` |")
        L.append("")

    L.append("## 5. Domain / model flags among L3 rules")
    L.append("")
    l3 = [r for r in rows if r["level"] == "L3"]
    fc = collections.Counter(f for r in l3 for f in r["domain_flags"])
    if fc:
        L += _table(["flag", "L3 rules", "% of L3"], [[f"`{f}`", n, pct(n, len(l3))] for f, n in fc.most_common()])
    else:
        L.append("none")
    L.append("")
    MODEL = {"ksm_object_entities", "recording_rule_unresolved", "alerts_meta_series",
             "without_pools_but_keeps_instance"}
    robust = [r for r in l3 if not set(r["domain_flags"]) & MODEL]
    L.append(f"L3 rules without a deletion-model caveat (none of {', '.join(f'`{m}`' for m in sorted(MODEL))}): "
             f"{len(robust)}/{len(rows)} = {pct(len(robust), len(rows))}.")
    L.append("")
    nl3 = [r for r in rows if r["level"] in ("L2-only", "deletion-safe")]
    weak = [r for r in rows if r["level"] == "L2-only" and "weak_identity_grouping" in r["domain_flags"]]
    L.append(f"Sensitivity in the other direction: L2-only rules whose only per-entity grouping is a weak identity "
             f"label (`container`/`endpoint`, flag `weak_identity_grouping`): {len(weak)} of "
             f"{sum(1 for r in rows if r['level'] == 'L2-only')} L2-only rules; with those counted as pooled, they "
             f"would need re-checking as L3 candidates.")
    L.append("")
    fc2 = collections.Counter(f for r in nl3 for f in r["domain_flags"])
    if fc2:
        L.append("Flags among L2-only + deletion-safe rules: " +
                 ", ".join(f"`{f}` {n}" for f, n in fc2.most_common()) + ".")
        L.append("")

    L.append("## 6. Unsupported rules")
    L.append("")
    un = [r for r in rows if r["level"] == "unsupported"]
    feat = collections.Counter(f for r in un for f in r["unsupported_features"])
    if un:
        L += _table(["feature", "rules"], [[f"`{f}`", n] for f, n in feat.most_common()])
        L.append("")
        bel = collections.Counter(r["best_effort_level"] for r in un)
        L.append("Best-effort level of unsupported rules (unsupported nodes approximated; not part of the "
                 "level counts): " + ", ".join(f"`{k}` {v}" for k, v in bel.most_common()) + ".")
    else:
        L.append("none")
    L.append("")

    L.append("## 7. Recording-rule expansion")
    L.append("")
    exp = [r for r in rows if r["recording_rules_expanded"]]
    sc = collections.Counter(e["scope"] for r in exp for e in r["recording_rules_expanded"])
    L.append(f"Rules referencing a recording rule: {len(exp)}; expansions by scope: " +
             (", ".join(f"`{k}` {v}" for k, v in sc.most_common()) or "none") + ".")
    L.append("")

    L.append("## 8. Distinct expressions (by `expr_family_key`)")
    L.append("")
    seen = {}
    for r in rows:
        seen.setdefault((r["source"], r.get("expr_family_key") or r["expr"]), r)
    drows = list(seen.values())
    dgroups = _groups(drows)
    L += _count_table(dgroups, LEVELS, lambda r, k: r["level"] == k)
    L.append("")
    if by_field:
        L.append(f"## 9. Levels by `{by_field}`")
        L.append("")
        bg = collections.defaultdict(list)
        for r in rows:
            bg[r.get(by_field) or "?"].append(r)
        lines = []
        for k in sorted(bg, key=lambda x: -len(bg[x])):
            rs = bg[k]
            c = collections.Counter(r["level"] for r in rs)
            lines.append([k, len(rs)] + [c.get(lv, 0) for lv in LEVELS] +
                         [pct(c.get("L3", 0), len(rs))])
        L += _table([by_field, "n"] + list(LEVELS) + ["L3 %"], lines)
        L.append("")
    L += formal_v2_section(rows)
    if meta.get("note"):
        L.append("## Notes")
        L.append("")
        L.append(meta["note"])
        L.append("")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(L) + "\n")


def formal_v2_section(rows):
    """Formal model v2 (rq2_theory/FORMAL_MODEL.md) accounting; separate from the v0 counts above."""
    groups = _groups(rows)
    L = ["## 10. Formal model v2 accounting (T2 view = `level` since v1.2)", ""]
    L.append("Manifestation names: `L3a` ≡ **M-persist**, `L3b` ≡ **M-vanish** (field `manifestation`; "
             "`H3-fallback` adds M-fallback). Old names are kept everywhere.")
    L.append("")
    L += _count_table(groups, ["M-persist", "M-vanish", "M-persist+M-vanish"],
                      lambda r, k: r["level"] == "L3" and r.get("manifestation") == k, "manifestation")
    L.append("")
    L.append("**Heuristic bucket:** rules whose v0 heuristic classification depends on a NAME-INFERRED recording "
             "rule (definition unknown; level-prefix assumption, scope `unresolved`/`cycle`). Since v1.2 (D62) "
             "their `level` is `unsupported`; the counts use `best_effort_level`.")
    L.append("")
    L += _count_table(groups, ["L3 (heuristic, best effort)", "any level (heuristic)"],
                      lambda r, k: r.get("name_inferred_recording") and
                      (r.get("best_effort_level", r["level"]) == "L3" or k.startswith("any")),
                      "bucket")
    L.append("")
    rows_t2 = []
    for g, rs in groups.items():
        out_f = [r for r in rs if r.get("name_inferred_recording") or r.get("value_templated_labels")]
        l3 = sum(1 for r in rs if r["level"] == "L3" and r not in out_f)
        uns = sum(1 for r in rs if r["level"] == "unsupported" or r in out_f)
        rows_t2.append([g, len(rs), f"{l3} ({pct(l3, len(rs))})", f"{uns} ({pct(uns, len(rs))})"])
    L.append("T2 view of the same rules (heuristic and data-templated rules counted once, as unsupported; "
             "identical to `level` since v1.2):")
    L.append("")
    L += _table(["population", "n", "L3 inside F", "unsupported for T2"], rows_t2)
    L.append("")
    L.append("**Data-templated rule labels** (`$value`, `.Value` or a `query` call inside the rule's `labels:`; "
             "out of scope under S-key, because the alert key then depends on data; `unsupported` since v1.2):")
    L.append("")
    L += _count_table(groups, ["data-templated labels", "… and L3 (best effort)"],
                      lambda r, k: r.get("value_templated_labels") and
                      (r.get("best_effort_level", r["level"]) == "L3" or k.startswith("data")),
                      "count")
    L.append("")
    return L


def _one(s, n):
    s = " ".join(str(s).split())
    s = s.replace("|", "\\|")
    return s if len(s) <= n else s[: n - 1] + "…"


def write_agreement(rows, labels, judgements, path):
    by_id = {r["rule_id"]: r for r in rows}
    cols = list(LEVELS)
    hand_levels = ["L3", "L2-only", "deletion-safe", "absence-firing"]
    cm = collections.Counter()
    dis, cls_diff = [], []
    missing = []
    for lab in labels:
        r = by_id.get(lab["rule_id"])
        if r is None:
            missing.append(lab["rule_id"])
            continue
        h = HAND_MAP[lab["label"]]
        cm[(h, r["level"])] += 1
        if h != r["level"]:
            dis.append((lab, r))
        elif h == "L3":
            hand_cls = {"L3-H3": ["H3"], "L3-H2": ["H2"]}.get(lab["label"], [])
            if hand_cls and r["classes"] != hand_cls:
                cls_diff.append((lab, r))
    n = sum(cm.values())
    agree = sum(v for (h, c), v in cm.items() if h == c)
    L = ["# Agreement of checker v0 with the 50 early hand labels (G2-early sample)", ""]
    L.append("- Hand labels: `corpus/pilot/g2_early_labels.json` (single coder, not yet checked by "
             "the author). Mapping: `L3-H3`→`L3`, `L2`→`L2-only`, `L2-safe-min`→`deletion-safe`, "
             "`ABSENCE`→`absence-firing`.")
    L.append("- Checker: `results/pilot_checker.jsonl`. Judgements on disagreements are written by hand in "
             "`results/agreement_judgements.json` and copied here verbatim; the checker was not tuned to these labels.")
    L.append("")
    L.append(f"**Agreement on level: {agree}/{n}** ({pct(agree, n)}).")
    if missing:
        L.append(f"Labels without a checker row: {missing}.")
    L.append("")
    L.append("## Confusion matrix (rows = hand label, columns = checker level)")
    L.append("")
    lines = []
    for h in hand_levels:
        lines.append([f"**{h}**"] + [cm.get((h, c), 0) for c in cols] + [sum(cm.get((h, c), 0) for c in cols)])
    lines.append(["total"] + [sum(cm.get((h, c), 0) for h in hand_levels) for c in cols] + [n])
    L += _table(["hand \\ checker"] + cols + ["total"], lines)
    L.append("")
    L.append(f"## Disagreements on level ({len(dis)})")
    L.append("")
    for lab, r in dis:
        j = judgements.get(lab["rule_id"], {})
        L.append(f"### #{lab['n']} {lab['alert']} ({lab['src']}, `{lab['rule_id']}`): hand `{lab['label']}` vs "
                 f"checker `{r['level']}`" + (f" / `{r['l3_subtype']}`" if r.get("l3_subtype") else ""))
        L.append("")
        L.append(f"- **Expr:** `{_one(r['expr'], 600)}`")
        L.append(f"- **Checker classes:** {r['classes'] or '–'}; comparator `{r['comparator']}`")
        L.append(f"- **Checker direction_path:** {r['direction_path']}")
        L.append(f"- **Hand rationale:** {lab['rationale']}")
        L.append(f"- **Who is right:** {j.get('verdict', 'NOT YET JUDGED')}")
        L.append(f"- **Why:** {j.get('why', '–')}")
        L.append("")
    L.append(f"## Same level, different class (informational; {len(cls_diff)})")
    L.append("")
    if not cls_diff:
        L.append("none")
    for lab, r in cls_diff:
        j = judgements.get(lab["rule_id"], {})
        L.append(f"- #{lab['n']} {lab['alert']}: hand `{lab['label']}`, checker classes {r['classes']} "
                 f"(`{r.get('l3_subtype')}`). Path: {r['direction_path']} Judgement: {j.get('why', '–')}")
    L.append("")
    L.append("## L3 subtype of sample rules the checker classifies L3 (informational)")
    L.append("")
    for lab in labels:
        r = by_id.get(lab["rule_id"])
        if r and r["level"] == "L3":
            L.append(f"- #{lab['n']} {lab['alert']}: `{r.get('l3_subtype')}`, classes {r['classes']}, "
                     f"fallback_masks_L1={r.get('fallback_masks_L1')}")
    L.append("")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(L) + "\n")
    return agree, n, dis


def read_jsonl(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]
