"""Fetch all rendered mixin alerts/rules from monitoring-mixins/website at one pinned commit.

Reuses (imports, unchanged) the pilot's fetch helpers: resolve() for the SHA + tree
via `gh api`, download() for raw.githubusercontent.com at the pinned SHA with
git-blob verification, licence_info() for the licence, and the pilot's source-3
selection rule (assets/<mixin>/{alerts,rules}.yaml) and kube-prometheus overlap map.

Usage: python -B scripts/fetch_mixins.py [--out DIR]
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _pilot import MIXINS_DIR, PILOT_DIR, common, fetch_sources  # noqa: E402

SRC = next(s for s in fetch_sources.SOURCES if s["key"] == "monitoring-mixins-site")


def upstream_licence(owner_repo: str) -> dict:
    try:
        lic = common.gh_api(f"repos/{owner_repo}/license")
        return {"spdx_id": (lic.get("license") or {}).get("spdx_id"), "name": (lic.get("license") or {}).get("name"),
                "path": lic.get("path"), "git_blob_sha": lic.get("sha"),
                "note": "default branch at fetch time (the exact upstream commit rendered by the site is not recorded)"}
    except RuntimeError as exc:
        msg = str(exc)
        return {"spdx_id": None, "error": ("no licence file detected by GitHub (HTTP 404)" if "404" in msg else msg[:200])}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(MIXINS_DIR))
    args = ap.parse_args()
    out = Path(args.out)
    raw_root = out / "raw"
    src_raw = raw_root / SRC["key"]
    if src_raw.exists():
        shutil.rmtree(src_raw)
    fetched_at = common.utc_now()
    info = fetch_sources.resolve(SRC["repo"])
    sha = info["commit_sha"]
    sel = sorted([t for t in info["tree"] if SRC["select"](t["path"])], key=lambda t: t["path"])
    aux = sorted([t for t in info["tree"] if SRC["aux"](t["path"])], key=lambda t: t["path"])
    lic = fetch_sources.licence_info(SRC["repo"], sha, src_raw)

    def dl(t, base):
        return fetch_sources.download(SRC["repo"], sha, t["path"], t["sha"], base / t["path"])

    with ThreadPoolExecutor(max_workers=8) as ex:
        files = list(ex.map(lambda t: dl(t, src_raw), sel))
        aux_files = list(ex.map(lambda t: dl(t, src_raw / "_aux"), aux))

    mixins_json = json.loads((src_raw / "_aux" / "mixins.json").read_text(encoding="utf-8"))["mixins"]
    asset_paths = {}
    for f in files:
        asset_paths.setdefault(f["path"].split("/")[1], []).append(f["path"])
    overlap = fetch_sources.MIXINS_SITE_OVERLAP_WITH_KP
    mixins = []
    for m in sorted(mixins_json, key=lambda m: m["name"]):
        mixins.append({
            "mixin": m["name"],
            "upstream_source": m.get("source"),
            "upstream_subdir": m.get("subdir"),
            "description": (m.get("description") or "")[:300],
            "asset_paths": sorted(asset_paths.get(m["name"], [])),
            "kube_prometheus_ships": overlap.get(m["name"]),
        })
    listed = {m["mixin"] for m in mixins}
    unlisted = sorted(set(asset_paths) - listed)
    for name in unlisted:
        mixins.append({"mixin": name, "upstream_source": None, "upstream_subdir": None, "description": None,
                       "asset_paths": sorted(asset_paths[name]), "kube_prometheus_ships": overlap.get(name)})

    def norm_repo(url):
        if not url or "github.com/" not in url:
            return None
        r = url.split("github.com/", 1)[1].strip("/")
        return r[:-4] if r.endswith(".git") else r

    for m in mixins:
        m["upstream_repo"] = norm_repo(m["upstream_source"])
    up_repos = sorted({m["upstream_repo"] for m in mixins if m["upstream_repo"]})
    up_lic = {r: upstream_licence(r) for r in up_repos}

    pilot_sources = json.loads((PILOT_DIR / "sources.json").read_text(encoding="utf-8"))
    pilot_eval = next((e for e in pilot_sources.get("evaluated_not_ingested", []) if e["repo"] == SRC["repo"]), None)

    entry = {
        "source_key": SRC["key"],
        "repo": SRC["repo"],
        "repo_url": info["html_url"],
        "default_branch": info["default_branch"],
        "commit_sha": sha,
        "commit_date_utc": info["commit_date_utc"],
        "commit_message_head": info["commit_message_head"],
        "fetched_at_utc": fetched_at,
        "description": SRC["description"],
        "licence": lic,
        "paths": [f["path"] for f in files],
        "files": files,
        "aux_paths_note": SRC["aux_note"],
        "aux_files": aux_files,
        "raw_dir": f"raw/{SRC['key']}",
        "mixins_already_covered_by_source1": overlap,
        "same_sha_as_pilot_evaluation": bool(pilot_eval and pilot_eval["commit_sha"] == sha),
        "pilot_evaluated_sha": pilot_eval["commit_sha"] if pilot_eval else None,
    }
    result = {
        "generated_at_utc": common.utc_now(),
        "fetch_tool": "gh api (read-only GET) + raw.githubusercontent.com at pinned SHA (pilot fetch_sources.py helpers)",
        "sources": [entry],
        "mixins": mixins,
        "mixins_in_assets_but_not_in_mixins_json": unlisted,
        "upstream_repo_licences": up_lic,
    }
    (out / "sources.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[{SRC['key']}] {sha} files={len(files)} aux={len(aux_files)} mixins={len(mixins)} "
          f"upstream_repos={len(up_repos)} same_as_pilot_eval={entry['same_sha_as_pilot_evaluation']}")


if __name__ == "__main__":
    main()
