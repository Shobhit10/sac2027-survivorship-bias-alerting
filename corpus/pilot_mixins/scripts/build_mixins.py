"""Build rules.jsonl / recording_rules.jsonl / dedup_report.md / pilot_overlap.jsonl
for the monitoring-mixins addition, reusing the pilot's build logic unchanged.

Usage: python -B scripts/build_mixins.py [--out DIR]
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse  # noqa: E402
import collections  # noqa: E402
import json  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import MIXINS_DIR, PILOT_DIR, build_corpus, common  # noqa: E402

md_escape = build_corpus.md_escape


def with_mixin(rec: dict) -> dict:
    """Insert `mixin` (the site's asset directory) after file_path. origin_mixin keeps the
    pilot's naming (kube-prometheus-shipped mixins map to the pilot names); the only wrapper
    adjustment is not appending a second '-mixin' when the directory already ends with it."""
    mixin = rec["file_path"].split("/")[1]
    out = {}
    for k, v in rec.items():
        out[k] = v
        if k == "file_path":
            out["mixin"] = mixin
    if mixin.endswith("-mixin") and out.get("origin_mixin") == mixin + "-mixin":
        out["origin_mixin"] = mixin
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(MIXINS_DIR))
    ap.add_argument("--pilot", default=str(PILOT_DIR))
    args = ap.parse_args()
    out, pilot = Path(args.out), Path(args.pilot)
    sources = json.loads((out / "sources.json").read_text(encoding="utf-8"))
    alerts, records, warnings = [], [], []
    for entry in sources["sources"]:
        build_corpus.build_prom_style(entry, out / entry["raw_dir"], alerts, records, warnings)
    alerts = [with_mixin(a) for a in alerts]
    records = [with_mixin(r) for r in records]
    ids = collections.Counter(a["rule_id"] for a in alerts + records)
    if any(v > 1 for v in ids.values()):
        raise SystemExit("rule_id collision")
    pilot_rules = common.read_jsonl(pilot / "rules.jsonl")
    pilot_ids = {r["rule_id"] for r in pilot_rules}
    if ids.keys() & pilot_ids:
        raise SystemExit("rule_id collision with pilot")
    common.write_jsonl(out / "rules.jsonl", alerts)
    common.write_jsonl(out / "recording_rules.jsonl", records)
    empty = [w.split(":", 2)[1] for w in warnings if w.endswith("empty YAML document")]
    other = [w for w in warnings if not w.endswith("empty YAML document")]
    (out / "build_log.json").write_text(json.dumps({
        "n_alerting_rules": len(alerts), "n_recording_rules": len(records),
        "empty_yaml_files": empty, "other_warnings": other}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    overlap = write_dedup(out, sources, alerts, records, pilot_rules, empty)
    common.write_jsonl(out / "pilot_overlap.jsonl", overlap)
    print(f"alerts={len(alerts)} records={len(records)} empty_files={len(empty)} other_warnings={len(other)}")


def write_dedup(out, sources, alerts, records, pilot_rules, empty):
    mixins_meta = {m["mixin"]: m for m in sources["mixins"]}
    entry = sources["sources"][0]
    ships = entry["mixins_already_covered_by_source1"]
    p_lin, p_fam, p_name = collections.defaultdict(list), collections.defaultdict(list), collections.defaultdict(list)
    for r in pilot_rules:
        p_lin[r["lineage_key"]].append(r)
        p_fam[r["expr_family_key"]].append(r)
        p_name[r["alert_name"]].append(r)
    rows = []
    for a in alerts:
        lin = p_lin.get(a["lineage_key"], [])
        fam = p_fam.get(a["expr_family_key"], [])
        nam = p_name.get(a["alert_name"], [])
        match = "lineage" if lin else ("family" if fam else ("name_only" if nam else "new"))
        rows.append({"rule_id": a["rule_id"], "mixin": a["mixin"], "alert_name": a["alert_name"],
                     "lineage_in_pilot": bool(lin), "family_in_pilot": bool(fam), "name_in_pilot": bool(nam),
                     "match": match,
                     "pilot_lineage_matches": [f"{r['source_key']}:{r['rule_id']}" for r in lin],
                     "pilot_family_matches": [f"{r['source_key']}:{r['rule_id']}:{r['alert_name']}" for r in fam],
                     "kube_prometheus_ships_mixin": ships.get(a["mixin"])})
    N = len(alerts)
    mc = collections.Counter(r["match"] for r in rows)
    lin_by_src = collections.Counter(p.split(":")[0] for r in rows for p in r["pilot_lineage_matches"][:1])
    fam_any = sum(1 for r in rows if r["family_in_pilot"])
    matched_pilot = {p.split(":")[1] for r in rows for p in r["pilot_lineage_matches"]}
    by_mixin = collections.defaultdict(list)
    for a, r in zip(alerts, rows):
        by_mixin[a["mixin"]].append((a, r))
    rec_by_mixin = collections.Counter(r["mixin"] for r in records)
    lin_all = collections.defaultdict(list)
    fam_all = collections.defaultdict(list)
    for a in alerts:
        lin_all[a["lineage_key"]].append(a)
        fam_all[a["expr_family_key"]].append(a)

    L = ["# Deduplication report — pilot_mixins (monitoring-mixins/website rendered alerts)\n"]
    L.append(f"Source: `{entry['repo']}` @ `{entry['commit_sha']}` (same SHA the pilot evaluated: "
             f"{entry['same_sha_as_pilot_evaluation']}). Keys are computed with the pilot's unchanged code "
             "(`lineage_key = sha1(ws_norm(expr) + '\\n' + canonical_for + '\\n' + alert_name)`, "
             "`expr_family_key = sha1(ws_norm(expr))`; see corpus/pilot/README.md).\n")
    L.append("## Totals\n")
    L.append("| quantity | value |\n|---|---:|")
    L.append(f"| mixins on the site | {len(sources['mixins'])} |")
    L.append(f"| mixins with ≥1 alerting rule | {len(by_mixin)} |")
    L.append(f"| alerting rules | {N} |")
    L.append(f"| distinct lineage_key | {len(lin_all)} |")
    L.append(f"| distinct expr_family_key | {len(fam_all)} |")
    L.append(f"| distinct alert_name | {len({a['alert_name'] for a in alerts})} |")
    L.append(f"| recording rules | {len(records)} ({len({r['record'] for r in records})} distinct names) |")
    L.append(f"| empty YAML documents among the fetched files | {len(empty)} |")
    L.append("")
    L.append("## Overlap with the frozen pilot (`corpus/pilot/rules.jsonl`, 1301 rules)\n")
    L.append("Each pilot_mixins rule is assigned the strongest match: `lineage` (same lineage_key in the pilot) > "
             "`family` (same expr_family_key only) > `name_only` (same alert_name, different expr) > `new`.\n")
    L.append("| match | rules | % |\n|---|---:|---:|")
    for k in ["lineage", "family", "name_only", "new"]:
        L.append(f"| {k} | {mc.get(k, 0)} | {round(100 * mc.get(k, 0) / N, 1)} |")
    L.append("")
    L.append(f"- Rules whose lineage_key exists in the pilot: **{mc.get('lineage', 0)}** "
             f"(pilot source of the match: " + ", ".join(f"{k} {v}" for k, v in sorted(lin_by_src.items())) + f"); "
             f"they match {len(matched_pilot)} distinct pilot rules.")
    L.append(f"- Rules whose expr_family_key exists in the pilot (incl. lineage matches): **{fam_any}**.")
    L.append(f"- Rules new w.r.t. the pilot by lineage_key: **{N - mc.get('lineage', 0)}**; by expr_family_key: **{N - fam_any}**.\n")

    L.append("## Mixins that kube-prometheus already ships\n")
    L.append("Rendered by the site from upstream HEAD, whereas kube-prometheus vendors pinned versions and sets its own "
             "selectors (e.g. `job=\"node-exporter\"`), so many shipped rules differ textually.\n")
    L.append("| site mixin | pilot origin_mixin | alerting rules | lineage | family-only | name-only | new | pilot KP rules of that mixin | KP alert names absent from site mixin |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for m, kp_origin in sorted(ships.items()):
        pairs = by_mixin.get(m, [])
        c = collections.Counter(r["match"] for _, r in pairs)
        kp_rules = [r for r in pilot_rules if r["source_key"] == "kube-prometheus" and r["origin_mixin"] == kp_origin]
        site_names = {a["alert_name"] for a, _ in pairs}
        L.append(f"| {m} | {kp_origin} | {len(pairs)} | {c.get('lineage', 0)} | {c.get('family', 0)} | {c.get('name_only', 0)} | "
                 f"{c.get('new', 0)} | {len(kp_rules)} | {sum(1 for r in kp_rules if r['alert_name'] not in site_names)} |")
    L.append("")

    L.append("## Per-mixin summary (all mixins)\n")
    L.append("| mixin | upstream (subdir) | alerts | recording | lineage in pilot | family in pilot | KP ships |")
    L.append("|---|---|---:|---:|---:|---:|---|")
    for m in sorted(mixins_meta):
        meta = mixins_meta[m]
        pairs = by_mixin.get(m, [])
        up = (meta.get("upstream_source") or "").replace("https://github.com/", "")
        sub = meta.get("upstream_subdir") or ""
        L.append(f"| {m} | {up}{' (' + sub + ')' if sub else ''} | {len(pairs)} | {rec_by_mixin.get(m, 0)} | "
                 f"{sum(1 for _, r in pairs if r['lineage_in_pilot'])} | {sum(1 for _, r in pairs if r['family_in_pilot'])} | "
                 f"{ships.get(m, '')} |")
    L.append("")

    L.append("## Marked rules: lineage_key or expr_family_key already in the pilot\n")
    L.append("| rule_id | mixin | alert_name | match | pilot rule(s) |\n|---|---|---|---|---|")
    for a, r in sorted(((a, r) for a, r in zip(alerts, rows) if r["match"] in ("lineage", "family")),
                       key=lambda x: (x[0]["mixin"], x[0]["alert_name"], x[0]["rule_id"])):
        pil = r["pilot_lineage_matches"] if r["match"] == "lineage" else r["pilot_family_matches"]
        L.append(f"| {a['rule_id']} | {a['mixin']} | {a['alert_name']} | {r['match']} | {'; '.join(pil)} |")
    L.append("")

    L.append("## Duplicates within pilot_mixins\n")
    wl = {k: v for k, v in lin_all.items() if len(v) > 1}
    wf = {k: v for k, v in fam_all.items() if len(v) > 1 and len({a['lineage_key'] for a in v}) > 1}
    L.append(f"- lineage_key groups with >1 rule: {len(wl)} (covering {sum(len(v) for v in wl.values())} rules)")
    L.append(f"- expr_family_key groups with >1 rule and differing name/`for`: {len(wf)} "
             f"(covering {sum(len(v) for v in wf.values())} rules)\n")
    if wl:
        L.append("| alert_name | n | mixins (rule_id) |\n|---|---:|---|")
        for v in sorted(wl.values(), key=lambda v: (-len(v), v[0]["alert_name"])):
            L.append(f"| {v[0]['alert_name']} | {len(v)} | " + "; ".join(f"{a['mixin']} ({a['rule_id']})" for a in v) + " |")
        L.append("")
    if wf:
        L.append("| n | expr (ws-normalised, truncated) | mixin: alert_name |\n|---:|---|---|")
        for v in sorted(wf.values(), key=lambda v: (-len(v), v[0]["alert_name"])):
            L.append(f"| {len(v)} | `{md_escape(common.normalize_ws(v[0]['expr']))[:110]}` | "
                     + "; ".join(f"{a['mixin']}: {a['alert_name']}" for a in v) + " |")
        L.append("")
    L.append("Machine-readable per-rule marks: `pilot_overlap.jsonl`.")
    (out / "dedup_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return rows


if __name__ == "__main__":
    main()
