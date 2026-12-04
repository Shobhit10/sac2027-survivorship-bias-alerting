"""Fetch and pin the pilot corpus sources.

For every source: resolve the default branch HEAD to an exact commit SHA via
`gh api`, list the tree at that SHA, download the selected files from
raw.githubusercontent.com/<repo>/<sha>/<path>, verify each download against
the git blob SHA reported by the tree API, and store the bytes unchanged
under raw/<source_key>/<path>. Writes sources.json.

Usage:
    python scripts/fetch_sources.py [--out DIR] [--with-mixins-site]

By default source 3 (monitoring-mixins/website) is only *evaluated*
(availability + overlap with source 1 recorded in sources.json) and not
downloaded, because sources 1+2 already exceed the ~500-rule pilot target.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PILOT_DIR, gh_api, git_blob_sha, sha256_hex, utc_now  # noqa: E402

# Mixin directories on monitoring.mixins.dev whose alerts are already shipped
# (rendered) inside kube-prometheus manifests (source 1).
MIXINS_SITE_OVERLAP_WITH_KP = {
    "alertmanager": "alertmanager-mixin",
    "grafana": "grafana-mixin",
    "kube-state-metrics": "kube-state-metrics-mixin",
    "kubernetes": "kubernetes-mixin",
    "node-exporter": "node-mixin",
    "prometheus": "prometheus-mixin",
    "prometheus-operator": "prometheus-operator-mixin",
}

SOURCES = [
    {
        "key": "kube-prometheus",
        "repo": "prometheus-operator/kube-prometheus",
        "role": "ingested",
        "description": "Generated PrometheusRule manifests (rendered kubernetes-mixin, node-mixin, "
                       "prometheus/alertmanager/prometheus-operator mixins, kube-state-metrics, grafana, "
                       "kube-prometheus own rules).",
        "select": lambda p: p.startswith("manifests/") and re.search(r"prometheusrule\.yaml$", p, re.I),
        "aux": lambda p: p == "jsonnetfile.lock.json",
        "aux_note": "jsonnetfile.lock.json records the exact upstream mixin versions vendored into the manifests (lineage metadata; not ingested as rules).",
    },
    {
        "key": "awesome-prometheus-alerts",
        "repo": "samber/awesome-prometheus-alerts",
        "role": "ingested",
        "description": "Rule data file _data/rules.yml (groups -> services -> exporters -> rules{name,description,query,severity,for,comments,summary}).",
        "select": lambda p: p == "_data/rules.yml",
        "aux": lambda p: p == "dist/template.yml" or (p.startswith("dist/rules/") and p.endswith(".yml")),
        "aux_note": "dist/template.yml is the Liquid template the repo uses to render _data/rules.yml into Prometheus rule files; dist/rules/** are those committed renderings at the same SHA. Used only to verify alert-name/expr/for/labels/annotations rendering (not ingested, to avoid double counting).",
    },
    {
        "key": "monitoring-mixins-site",
        "repo": "monitoring-mixins/website",
        "role": "optional",
        "description": "Rendered mixin alerts published at monitoring.mixins.dev: assets/<mixin>/alerts.yaml (+ rules.yaml recording rules).",
        "select": lambda p: re.fullmatch(r"assets/[^/]+/(alerts|rules)\.yaml", p) is not None,
        "aux": lambda p: p == "mixins.json",
        "aux_note": "mixins.json lists the upstream repo/subdir of each mixin rendered on the site.",
    },
]


def download(repo: str, sha: str, path: str, expected_blob: str, dest: Path) -> dict:
    url = f"https://raw.githubusercontent.com/{repo}/{sha}/{path}"
    last = None
    for attempt in range(4):
        try:
            r = requests.get(url, timeout=60)
            if r.status_code == 200:
                data = r.content
                blob = git_blob_sha(data)
                if blob != expected_blob:
                    raise RuntimeError(f"blob mismatch for {path}: {blob} != {expected_blob}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                return {"path": path, "url": url, "bytes": len(data), "git_blob_sha": blob,
                        "sha256": sha256_hex(data), "fetched_at_utc": utc_now()}
            last = f"HTTP {r.status_code}"
        except requests.RequestException as exc:  # pragma: no cover
            last = str(exc)
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"download failed {url}: {last}")


def licence_info(repo: str, sha: str, raw_dir: Path) -> dict:
    lic = gh_api(f"repos/{repo}/license?ref={sha}")
    text = base64.b64decode(lic.get("content", "")) if lic.get("content") else b""
    info = {
        "spdx_id": (lic.get("license") or {}).get("spdx_id"),
        "name": (lic.get("license") or {}).get("name"),
        "path": lic.get("path"),
        "git_blob_sha": lic.get("sha"),
        "html_url": lic.get("html_url"),
    }
    if text:
        info["text_head"] = text.decode("utf-8", "replace")[:600]
        if info["spdx_id"] in (None, "NOASSERTION"):
            body = text.decode("utf-8", "replace")
            patterns = {"CC-BY-4.0": r"Creative Commons Attribution 4\.0|CC BY 4\.0",
                        "MIT": r"\bMIT License\b", "Apache-2.0": r"Apache License,? (Version )?2\.0"}
            info["licences_named_in_text"] = [k for k, p in patterns.items() if re.search(p, body)]
            info["note"] = ("GitHub licence detection returned NOASSERTION; licences_named_in_text lists licence names found "
                            "in the LICENSE text (see text_head / saved_copy for the scope of each).")
        if git_blob_sha(text) != lic.get("sha"):
            raise RuntimeError(f"licence blob mismatch for {repo}")
        dest = raw_dir / "_LICENCE" / lic["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(text)
        info["saved_copy"] = str(dest.relative_to(raw_dir.parent.parent)).replace("\\", "/")
    return info


def resolve(repo: str) -> dict:
    meta = gh_api(f"repos/{repo}")
    branch = meta["default_branch"]
    commit = gh_api(f"repos/{repo}/commits/{branch}")
    tree = gh_api(f"repos/{repo}/git/trees/{commit['sha']}?recursive=1")
    if tree.get("truncated"):
        raise RuntimeError(f"tree listing truncated for {repo}")
    return {
        "default_branch": branch,
        "commit_sha": commit["sha"],
        "commit_date_utc": commit["commit"]["committer"]["date"],
        "commit_message_head": commit["commit"]["message"].splitlines()[0][:200],
        "html_url": meta["html_url"],
        "tree": [t for t in tree["tree"] if t["type"] == "blob"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PILOT_DIR))
    ap.add_argument("--with-mixins-site", action="store_true",
                    help="also download source 3 (monitoring-mixins/website rendered alerts)")
    args = ap.parse_args()
    out = Path(args.out)
    raw_root = out / "raw"
    raw_root.mkdir(parents=True, exist_ok=True)

    result = {"generated_at_utc": utc_now(), "fetch_tool": "gh api (read-only GET) + raw.githubusercontent.com at pinned SHA",
              "sources": [], "evaluated_not_ingested": []}

    for src in SOURCES:
        ingest = src["role"] == "ingested" or args.with_mixins_site
        fetched_at = utc_now()
        info = resolve(src["repo"])
        sel = sorted([t for t in info["tree"] if src["select"](t["path"])], key=lambda t: t["path"])
        aux = sorted([t for t in info["tree"] if src["aux"](t["path"])], key=lambda t: t["path"])
        if not sel:
            raise RuntimeError(f"no files selected for {src['repo']}")
        src_raw = raw_root / src["key"]
        if ingest and src_raw.exists():
            shutil.rmtree(src_raw)  # raw/ always reflects exactly one pinned fetch
        lic = licence_info(src["repo"], info["commit_sha"], src_raw) if ingest else gh_api(
            f"repos/{src['repo']}/license?ref={info['commit_sha']}")
        entry = {
            "source_key": src["key"],
            "repo": src["repo"],
            "repo_url": info["html_url"],
            "default_branch": info["default_branch"],
            "commit_sha": info["commit_sha"],
            "commit_date_utc": info["commit_date_utc"],
            "commit_message_head": info["commit_message_head"],
            "fetched_at_utc": fetched_at,
            "description": src["description"],
        }
        if not ingest:
            assets = [t for t in sel if t["path"].endswith("/alerts.yaml")]
            mixins = sorted({t["path"].split("/")[1] for t in assets})
            entry.update({
                "licence": {"spdx_id": (lic.get("license") or {}).get("spdx_id"),
                            "name": (lic.get("license") or {}).get("name"), "path": lic.get("path"),
                            "git_blob_sha": lic.get("sha"),
                            "note": "site licence; rendered rules originate from upstream mixin repos with their own licences"},
                "status": "available_not_ingested",
                "reason": "Stop rule: sources 1+2 already exceed ~500 alerting rules (see dedup_report.md); "
                          "rerun fetch_sources.py/build_corpus.py with --with-mixins-site to add it.",
                "rendered_alerts_available": True,
                "n_alerts_yaml": len(assets),
                "n_rules_yaml": sum(1 for t in sel if t["path"].endswith("/rules.yaml")),
                "alerts_yaml_paths": [{"path": t["path"], "bytes": t.get("size"), "git_blob_sha": t["sha"],
                                       "covered_by_kube_prometheus": MIXINS_SITE_OVERLAP_WITH_KP.get(t["path"].split("/")[1])}
                                      for t in assets],
                "mixins_already_covered_by_source1": {m: MIXINS_SITE_OVERLAP_WITH_KP[m] for m in mixins
                                                      if m in MIXINS_SITE_OVERLAP_WITH_KP},
            })
            result["evaluated_not_ingested"].append(entry)
            print(f"[{src['key']}] evaluated only: {len(assets)} alerts.yaml at {info['commit_sha']}")
            continue

        files = [download(src["repo"], info["commit_sha"], t["path"], t["sha"], src_raw / t["path"]) for t in sel]
        aux_files = [download(src["repo"], info["commit_sha"], t["path"], t["sha"], src_raw / "_aux" / t["path"])
                     for t in aux]
        entry.update({
            "licence": lic,
            "paths": [f["path"] for f in files],
            "files": files,
            "aux_paths_note": src["aux_note"],
            "aux_files": aux_files,
            "raw_dir": f"raw/{src['key']}",
        })
        if src["key"] == "monitoring-mixins-site":
            entry["mixins_already_covered_by_source1"] = MIXINS_SITE_OVERLAP_WITH_KP
        result["sources"].append(entry)
        print(f"[{src['key']}] {info['commit_sha']} files={len(files)} aux={len(aux_files)} licence={lic.get('spdx_id')}")

    (out / "sources.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", out / "sources.json")


if __name__ == "__main__":
    main()
