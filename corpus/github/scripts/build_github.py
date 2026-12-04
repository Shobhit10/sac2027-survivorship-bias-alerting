"""Stage 3: parse downloaded files, apply post-download exclusions (SAMPLING_FRAME.md steps 7-9) and
write rules.jsonl, recording_rules.jsonl, files.jsonl, excluded_files.jsonl, sources.json, build_log.json
and dedup_report.md. Keys/rule ids/annotation handling reuse the pilot code unchanged.

Usage: python -B scripts/build_github.py
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import collections  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

import yaml  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import GH_DIR, MIXINS_DIR, PILOT_DIR, build_corpus, common  # noqa: E402

LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
TEMPLATE_RE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
TEMPLATE_MARK = re.compile(r"\{\{|\{%")
DIRECTIVE_LINE = re.compile(r"^\s*(\{\{-?.*?-?\}\}|\{%-?.*?-?%\})\s*$")
EXPR_LINE = re.compile(r"^(\s*)(-\s+)?expr\s*:\s*(.*)$")
STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`')
LOGQL_RE = re.compile(r"\|[=~]|\|\s*(json|logfmt|pattern|regexp|line_format|label_format|unwrap|decolorize|unpack)\b")
VENDORED_CONTENT_THRESHOLD = 0.8
TARGET = 5000
PLACEHOLDER = "TEMPLATED"


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_all(text: str):
    return [d for d in yaml.load_all(text, Loader=LOADER)]


def trivial_render(text: str):
    """Helm/Jinja 'trivial rendering' (no helm run): (1) drop whole-line directives; (2) additionally replace
    inline {{...}}/{%...%} outside expr lines/blocks with a placeholder. Returns (docs, step)."""
    lines = [ln for ln in text.splitlines() if not DIRECTIVE_LINE.match(ln)]
    try:
        return load_all("\n".join(lines)), "directives_removed"
    except Exception:
        pass
    out, block_indent = [], None
    for ln in lines:
        if block_indent is not None:
            ind = len(ln) - len(ln.lstrip())
            if ln.strip() == "" or ind > block_indent:
                out.append(ln)
                continue
            block_indent = None
        m = EXPR_LINE.match(ln)
        if m:
            out.append(ln)
            if m.group(3).strip()[:1] in ("|", ">"):
                block_indent = len(m.group(1)) + len(m.group(2) or "")
            continue
        out.append(TEMPLATE_RE.sub(PLACEHOLDER, ln))
    return load_all("\n".join(out)), "inline_templates_replaced"


def is_group(node) -> bool:
    rules = node.get("rules")
    return isinstance(rules, list) and any(
        isinstance(r, dict) and "expr" in r and ("alert" in r or "record" in r) for r in rules)


def find_groups(node, path, out, depth=0):
    if depth > 60:
        return
    if isinstance(node, dict):
        if is_group(node):
            out.append((path, node))
            return
        for k, v in node.items():
            find_groups(v, f"{path}.{k}", out, depth + 1)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            find_groups(v, f"{path}[{i}]", out, depth + 1)
    elif isinstance(node, str) and "\n" in node and "expr" in node and "rules" in node:
        try:
            docs = load_all(node)
        except Exception:
            return
        for di, d in enumerate(docs):
            find_groups(d, f"{path}<yaml{di}>", out, depth + 1)


def dialect_hint(expr: str) -> str:
    return "logql_suspected" if LOGQL_RE.search(STRING_RE.sub('""', expr)) else "promql_or_other"


def ref_keys():
    lin, fam = {}, {}
    for d in (PILOT_DIR, MIXINS_DIR):
        for r in common.read_jsonl(d / "rules.jsonl"):
            lin.setdefault(r["lineage_key"], f"{r['source_key']}:{r['rule_id']}")
            fam.setdefault(r["expr_family_key"], f"{r['source_key']}:{r['rule_id']}")
    return lin, fam


def safe_dict(v):
    return build_corpus.as_str_dict(v) if isinstance(v, dict) else {}


def parse_file(f, text):
    """Return (status, detail, alerts, records, info) for one downloaded file."""
    info = {"helm_trivial_render": None, "n_docs": 0, "containers": []}
    has_marks = bool(TEMPLATE_MARK.search(text))
    try:
        docs = load_all(text)
    except Exception as exc:
        if not has_marks:
            return "yaml_error", str(exc).splitlines()[0][:200], [], [], info
        try:
            docs, step = trivial_render(text)
            info["helm_trivial_render"] = step
        except Exception as exc2:
            return "helm_templated", "unparseable after trivial render: " + str(exc2).splitlines()[0][:150], [], [], info
    info["n_docs"] = len(docs)
    groups = []
    for di, d in enumerate(docs):
        find_groups(d, f"doc{di}", groups)
    info["containers"] = sorted({p.rsplit("[", 1)[0] if p.endswith("]") else p for p, _ in groups})
    repo, commit, path = f["repo"], f["commit_sha"], f["path"]
    url = f"https://github.com/{repo}/blob/{commit}/{path}"
    alerts, records, templated = [], [], 0
    malformed = 0
    for gidx, (gpath, g) in enumerate(groups):
        gname = None if g.get("name") is None else str(g.get("name"))
        for ri, r in enumerate(g["rules"]):
            if not isinstance(r, dict) or "expr" not in r or r.get("expr") in (None, ""):
                malformed += 1
                continue
            expr = r["expr"] if isinstance(r["expr"], str) else str(r["expr"])
            if "{{" in expr or "{%" in expr or (info["helm_trivial_render"] and PLACEHOLDER in expr):
                templated += 1
            common_fields = {
                "source_key": "github", "source_repo": repo, "commit_sha": commit, "file_path": path,
                "source_url": url, "group_name": gname, "group_index": gidx, "rule_index": ri,
                "group_interval": None if g.get("interval") is None else str(g.get("interval")),
            }
            if "alert" in r:
                name = str(r["alert"])
                ann, trunc = build_corpus.trunc_annotations(safe_dict(r.get("annotations")))
                fv = r.get("for")
                alerts.append({
                    "rule_id": build_corpus.make_rule_id(repo, commit, path, gname, gidx, ri, name), **common_fields,
                    "alert_name": name, "expr": expr,
                    "for": None if fv is None else str(fv),
                    "for_seconds": common.duration_seconds(fv) if fv is not None else 0.0,
                    "keep_firing_for": None if r.get("keep_firing_for") is None else str(r.get("keep_firing_for")),
                    "labels": safe_dict(r.get("labels")), "annotations": ann, "annotations_truncated": trunc,
                    "origin_mixin": None, "origin_component": gname,
                    "lineage_key": common.lineage_key(expr, fv, name), "expr_family_key": common.expr_family_key(expr),
                    "container_path": gpath, "dialect_hint": dialect_hint(expr)})
            elif "record" in r:
                name = str(r["record"])
                records.append({
                    "rule_id": build_corpus.make_rule_id(repo, commit, path, gname, gidx, ri, "record", name),
                    **common_fields, "record": name, "expr": expr, "labels": safe_dict(r.get("labels")),
                    "origin_mixin": None, "expr_family_key": common.expr_family_key(expr), "container_path": gpath})
    info["malformed_rules"] = malformed
    info["n_groups"] = len(groups)
    if templated:
        return "helm_templated", f"{templated} expr(s) contain template markers", alerts, records, info
    if not alerts and not records:
        if has_marks:
            return "helm_templated", "no literal rules (rules are produced by templates)", [], [], info
        return "no_rules", None, [], [], info
    return "ok", None, alerts, records, info


def main():
    frame = common.read_jsonl(GH_DIR / "frame_files.jsonl")
    meta = {r["full_name"]: r for r in common.read_jsonl(GH_DIR / "repo_meta.jsonl")}
    ref_lin, ref_fam = ref_keys()
    selected = sorted([f for f in frame if f["exclusion"] is None], key=lambda x: x["hash_order"])
    contingency = any((f.get("batch") or 0) > 0 for f in selected)
    retained_files, excluded = [], []
    alerts_all, records_all = [], []
    status_counts = collections.Counter()
    distinct_new = set()
    stopped_after_batch = None
    for f in selected:
        if contingency and stopped_after_batch is not None and f["batch"] > stopped_after_batch:
            f["exclusion"] = "not_processed_contingency"
            excluded.append(f)
            continue
        if f.get("download") == "not_downloaded_contingency":
            f["exclusion"] = "not_downloaded_contingency"
            excluded.append(f)
            status_counts["not_downloaded_contingency"] += 1
            continue
        if f.get("download") != "ok":
            f["exclusion"] = "download_failed"
            f["exclusion_detail"] = f.get("download")
            excluded.append(f)
            status_counts["download_failed"] += 1
            continue
        raw = (GH_DIR / f["raw_file"]).read_bytes()
        text = raw.decode("utf-8", errors="replace").lstrip("\ufeff")
        status, detail, alerts, records, info = parse_file(f, text)
        f.update({"parse_status": status, "parse_detail": detail, "n_alerts_found": len(alerts),
                  "n_records_found": len(records), **{k: info.get(k) for k in
                                                      ("helm_trivial_render", "n_docs", "n_groups", "containers", "malformed_rules")}})
        if status == "ok" and alerts:
            matched = sum(1 for a in alerts if a["lineage_key"] in ref_lin or a["expr_family_key"] in ref_fam)
            f["ref_matched_alerts"] = matched
            if matched / len(alerts) >= VENDORED_CONTENT_THRESHOLD:
                status, detail = "vendored_content", f"{matched}/{len(alerts)} alerting rules match pilot/pilot_mixins keys"
        status_counts[status] += 1
        if status != "ok":
            f["exclusion"] = status
            f["exclusion_detail"] = detail
            excluded.append(f)
        else:
            m = meta.get(f["repo"], {})
            extra = {"repo": f["repo"], "stars": m.get("stars"), "pushed_at": m.get("pushed_at"),
                     "licence": m.get("licence"), "is_fork_excluded": False, "lineage_cluster_size": None}
            for a in alerts:
                a.update(extra)
                a.update({"in_reference_lineage": a["lineage_key"] in ref_lin,
                          "in_reference_family": a["expr_family_key"] in ref_fam,
                          "reference_match": ref_lin.get(a["lineage_key"]) or ref_fam.get(a["expr_family_key"]),
                          "helm_trivial_render": info["helm_trivial_render"], "search_queries": f["queries"],
                          "blob_sha": f["blob_sha"]})
                if not a["in_reference_lineage"]:
                    distinct_new.add(a["lineage_key"])
            for r in records:
                r.update(extra)
                r.update({"helm_trivial_render": info["helm_trivial_render"], "blob_sha": f["blob_sha"]})
            alerts_all.extend(alerts)
            records_all.extend(records)
            retained_files.append(f)
        if contingency and stopped_after_batch is None and len(distinct_new) >= TARGET:
            stopped_after_batch = f["batch"]

    cluster = collections.defaultdict(set)
    for a in alerts_all:
        cluster[a["lineage_key"]].add(a["repo"])
    for a in alerts_all:
        a["lineage_cluster_size"] = len(cluster[a["lineage_key"]])
    ids = collections.Counter(x["rule_id"] for x in alerts_all + records_all)
    dup = [k for k, v in ids.items() if v > 1]
    if dup:
        raise SystemExit(f"rule_id collision {dup[:3]}")

    common.write_jsonl(GH_DIR / "rules.jsonl", alerts_all)
    common.write_jsonl(GH_DIR / "recording_rules.jsonl", records_all)
    if contingency:
        used = {f.get("raw_file") for f in selected if f.get("exclusion") != "not_processed_contingency"}
        pruned = 0
        for f in selected:
            rf = f.get("raw_file")
            if f.get("exclusion") == "not_processed_contingency" and rf and rf not in used:
                if (GH_DIR / rf).exists():
                    (GH_DIR / rf).unlink()
                    pruned += 1
                f["raw_file"] = None
                f["download"] = "downloaded_then_pruned_contingency"
        frame_rows = common.read_jsonl(GH_DIR / "frame_files.jsonl")
        upd = {(f["repo"], f["path"]): f for f in selected if f.get("download") == "downloaded_then_pruned_contingency"}
        for row in frame_rows:
            u = upd.get((row["repo"], row["path"]))
            if u is not None:
                row["raw_file"] = None
                row["download"] = u["download"]
        common.write_jsonl(GH_DIR / "frame_files.jsonl", frame_rows)
        print(f"contingency: pruned {pruned} downloaded-but-unprocessed raw files", flush=True)
    retained_rows = [{k: f.get(k) for k in ("repo", "path", "blob_sha", "commit_sha", "html_url", "raw_file", "stars",
                                            "pushed_at", "licence", "queries", "helm_trivial_render", "n_docs",
                                            "n_groups", "containers", "n_alerts_found", "n_records_found",
                                            "ref_matched_alerts", "malformed_rules", "alt_versions")} for f in retained_files]
    common.write_jsonl(GH_DIR / "files.jsonl", retained_rows)
    excluded_ids = {id(f) for f in excluded}
    pre = [f for f in frame if f["exclusion"] is not None and id(f) not in excluded_ids]
    excl_rows = []
    for f in pre + excluded:
        excl_rows.append({k: f.get(k) for k in ("repo", "path", "blob_sha", "commit_sha", "exclusion", "exclusion_detail",
                                                "queries", "stars", "licence", "n_alerts_found", "n_records_found",
                                                "ref_matched_alerts", "helm_trivial_render")})
    common.write_jsonl(GH_DIR / "excluded_files.jsonl", excl_rows)
    write_sources(frame, retained_files, meta)
    reasons = collections.Counter(r["exclusion"] for r in excl_rows)
    log = {"generated_at_utc": now(), "n_frame_files": len(frame), "n_selected_for_download": len(selected),
           "n_retained_files": len(retained_files), "exclusions": dict(reasons), "parse_status": dict(status_counts),
           "contingency_batches": contingency, "stopped_after_batch": stopped_after_batch,
           "n_alerting_rules": len(alerts_all), "n_recording_rules": len(records_all),
           "distinct_new_lineage": len(distinct_new), "target": TARGET}
    (GH_DIR / "build_log.json").write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8")
    write_dedup(alerts_all, records_all, retained_files, excl_rows, frame, ref_lin, ref_fam, log)
    print(json.dumps(log, indent=1))


def write_sources(frame, retained_files, meta):
    qlog = common.read_jsonl(GH_DIR / "search_log.jsonl")
    per_q = collections.defaultdict(lambda: {"requests_ok": 0, "requests_failed": 0, "retrieved": 0, "bins": {}})
    for r in qlog:
        q = per_q[r["query_id"]]
        q["query"] = r["query"]
        if r["status"] == "ok":
            q["requests_ok"] += 1
            q["retrieved"] += r["n_items"]
            b = q["bins"].setdefault(r["bin"], {"total_count": r["total_count"], "retrieved": 0, "pages": 0,
                                                 "incomplete_results": False})
            b["retrieved"] += r["n_items"]
            b["pages"] += 1
            b["total_count"] = r["total_count"] if r["page"] == 1 else b["total_count"]
            b["incomplete_results"] = b["incomplete_results"] or bool(r["incomplete_results"])
        else:
            q["requests_failed"] += 1
    for q in per_q.values():
        q["sum_bin_total_count"] = sum(b["total_count"] or 0 for b in q["bins"].values())
    by_repo = collections.defaultdict(list)
    for f in retained_files:
        by_repo[f["repo"]].append(f)
    repos = []
    for repo in sorted(by_repo):
        fs = by_repo[repo]
        m = meta.get(repo, {})
        repos.append({"repo": repo, "commit_sha": sorted({f["commit_sha"] for f in fs}),
                      "paths": sorted(f["path"] for f in fs), "fetched_at_utc": max((f.get("fetched_at_utc") or "") for f in fs) or None,
                      "licence": m.get("licence"), "stars": m.get("stars"), "pushed_at": m.get("pushed_at"),
                      "metadata_fetched_at_utc": m.get("fetched_at_utc")})
    out = {"generated_at_utc": now(),
           "method": "GitHub REST code search sampling frame (SAMPLING_FRAME.md); gh api (read-only); raw.githubusercontent.com at pinned commit; blob-SHA verified",
           "queries": dict(sorted(per_q.items())), "n_frame_files": len(frame), "n_retained_files": len(retained_files),
           "n_retained_repos": len(repos), "sources": repos}
    (GH_DIR / "sources.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def write_dedup(alerts, records, files, excl_rows, frame, ref_lin, ref_fam, log):
    N = len(alerts)
    lin = collections.defaultdict(list)
    for a in alerts:
        lin[a["lineage_key"]].append(a)
    fam = {a["expr_family_key"] for a in alerts}
    in_ref = sum(1 for a in alerts if a["in_reference_lineage"])
    in_ref_fam = sum(1 for a in alerts if a["in_reference_family"])
    new_keys = {k for k, v in lin.items() if not v[0]["in_reference_lineage"]}
    new_keys_promql = {k for k in new_keys if lin[k][0]["dialect_hint"] != "logql_suspected"}
    ref_src = collections.Counter(a["reference_match"].split(":")[0] for a in alerts if a["in_reference_lineage"])
    clusters = {k: v for k, v in lin.items() if len({a["repo"] for a in v}) >= 2}
    repos = {a["repo"] for a in alerts}
    L = ["# Deduplication report — GitHub corpus (RQ3)\n"]
    L.append("Keys from the pilot code (`lineage_key = sha1(ws_norm(expr)+'\\n'+canonical_for+'\\n'+alert_name)`, "
             "`expr_family_key = sha1(ws_norm(expr))`). Reference = `corpus/pilot` + `corpus/pilot_mixins`.\n")
    L.append("## Files\n")
    L.append("| quantity | value |\n|---|---:|")
    L.append(f"| frame files (distinct repo+path among search hits) | {log['n_frame_files']} |")
    L.append(f"| selected for download (after steps 1–6) | {log['n_selected_for_download']} |")
    L.append(f"| retained (rules extracted) | {log['n_retained_files']} |")
    for k, v in sorted(collections.Counter(r["exclusion"] for r in excl_rows).items(), key=lambda x: -x[1]):
        L.append(f"| excluded: `{k}` | {v} |")
    L.append("")
    L.append("## Rules\n")
    L.append("| quantity | value |\n|---|---:|")
    L.append(f"| alerting rules (retained files) | {N} |")
    L.append(f"| repositories contributing alerting rules | {len(repos)} |")
    L.append(f"| distinct lineage_key | {len(lin)} |")
    L.append(f"| distinct expr_family_key | {len(fam)} |")
    L.append(f"| rules whose lineage_key is in pilot/pilot_mixins | {in_ref} (" + ", ".join(f"{k} {v}" for k, v in ref_src.most_common()) + ") |")
    L.append(f"| rules whose expr_family_key is in pilot/pilot_mixins | {in_ref_fam} |")
    L.append(f"| **distinct new lineage keys (not in pilot/pilot_mixins)** | **{len(new_keys)}** (target ≥ {TARGET}) |")
    L.append(f"| … of which not LogQL-suspected | {len(new_keys_promql)} |")
    L.append(f"| rules flagged `dialect_hint = logql_suspected` | {sum(1 for a in alerts if a['dialect_hint'] == 'logql_suspected')} |")
    L.append(f"| rules from Helm-trivially-rendered files | {sum(1 for a in alerts if a['helm_trivial_render'])} |")
    L.append(f"| recording rules | {len(records)} ({len({r['record'] for r in records})} distinct names) |")
    L.append("")
    L.append("## Within-GitHub lineage clusters (same lineage_key in ≥ 2 repositories)\n")
    L.append(f"- clusters: **{len(clusters)}**, covering {sum(len(v) for v in clusters.values())} rules in "
             f"{len({a['repo'] for v in clusters.values() for a in v})} repositories; "
             f"{sum(1 for v in clusters.values() if v[0]['in_reference_lineage'])} of these clusters are also in the reference corpora.")
    sizes = collections.Counter(len({a['repo'] for a in v}) for v in clusters.values())
    L.append("- cluster size (repos) distribution: " + ", ".join(f"{k}: {v}" for k, v in sorted(sizes.items())[:12])
             + (" …" if len(sizes) > 12 else "") + "\n")
    L.append("Top 40 clusters by number of repositories:\n")
    L.append("| repos | rules | alert_name | in reference? | example repos |\n|---:|---:|---|---|---|")
    for k, v in sorted(clusters.items(), key=lambda kv: (-len({a['repo'] for a in kv[1]}), kv[1][0]['alert_name']))[:40]:
        rs = sorted({a["repo"] for a in v})
        L.append(f"| {len(rs)} | {len(v)} | {build_corpus.md_escape(v[0]['alert_name'])} | "
                 f"{v[0]['reference_match'] or ('family' if v[0]['in_reference_family'] else 'no')} | {', '.join(rs[:3])} |")
    L.append("")
    L.append("## Repository concentration\n")
    rc = collections.Counter(a["repo"] for a in alerts)
    L.append("| repo | alerting rules | stars | licence |\n|---|---:|---:|---|")
    meta_by = {}
    for a in alerts:
        meta_by.setdefault(a["repo"], (a["stars"], a["licence"]))
    for repo, n in rc.most_common(20):
        L.append(f"| {repo} | {n} | {meta_by[repo][0]} | {meta_by[repo][1]} |")
    L.append("")
    top20 = sum(n for _, n in rc.most_common(20))
    L.append(f"Top-20 repositories hold {top20} of {N} rules ({round(100 * top20 / max(N, 1), 1)}%).\n")
    L.append("## Licences (retained repositories / rules)\n")
    lic_repo = collections.Counter(meta_by[r][1] or "none detected" for r in repos)
    lic_rule = collections.Counter((a["licence"] or "none detected") for a in alerts)
    L.append("| licence (SPDX) | repos | alerting rules |\n|---|---:|---:|")
    for k, v in lic_repo.most_common():
        L.append(f"| {k} | {v} | {lic_rule.get(k, 0)} |")
    L.append("")
    (GH_DIR / "dedup_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
