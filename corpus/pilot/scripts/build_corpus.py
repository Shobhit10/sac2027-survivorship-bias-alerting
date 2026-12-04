"""Build rules.jsonl, recording_rules.jsonl and dedup_report.md from raw/.

Usage:
    python scripts/build_corpus.py [--out DIR]

Reads sources.json (written by fetch_sources.py) and the raw files it lists.
Never modifies raw/.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (PILOT_DIR, canonical_for, duration_seconds, expr_family_key,  # noqa: E402
                    lineage_key, normalize_ws, sha1_hex, write_jsonl)

ANN_MAX = 500

KP_FILE_TO_MIXIN = {
    "alertmanager-prometheusRule.yaml": "alertmanager-mixin",
    "grafana-prometheusRule.yaml": "grafana-mixin",
    "kubePrometheus-prometheusRule.yaml": "kube-prometheus (own jsonnet rules)",
    "kubeStateMetrics-prometheusRule.yaml": "kube-state-metrics-mixin",
    "kubernetesControlPlane-prometheusRule.yaml": "kubernetes-mixin",
    "nodeExporter-prometheusRule.yaml": "node-mixin",
    "prometheus-prometheusRule.yaml": "prometheus-mixin",
    "prometheusOperator-prometheusRule.yaml": "prometheus-operator-mixin",
}
MIXINS_SITE_TO_MIXIN = {
    "alertmanager": "alertmanager-mixin", "grafana": "grafana-mixin",
    "kube-state-metrics": "kube-state-metrics-mixin", "kubernetes": "kubernetes-mixin",
    "node-exporter": "node-mixin", "prometheus": "prometheus-mixin",
    "prometheus-operator": "prometheus-operator-mixin",
}

KNOWN_GROUP_KEYS = {"name", "rules", "interval", "limit", "query_offset", "partial_response_strategy", "labels"}
KNOWN_RULE_KEYS = {"alert", "record", "expr", "for", "keep_firing_for", "labels", "annotations"}


def as_str_dict(d) -> dict:
    return {str(k): ("" if v is None else str(v)) for k, v in (d or {}).items()}


def trunc_annotations(ann: dict):
    out, truncated = {}, []
    for k, v in ann.items():
        if len(v) > ANN_MAX:
            out[k] = v[:ANN_MAX]
            truncated.append(k)
        else:
            out[k] = v
    return out, truncated


def make_rule_id(*parts) -> str:
    return "r" + sha1_hex("|".join(str(p) for p in parts))[:15]


def liquid_camel(text: str, sep: str | None = None) -> str:
    """Liquid `split | capitalize | remove: ' '` as used in dist/template.yml.
    Ruby String#split(' ') is awk-style (== Python str.split()); capitalize
    upper-cases the first char and lower-cases the rest (== str.capitalize)."""
    words = text.split() if sep is None else text.split(sep)
    return "".join(w.capitalize() for w in words if w != "")


def parse_prom_rule_file(doc, *, kind: str):
    """Yield (group_index, group, rule_index, rule) from a PrometheusRule CR or a plain rule file."""
    groups = doc["spec"]["groups"] if kind == "PrometheusRule" else doc.get("groups", [])
    for gi, g in enumerate(groups or []):
        for ri, r in enumerate(g.get("rules") or []):
            yield gi, g, ri, r


def build_prom_style(entry, raw_dir: Path, alerts, records, warnings):
    repo, sha, key = entry["repo"], entry["commit_sha"], entry["source_key"]
    for fpath in entry["paths"]:
        text = (raw_dir / fpath).read_text(encoding="utf-8")
        doc = yaml.safe_load(text)
        if not doc:
            warnings.append(f"{key}:{fpath}: empty YAML document")
            continue
        kind = "PrometheusRule" if isinstance(doc, dict) and doc.get("kind") == "PrometheusRule" else "plain"
        if key == "kube-prometheus":
            origin = KP_FILE_TO_MIXIN.get(Path(fpath).name, "unknown")
        else:
            mixin_dir = fpath.split("/")[1]
            origin = MIXINS_SITE_TO_MIXIN.get(mixin_dir, mixin_dir + "-mixin")
        for gi, g, ri, r in parse_prom_rule_file(doc, kind=kind):
            gname = g.get("name")
            extra_g = set(g) - KNOWN_GROUP_KEYS
            extra_r = set(r) - KNOWN_RULE_KEYS
            if extra_g:
                warnings.append(f"{key}:{fpath}:{gname}: unknown group keys {sorted(extra_g)}")
            if extra_r:
                warnings.append(f"{key}:{fpath}:{gname}:{ri}: unknown rule keys {sorted(extra_r)}")
            common_fields = {
                "source_key": key, "source_repo": repo, "commit_sha": sha, "file_path": fpath,
                "source_url": f"https://github.com/{repo}/blob/{sha}/{fpath}",
                "group_name": gname, "group_index": gi, "rule_index": ri,
                "group_interval": g.get("interval"),
            }
            if "alert" in r:
                name = str(r["alert"])
                expr = r["expr"] if isinstance(r["expr"], str) else str(r["expr"])
                ann, trunc = trunc_annotations(as_str_dict(r.get("annotations")))
                rec = {"rule_id": make_rule_id(repo, sha, fpath, gname, gi, ri, name), **common_fields,
                       "alert_name": name, "expr": expr,
                       "for": None if r.get("for") is None else str(r.get("for")),
                       "for_seconds": duration_seconds(r.get("for")) if r.get("for") is not None else 0.0,
                       "keep_firing_for": None if r.get("keep_firing_for") is None else str(r.get("keep_firing_for")),
                       "labels": as_str_dict(r.get("labels")), "annotations": ann,
                       "annotations_truncated": trunc,
                       "origin_mixin": origin, "origin_component": gname,
                       "lineage_key": lineage_key(expr, r.get("for"), name),
                       "expr_family_key": expr_family_key(expr)}
                if g.get("limit") is not None or g.get("query_offset") is not None:
                    rec["group_limit"] = g.get("limit")
                    rec["group_query_offset"] = g.get("query_offset")
                alerts.append(rec)
            elif "record" in r:
                name = str(r["record"])
                records.append({"rule_id": make_rule_id(repo, sha, fpath, gname, gi, ri, "record", name),
                                **common_fields, "record": name, "expr": r["expr"],
                                "labels": as_str_dict(r.get("labels")), "origin_mixin": origin,
                                "expr_family_key": expr_family_key(r["expr"])})
            else:
                warnings.append(f"{key}:{fpath}:{gname}:{ri}: rule without alert/record")


def build_awesome(entry, raw_dir: Path, alerts, warnings, verification):
    repo, sha, key = entry["repo"], entry["commit_sha"], entry["source_key"]
    fpath = "_data/rules.yml"
    data = yaml.safe_load((raw_dir / fpath).read_text(encoding="utf-8"))
    aux_dir = raw_dir / "_aux"
    n_checked = 0
    mism = collections.Counter()
    mism_examples = collections.defaultdict(list)
    missing_dist = []
    for g in data["groups"]:
        for s in g["services"]:
            service_dir = "-".join(s["name"].lower().split(" "))
            for e in s.get("exporters") or []:
                slug = e["slug"]
                rendered_group = liquid_camel(slug, "-").replace(" ", "").replace("-", "")
                gname = f"{g['name']} / {s['name']} / {slug}"
                dist_path = f"dist/rules/{service_dir}/{slug}.yml"
                dist_rules = None
                dp = aux_dir / dist_path
                if dp.exists():
                    dd = yaml.safe_load(dp.read_text(encoding="utf-8"))
                    dist_rules = [r for grp in (dd or {}).get("groups", []) for r in grp.get("rules") or []]
                else:
                    missing_dist.append(dist_path)
                for ri, r in enumerate(e.get("rules") or []):
                    display = str(r["name"])
                    name = liquid_camel(display)
                    expr = str(r["query"])
                    for_src = r.get("for")
                    for_val = str(for_src) if for_src else "0m"
                    summary = str(r["summary"]) if r.get("summary") else f"{display} (instance {{{{ $labels.instance }}}})"
                    desc = str(r.get("description", "")) + "\n  VALUE = {{ $value }}\n  LABELS = {{ $labels }}"
                    labels = {"severity": str(r.get("severity"))}
                    ann, trunc = trunc_annotations({"summary": summary, "description": desc})
                    comments = r.get("comments")
                    rec = {"rule_id": make_rule_id(repo, sha, fpath, gname, ri, name),
                           "source_key": key, "source_repo": repo, "commit_sha": sha, "file_path": fpath,
                           "source_url": f"https://github.com/{repo}/blob/{sha}/{fpath}",
                           "group_name": gname, "group_index": None, "rule_index": ri, "group_interval": None,
                           "alert_name": name, "expr": expr, "for": for_val,
                           "for_seconds": duration_seconds(for_val),
                           "keep_firing_for": None, "labels": labels, "annotations": ann,
                           "annotations_truncated": trunc,
                           "origin_mixin": None, "origin_component": f"{s['name']}/{slug}",
                           "lineage_key": lineage_key(expr, for_val, name),
                           "expr_family_key": expr_family_key(expr),
                           "source_display_name": display,
                           "source_for": None if for_src is None else str(for_src),
                           "for_defaulted_by_template": not bool(for_src),
                           "source_comments": None if not comments else str(comments)[:ANN_MAX],
                           "awesome_group": g["name"], "awesome_service": s["name"],
                           "awesome_exporter_slug": slug, "awesome_dist_path": dist_path,
                           "awesome_rendered_group_name": rendered_group}
                    alerts.append(rec)
                    # verify our rendering against the repo's own committed rendering
                    if dist_rules is not None:
                        n_checked += 1
                        if ri >= len(dist_rules):
                            mism["missing_in_dist"] += 1
                            continue
                        d = dist_rules[ri]
                        checks = {
                            "alert_name": (name, str(d.get("alert"))),
                            "expr": (expr, str(d.get("expr"))),
                            "for": (for_val, str(d.get("for"))),
                            "labels": (labels, as_str_dict(d.get("labels"))),
                            "summary": (summary, str((d.get("annotations") or {}).get("summary"))),
                            "description": (desc, str((d.get("annotations") or {}).get("description"))),
                        }
                        for field, (ours, theirs) in checks.items():
                            if ours != theirs:
                                mism[field] += 1
                                if len(mism_examples[field]) < 3:
                                    mism_examples[field].append({"rule": name, "ours": ours, "dist": theirs})
                if dist_rules is not None and len(dist_rules) != len(e.get("rules") or []):
                    mism["rule_count_per_exporter"] += 1
    verification.update({"awesome_rules_checked_against_dist": n_checked,
                         "mismatch_counts": dict(mism), "mismatch_examples": dict(mism_examples),
                         "dist_files_missing": missing_dist})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PILOT_DIR))
    args = ap.parse_args()
    out = Path(args.out)
    sources = json.loads((out / "sources.json").read_text(encoding="utf-8"))
    alerts, records, warnings, verification = [], [], [], {}
    for entry in sources["sources"]:
        raw_dir = out / entry["raw_dir"]
        if entry["source_key"] == "awesome-prometheus-alerts":
            build_awesome(entry, raw_dir, alerts, warnings, verification)
        else:
            build_prom_style(entry, raw_dir, alerts, records, warnings)

    ids = collections.Counter(a["rule_id"] for a in alerts + records)
    dup_ids = [k for k, v in ids.items() if v > 1]
    if dup_ids:
        raise SystemExit(f"rule_id collision: {dup_ids[:5]}")

    write_jsonl(out / "rules.jsonl", alerts)
    write_jsonl(out / "recording_rules.jsonl", records)
    (out / "build_log.json").write_text(json.dumps({
        "n_alerting_rules": len(alerts), "n_recording_rules": len(records),
        "warnings": warnings, "awesome_render_verification": verification}, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    write_dedup_report(out, sources, alerts, records, verification)
    print(f"alerts={len(alerts)} records={len(records)} warnings={len(warnings)}")
    print("verification:", json.dumps(verification.get("mismatch_counts")), "checked:",
          verification.get("awesome_rules_checked_against_dist"))


def md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def write_dedup_report(out: Path, sources, alerts, records, verification) -> None:
    by_src = collections.Counter(a["source_key"] for a in alerts)
    lin = collections.defaultdict(list)
    fam = collections.defaultdict(list)
    names = collections.defaultdict(list)
    for a in alerts:
        lin[a["lineage_key"]].append(a)
        fam[a["expr_family_key"]].append(a)
        names[a["alert_name"]].append(a)
    L = []
    L.append("# Deduplication report (pilot corpus)\n")
    L.append("Generated by `scripts/build_corpus.py`. Keys (see README for exact definitions):\n")
    L.append("- `lineage_key` = sha1(ws_norm(expr) + '\\n' + canonical_for + '\\n' + alert_name)")
    L.append("- `expr_family_key` = sha1(ws_norm(expr))")
    L.append("- ws_norm removes whitespace/comments outside string literals except one space between word characters; "
             "canonical_for converts `for` to seconds (absent `for` == `0s`).\n")
    L.append("## Totals\n")
    L.append("| quantity | value |\n|---|---:|")
    L.append(f"| alerting rules (total) | {len(alerts)} |")
    for k, v in sorted(by_src.items()):
        L.append(f"| alerting rules from `{k}` | {v} |")
    L.append(f"| distinct lineage_key | {len(lin)} |")
    L.append(f"| distinct expr_family_key | {len(fam)} |")
    L.append(f"| distinct alert_name | {len(names)} |")
    L.append(f"| recording rules (total) | {len(records)} |")
    L.append(f"| distinct recording-rule names | {len({r['record'] for r in records})} |")
    for k in sorted(by_src):
        sub = [a for a in alerts if a["source_key"] == k]
        L.append(f"| `{k}`: distinct lineage / distinct family | {len({a['lineage_key'] for a in sub})} / "
                 f"{len({a['expr_family_key'] for a in sub})} |")
    L.append("")
    nsrc = len(by_src)
    L.append("## Lineage duplicates across sources (same lineage_key in >1 source)\n")
    cross = {k: v for k, v in lin.items() if len({a['source_key'] for a in v}) > 1}
    if not cross:
        L.append(f"None. No alert has identical (normalised expr, `for`, alert name) in more than one of the {nsrc} ingested sources.\n")
    else:
        L.append("| alert_name | lineage_key | sources (rule_id) |\n|---|---|---|")
        for k, v in sorted(cross.items(), key=lambda kv: kv[1][0]["alert_name"]):
            L.append(f"| {v[0]['alert_name']} | `{k[:12]}` | " + "; ".join(f"{a['source_key']} ({a['rule_id']})" for a in v) + " |")
        L.append("")
    L.append("## Expression-family duplicates across sources (same expr_family_key in >1 source)\n")
    crossf = {k: v for k, v in fam.items() if len({a['source_key'] for a in v}) > 1}
    if not crossf:
        L.append("None.\n")
    else:
        L.append("| expr (ws-normalised) | alerts (source: name, for) |\n|---|---|")
        for k, v in crossf.items():
            L.append(f"| `{md_escape(normalize_ws(v[0]['expr']))[:160]}` | " +
                     "; ".join(f"{a['source_key']}: {a['alert_name']} ({a['for']})" for a in v) + " |")
        L.append("")
    L.append("## Same alert_name in more than one source (any expr)\n")
    crossn = {k: v for k, v in names.items() if len({a['source_key'] for a in v}) > 1}
    if not crossn:
        L.append("None.\n")
    else:
        L.append("| alert_name | same expr family? | sources (rule_id) |\n|---|---|---|")
        for k, v in sorted(crossn.items()):
            same = len({a['expr_family_key'] for a in v}) == 1
            L.append(f"| {k} | {'yes' if same else 'no'} | " + "; ".join(f"{a['source_key']} ({a['rule_id']})" for a in v) + " |")
        L.append("")
    L.append("## Within-source duplicates\n")
    within_lin = {k: v for k, v in lin.items() if len(v) > 1 and len({a['source_key'] for a in v}) == 1}
    within_fam = {k: v for k, v in fam.items() if len(v) > 1 and len({a['source_key'] for a in v}) == 1}
    L.append(f"- lineage_key groups with >1 rule inside a single source: {len(within_lin)} "
             f"(covering {sum(len(v) for v in within_lin.values())} rules)")
    L.append(f"- expr_family_key groups with >1 rule inside a single source: {len(within_fam)} "
             f"(covering {sum(len(v) for v in within_fam.values())} rules)\n")
    if within_lin:
        L.append("### Exact lineage duplicates within a source\n")
        L.append("| alert_name | n | source | groups (rule_id) |\n|---|---:|---|---|")
        for k, v in sorted(within_lin.items(), key=lambda kv: (-len(kv[1]), kv[1][0]['alert_name'])):
            L.append(f"| {v[0]['alert_name']} | {len(v)} | {v[0]['source_key']} | " +
                     "; ".join(f"{md_escape(a['group_name'])} ({a['rule_id']})" for a in v) + " |")
        L.append("")
    if within_fam:
        L.append("### Same expression, different name or `for`, within a source (top 40 by size)\n")
        L.append("| n | source | expr (ws-normalised, truncated) | alert names |\n|---:|---|---|---|")
        rows = [v for v in within_fam.values() if len({a['lineage_key'] for a in v}) > 1]
        for v in sorted(rows, key=lambda v: (-len(v), v[0]['alert_name']))[:40]:
            L.append(f"| {len(v)} | {v[0]['source_key']} | `{md_escape(normalize_ws(v[0]['expr']))[:120]}` | " +
                     ", ".join(sorted({a['alert_name'] for a in v})) + " |")
        L.append("")
    ev = sources.get("evaluated_not_ingested", [])
    if ev:
        L.append("## Lineage note on source 3 (not ingested)\n")
        for e in ev:
            cov = e.get("mixins_already_covered_by_source1", {})
            L.append(f"`{e['repo']}` @ `{e['commit_sha']}` publishes {e['n_alerts_yaml']} rendered `assets/<mixin>/alerts.yaml` files. "
                     f"{len(cov)} of these mixins are already shipped (possibly at different versions) inside kube-prometheus: "
                     + ", ".join(f"`{m}`→{v}" for m, v in sorted(cov.items()))
                     + ". If source 3 is added later, rules from these mixins are expected lineage duplicates of source 1.\n")
    L.append("## Rendering verification (awesome-prometheus-alerts)\n")
    L.append(f"Rules rendered from `_data/rules.yml` with the repo's own `dist/template.yml` logic and compared field-by-field "
             f"with the committed `dist/rules/**` files at the same SHA: {verification.get('awesome_rules_checked_against_dist')} rules checked; "
             f"mismatch counts: `{json.dumps(verification.get('mismatch_counts'))}`; missing dist files: "
             f"{len(verification.get('dist_files_missing', []))}. Details in `build_log.json`.\n")
    (out / "dedup_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
