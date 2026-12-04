"""Write corpus/COMBINED_INDEX.md for the 3-source union (pilot -> pilot_mixins -> github) and
github/combined_union.jsonl (per-rule membership). Union keeps the first occurrence of each lineage_key in
that order (pilot wins, then mixins, then github). Reads the three corpora; modifies none of them.

Usage: python -B scripts/combined_index3.py
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import collections  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import CORPUS_DIR, GH_DIR, MIXINS_DIR, PILOT_DIR, common  # noqa: E402

CORPORA = [("pilot", PILOT_DIR), ("pilot_mixins", MIXINS_DIR), ("github", GH_DIR)]
SOURCES = ["kube-prometheus", "awesome-prometheus-alerts", "monitoring-mixins-site", "github"]
SCREENS = [("h3_survivorship", "H3 survivorship candidates (strict)"),
           ("h3_loose_any_collapse_agg_in_threshold_cmp", "H3 loose"),
           ("h2a_count_presence_gate", "H2a count()/presence gates"),
           ("h2b_activity_gate", "H2b activity gates (rate>0 / min-volume)"),
           ("h2_gate", "H2 any gate (H2a ∪ H2b)"),
           ("absence", "Absence rules (absent() / up==0 / offset-unless)"),
           ("aux_positivity_guard", "Aux: positivity guard (`and X > 0`)")]


def manifest_status(d: Path) -> str:
    m = d / "MANIFEST.sha256"
    if not m.exists():
        return "MANIFEST.sha256 not written yet"
    listed = bad = 0
    names = set()
    for line in m.read_text(encoding="utf-8").splitlines():
        h, rel = line.split("  ", 1)
        names.add(rel)
        listed += 1
        p = d / rel
        if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest() != h:
            bad += 1
    extra = sorted(p.relative_to(d).as_posix() for p in d.rglob("*")
                   if p.is_file() and p.name != "MANIFEST.sha256" and "__pycache__" not in p.parts
                   and p.relative_to(d).as_posix() not in names)
    s = f"{listed - bad}/{listed} listed files unchanged"
    if extra:
        s += f"; {len(extra)} unlisted file(s) present (not part of the frozen set): " + ", ".join(f"`{e}`" for e in extra[:6])
    return s


def pct(a, b):
    return round(100.0 * a / b, 1) if b else 0.0


def main():
    rows, screens, fails, srcinfo = [], {}, {}, {}
    for name, d in CORPORA:
        for r in common.read_jsonl(d / "rules.jsonl"):
            rows.append((name, r))
        for s in common.read_jsonl(d / "rule_screen.jsonl"):
            screens[s["rule_id"]] = s
        cov = json.loads((d / "coverage.json").read_text(encoding="utf-8"))
        fails[name] = (cov["n_parse_failures"], cov["n_alerting_rules"], len(cov["recording_rules"]["parse_failures"]),
                       cov["recording_rules"]["n"])
        src = json.loads((d / "sources.json").read_text(encoding="utf-8"))
        if name == "github":
            srcinfo[name] = (f"{src['n_retained_repos']} repositories / {src['n_retained_files']} files via code search "
                             "(see `github/SAMPLING_FRAME.md`)")
        else:
            srcinfo[name] = "; ".join(f"{s['source_key']}: `{s['repo']}` @ `{s['commit_sha'][:12]}`" for s in src["sources"])
    first, union = {}, []
    for name, r in rows:
        k = r["lineage_key"]
        kept = k not in first
        if kept:
            first[k] = (r["rule_id"], name)
        union.append({"rule_id": r["rule_id"], "corpus": name, "source_key": r["source_key"],
                      "repo": r.get("repo") or r.get("source_repo"), "alert_name": r["alert_name"],
                      "lineage_key": k, "expr_family_key": r["expr_family_key"], "kept_in_union": kept,
                      "duplicate_of": None if kept else first[k][0], "duplicate_of_corpus": None if kept else first[k][1]})
    common.write_jsonl(GH_DIR / "combined_union.jsonl", union)
    kept = [u for u in union if u["kept_in_union"]]
    fam_first = {}
    for u in union:
        fam_first.setdefault(u["expr_family_key"], u["rule_id"])
    fam_ids = set(fam_first.values())
    N, U, F = len(union), len(kept), len(fam_ids)
    by_all = collections.Counter(u["source_key"] for u in union)
    by_kept = collections.Counter(u["source_key"] for u in kept)
    by_fam = collections.Counter(u["source_key"] for u in union if u["rule_id"] in fam_ids)
    corpus_of = {"kube-prometheus": "pilot", "awesome-prometheus-alerts": "pilot", "monitoring-mixins-site": "pilot_mixins",
                 "github": "github"}

    def sc(ids, key, field="screen"):
        return sum(1 for i in ids if screens[i].get(field) and screens[i][field].get(key))

    kept_ids = [u["rule_id"] for u in kept]
    all_ids = [u["rule_id"] for u in union]
    fam_list = [u["rule_id"] for u in union if u["rule_id"] in fam_ids]
    screened_U = sum(1 for i in kept_ids if screens[i].get("screen"))
    drops = collections.Counter((u["corpus"], u["duplicate_of_corpus"]) for u in union if not u["kept_in_union"])

    L = ["# Combined index: pilot + pilot_mixins + github (public Prometheus alerting rules)\n"]
    L.append("Generated by `github/scripts/combined_index3.py` (supersedes the 2-source index written by "
             "`pilot_mixins/scripts/combined_index.py`; that corpus' `combined_union.jsonl` remains its frozen 2-source record). "
             "All corpora use the same keys and heuristic screens (pilot scripts imported unchanged). "
             "Union = walk `pilot/rules.jsonl`, then `pilot_mixins/rules.jsonl`, then `github/rules.jsonl` in file order and keep the "
             "first occurrence of each `lineage_key` (pilot wins, then mixins, then github). Per-rule membership: "
             "`github/combined_union.jsonl`.\n")
    L.append("## Inputs\n")
    L.append("| corpus | sources | freeze check |\n|---|---|---|")
    for name, d in CORPORA:
        L.append(f"| `{name}` | {srcinfo[name]} | {manifest_status(d)} |")
    L.append("")
    L.append("## Totals\n")
    L.append("| quantity | value |\n|---|---:|")
    for name, _ in CORPORA:
        L.append(f"| alerting rules, {name} | {sum(1 for u in union if u['corpus'] == name)} |")
    L.append(f"| alerting rules, total | {N} |")
    L.append(f"| distinct lineage_key across all three (= deduplicated union) | {U} |")
    L.append(f"| distinct expr_family_key across all three | {F} |")
    L.append(f"| distinct alert_name across all three | {len({u['alert_name'] for u in union})} |")
    L.append(f"| lineage duplicates removed | {N - U} (" + "; ".join(
        f"{a} dup of {b}: {v}" for (a, b), v in sorted(drops.items())) + ") |")
    rec = sum(len(common.read_jsonl(d / "recording_rules.jsonl")) for _, d in CORPORA)
    L.append(f"| recording rules (all three) | {rec} |")
    L.append("| parse failures (promql-parser; alerting / recording) | " + "; ".join(
        f"{k}: {a}/{b}, {c}/{d}" for k, (a, b, c, d) in fails.items()) + " |")
    L.append("")
    L.append("## Per-source share\n")
    L.append("| source | corpus | all rules | % | in lineage-dedup union | % | in family-dedup set | % |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for s in SOURCES:
        L.append(f"| {s} | {corpus_of[s]} | {by_all[s]} | {pct(by_all[s], N)} | {by_kept[s]} | {pct(by_kept[s], U)} | "
                 f"{by_fam[s]} | {pct(by_fam[s], F)} |")
    L.append(f"| **total** | | {N} | 100 | {U} | 100 | {F} | 100 |")
    L.append("")
    L.append("## Heuristic screen counts on the deduplicated union\n")
    L.append("Screens as defined in `pilot/quick_structure.md` (heuristic planning screens, not labels). `raw` = as written; "
             "`expanded` = naive recording-rule substitution (pilot/mixins: within corpus; github: within repository). "
             f"Rules whose expr does not parse are not screened ({U - screened_U} of the {U} union rules). "
             "Percentages are of the column's rule count. Classes overlap.\n")
    L.append(f"| screen | union raw (n={U}) | % | expanded | % | family-dedup raw (n={F}) | % | all rules raw (n={N}) | % |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key, label in SCREENS:
        a, b, c, e = sc(kept_ids, key), sc(kept_ids, key, "screen_expanded"), sc(fam_list, key), sc(all_ids, key)
        L.append(f"| {label} | {a} | {pct(a, U)} | {b} | {pct(b, U)} | {c} | {pct(c, F)} | {e} | {pct(e, N)} |")
    L.append("")
    L.append("### By source within the deduplicated union (raw)\n")
    L.append("| screen | " + " | ".join(f"{s} (n={by_kept[s]})" for s in SOURCES) + " |")
    L.append("|---|" + "---:|" * len(SOURCES))
    for key, label in SCREENS:
        L.append(f"| {label} | " + " | ".join(
            f"{sc([u['rule_id'] for u in kept if u['source_key'] == s], key)} ({pct(sc([u['rule_id'] for u in kept if u['source_key'] == s], key), by_kept[s])}%)"
            for s in SOURCES) + " |")
    L.append("")
    pc = collections.Counter(screens[i]["screen"]["primary_class"] for i in kept_ids if screens[i].get("screen"))
    L.append("Primary (exclusive) class on the union, raw (screened rules only): " + ", ".join(
        f"{c} {pc.get(c, 0)} ({pct(pc.get(c, 0), screened_U)}%)" for c in ["absence", "H2_gate", "H3_survivorship", "neither"]) + ".\n")
    L.append("## Caveats\n")
    L.append("- The GitHub sample is a code-search sample (best-match head samples in saturated size bins, ≤ 10 files per repo); "
             "see `github/SAMPLING_FRAME.md` and `github/README.md` (deviations, exclusions).")
    L.append("- Lineage dedup is textual (whitespace-normalised); trivial edits (renames, threshold changes, label order) create new keys. "
             "GitHub rules flagged `dialect_hint = logql_suspected` (Loki) are included in totals but rarely parse as PromQL.")
    L.append("- `github/raw/` is not for redistribution; release `rules.jsonl` (expressions + metadata + URLs) only.")
    (CORPUS_DIR / "COMBINED_INDEX.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"total={N} union={U} families={F}")
    for key, label in SCREENS:
        print(f"  {key}: union raw {sc(kept_ids, key)} expanded {sc(kept_ids, key, 'screen_expanded')}")


if __name__ == "__main__":
    main()
