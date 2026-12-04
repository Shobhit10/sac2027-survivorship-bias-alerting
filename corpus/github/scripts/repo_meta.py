"""Stage 1b: repository metadata for every repo in the frame via batched GraphQL (`gh api graphql`).

Writes repo_meta.jsonl: full_name, stars, pushed_at, is_fork, is_archived, licence (SPDX id), default branch,
resolved name (after renames) or an error if the repo is gone/inaccessible. Resumable.

Usage: python -B scripts/repo_meta.py
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

GH_DIR = Path(__file__).resolve().parent.parent
HITS = GH_DIR / "search_hits.jsonl"
OUT = GH_DIR / "repo_meta.jsonl"
BATCH = 40

FIELDS = ("nameWithOwner stargazerCount pushedAt isFork isArchived isPrivate isMirror "
          "licenseInfo { spdxId key name } defaultBranchRef { name } parent { nameWithOwner }")


def gql(query: str):
    for attempt in range(6):
        p = subprocess.run(["gh", "api", "graphql", "-f", f"query={query}"], capture_output=True, text=True,
                           encoding="utf-8", timeout=120)
        out = p.stdout.strip()
        if out.startswith("{"):
            data = json.loads(out)
            if data.get("data") is not None:
                return data
        time.sleep(15 * (2 ** attempt))
    raise RuntimeError(f"graphql failed: {(p.stderr or p.stdout)[:300]}")


def fetch_chunk(chunk):
    parts = []
    for j, full in enumerate(chunk):
        owner, name = full.split("/", 1)
        parts.append(f'r{j}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{ {FIELDS} }}')
    data = gql("query { " + " ".join(parts) + " rateLimit { remaining cost } }")
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    errs = {}
    for e in data.get("errors") or []:
        path = (e.get("path") or ["?"])[0]
        errs[path] = e.get("type") or e.get("message")
    rows = []
    for j, full in enumerate(chunk):
        r = data["data"].get(f"r{j}")
        if r is None:
            rows.append({"full_name": full, "resolved_name": None, "error": errs.get(f"r{j}", "null"), "fetched_at_utc": ts})
        else:
            lic = r.get("licenseInfo") or {}
            rows.append({"full_name": full, "resolved_name": r["nameWithOwner"], "stars": r["stargazerCount"],
                         "pushed_at": r["pushedAt"], "is_fork": r["isFork"], "is_archived": r["isArchived"],
                         "is_private": r["isPrivate"], "is_mirror": r["isMirror"],
                         "licence": lic.get("spdxId"), "licence_key": lic.get("key"), "licence_name": lic.get("name"),
                         "default_branch": (r.get("defaultBranchRef") or {}).get("name"),
                         "parent": (r.get("parent") or {}).get("nameWithOwner"), "fetched_at_utc": ts})
    return rows, (data["data"].get("rateLimit") or {})


def main():
    repos = sorted({json.loads(l)["repo"] for l in open(HITS, encoding="utf-8")})
    done = set()
    if OUT.exists():
        done = {json.loads(l)["full_name"] for l in open(OUT, encoding="utf-8")}
    todo = [r for r in repos if r not in done]
    print(f"repos={len(repos)} todo={len(todo)}", flush=True)
    chunks = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    n = 0
    with ThreadPoolExecutor(max_workers=4) as ex, open(OUT, "a", encoding="utf-8", newline="\n") as fh:
        for rows, rl in ex.map(fetch_chunk, chunks):
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            n += len(rows)
            if (n // BATCH) % 25 == 0:
                print(f"{n}/{len(todo)} graphql remaining={rl.get('remaining')}", flush=True)


if __name__ == "__main__":
    main()
