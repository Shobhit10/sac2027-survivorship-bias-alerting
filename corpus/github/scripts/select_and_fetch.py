"""Stage 2: build the frame from search hits, apply pre-download exclusions (SAMPLING_FRAME.md steps 1-6),
and download the selected files from raw.githubusercontent.com at the pinned commit (blob-SHA verified).

Writes frame_files.jsonl (one row per frame file with status / exclusion reason) and raw/<b2>/<blob_sha><ext>.
Usage: python -B scripts/select_and_fetch.py
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import collections  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path, PurePosixPath  # noqa: E402
from urllib.parse import quote  # noqa: E402

import requests  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import GH_DIR, MIXINS_DIR, common  # noqa: E402

PER_REPO_CAP = 10
CONTINGENCY_LIMIT = 8000
REFERENCE_REPOS = {"prometheus-operator/kube-prometheus", "samber/awesome-prometheus-alerts", "monitoring-mixins/website"}
VENDOR_SEGMENTS = {"vendor", "vendored", "third_party", "third-party", "node_modules", ".terraform", "bower_components"}
VENDOR_SUBSTR = ["kube-prometheus-stack/", "kube-prometheus/manifests/", "awesome-prometheus-alerts/",
                 "charts/prometheus-operator/"]
TEST_SEGMENTS = {"test", "tests", "testdata", "test-data", "test_data", "fixtures", "__fixtures__", "__tests__", "e2e"}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def h(repo, path):
    return hashlib.sha1(f"{repo}|{path}".encode("utf-8")).hexdigest()


def reference_repos():
    refs = {r.lower() for r in REFERENCE_REPOS}
    src = json.loads((MIXINS_DIR / "sources.json").read_text(encoding="utf-8"))
    for m in src.get("mixins", []):
        if m.get("upstream_repo"):
            refs.add(m["upstream_repo"].lower())
    return refs


def vendored_path(path: str) -> bool:
    segs = PurePosixPath(path).parts[:-1]
    return any(s.lower() in VENDOR_SEGMENTS for s in segs) or any(x in path for x in VENDOR_SUBSTR)


def test_path(path: str) -> bool:
    p = PurePosixPath(path)
    name = p.name.lower()
    return (any(s.lower() in TEST_SEGMENTS for s in p.parts[:-1]) or name.startswith("test_")
            or name.endswith("_test.yml") or name.endswith("_test.yaml"))


def build_frame():
    frame = {}
    for line in open(GH_DIR / "search_hits.jsonl", encoding="utf-8"):
        hit = json.loads(line)
        key = (hit["repo"], hit["path"])
        f = frame.get(key)
        cell = f"{hit['query_id']}|{hit['bin']}|p{hit['page']}|{hit['rank']}"
        if f is None:
            frame[key] = f = {"repo": hit["repo"], "path": hit["path"], "blob_sha": hit["blob_sha"],
                              "commit_sha": hit["commit_sha"], "html_url": hit["html_url"],
                              "fork_in_hit": bool(hit["fork"]), "queries": [], "cells": [], "alt_versions": []}
        if hit["query_id"] not in f["queries"]:
            f["queries"].append(hit["query_id"])
        f["cells"].append(cell)
        if hit["blob_sha"] != f["blob_sha"] and [hit["blob_sha"], hit["commit_sha"]] not in f["alt_versions"]:
            f["alt_versions"].append([hit["blob_sha"], hit["commit_sha"]])
        f["fork_in_hit"] = f["fork_in_hit"] or bool(hit["fork"])
    return frame


def main():
    frame = build_frame()
    meta = {}
    for line in open(GH_DIR / "repo_meta.jsonl", encoding="utf-8"):
        r = json.loads(line)
        meta[r["full_name"]] = r
    refs = reference_repos()
    rows = []
    for (repo, path), f in frame.items():
        m = meta.get(repo, {})
        f.update({"stars": m.get("stars"), "pushed_at": m.get("pushed_at"), "licence": m.get("licence"),
                  "repo_is_fork": m.get("is_fork"), "repo_is_archived": m.get("is_archived"),
                  "resolved_name": m.get("resolved_name"), "path_hash": h(repo, path)})
        if f["fork_in_hit"] or m.get("is_fork"):
            reason = "fork"
        elif m.get("is_archived"):
            reason = "archived"
        elif not m or m.get("resolved_name") is None:
            reason = "repo_unavailable"
        elif repo.lower() in refs or (m.get("resolved_name") or "").lower() in refs:
            reason = "reference_repo"
        elif vendored_path(path):
            reason = "vendored_path"
        elif test_path(path):
            reason = "test_fixture"
        else:
            reason = None
        f["exclusion"] = reason
        rows.append(f)
    by_repo = collections.defaultdict(list)
    for f in rows:
        if f["exclusion"] is None:
            by_repo[f["repo"]].append(f)
    for repo, fs in by_repo.items():
        for i, f in enumerate(sorted(fs, key=lambda x: x["path_hash"])):
            if i >= PER_REPO_CAP:
                f["exclusion"] = "per_repo_cap"
    selected = sorted([f for f in rows if f["exclusion"] is None], key=lambda x: x["path_hash"])
    contingency = len(selected) > CONTINGENCY_LIMIT
    for i, f in enumerate(selected):
        f["hash_order"] = i
        f["batch"] = i // 500 if contingency else 0
    print(f"frame={len(rows)} selected={len(selected)} contingency={contingency}", flush=True)
    print(collections.Counter(f["exclusion"] for f in rows), flush=True)

    token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True).stdout.strip()
    sess = requests.Session()
    sess.headers.update({"Authorization": f"token {token}"} if token else {})
    raw = GH_DIR / "raw"

    def fetch(f):
        ext = PurePosixPath(f["path"]).suffix.lower()[:8] or ".txt"
        rel = f"raw/{f['blob_sha'][:2]}/{f['blob_sha']}{ext}"
        dest = GH_DIR / rel
        if dest.exists() and common.git_blob_sha(dest.read_bytes()) == f["blob_sha"]:
            return {"raw_file": rel, "download": "ok", "fetched_at_utc": None}
        url = f"https://raw.githubusercontent.com/{f['repo']}/{f['commit_sha']}/{quote(f['path'], safe='/')}"
        err = None
        for attempt in range(5):
            try:
                r = sess.get(url, timeout=60)
                if r.status_code == 200:
                    if common.git_blob_sha(r.content) != f["blob_sha"]:
                        return {"raw_file": None, "download": "blob_mismatch", "fetched_at_utc": now()}
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(r.content)
                    return {"raw_file": rel, "download": "ok", "fetched_at_utc": now()}
                err = f"HTTP {r.status_code}"
                if r.status_code == 404:
                    break
                if r.status_code in (403, 429):
                    time.sleep(30 * (attempt + 1))
                    continue
            except requests.RequestException as exc:
                err = str(exc)[:120]
            time.sleep(3 * (attempt + 1))
        return {"raw_file": None, "download": f"failed: {err}", "fetched_at_utc": now()}

    raw.mkdir(exist_ok=True)
    if "--limit" in sys.argv:
        selected = selected[:int(sys.argv[sys.argv.index("--limit") + 1])]
    if contingency and "--max-batch" in sys.argv:
        mb = int(sys.argv[sys.argv.index("--max-batch") + 1])
        for f in selected:
            if f["batch"] >= mb:
                f["download"] = "not_downloaded_contingency"
        selected = [f for f in selected if f["batch"] < mb]
        print(f"contingency: downloading batches 0..{mb - 1} ({len(selected)} files)", flush=True)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=8) as ex:
        for i, res in enumerate(ex.map(fetch, selected)):
            selected[i].update(res)
            if (i + 1) % 500 == 0:
                print(f"downloaded {i + 1}/{len(selected)} in {time.time() - t0:.0f}s", flush=True)
    for f in rows:
        f.setdefault("raw_file", None)
        f.setdefault("download", None)
        f.setdefault("hash_order", None)
        f.setdefault("batch", None)
    rows.sort(key=lambda x: x["path_hash"])
    common.write_jsonl(GH_DIR / "frame_files.jsonl", rows)
    keep = {f["raw_file"] for f in rows if f.get("raw_file")}
    pruned = 0
    for p in raw.rglob("*"):
        if p.is_file() and p.relative_to(GH_DIR).as_posix() not in keep:
            p.unlink()
            pruned += 1
    print(f"pruned {pruned} raw files not in the current selection", flush=True)
    print("downloads:", collections.Counter(f["download"] for f in selected), flush=True)


if __name__ == "__main__":
    main()
