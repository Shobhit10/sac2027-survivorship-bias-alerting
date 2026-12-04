"""Stage 1: enumerate the sampling frame with GitHub code search (see SAMPLING_FRAME.md).

Resumable: every request is logged to search_log.jsonl and hits to search_hits.jsonl;
re-running skips (query, bin, page) cells already fetched successfully.

Usage: python -B scripts/search_frame.py [--reserve R1 R2 ...]
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402

GH_DIR = Path(__file__).resolve().parent.parent
LOG = GH_DIR / "search_log.jsonl"
HITS = GH_DIR / "search_hits.jsonl"

QUERIES = {
    "Q1": ('"kind: PrometheusRule" language:YAML', 3),
    "Q2": ('"alert:" "expr:" "groups:" language:YAML', 3),
    "Q3": ('filename:alerts.yml "expr:"', 10),
    "Q4": ('filename:alerts.yaml "expr:"', 10),
    "Q5": ('filename:rules.yml "alert:"', 10),
    "Q6": ('extension:rules "alert:"', 10),
    "R1": ('filename:rules.yaml "alert:"', 10),
    "R2": ('"alert:" "expr:" "for:" language:YAML', 3),
}
MAIN = ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"]
BINS = [(1, 300), (301, 600), (601, 900), (901, 1200), (1201, 1500), (1501, 1800), (1801, 2100), (2101, 2500),
        (2501, 3000), (3001, 3500), (3501, 4000), (4001, 5000), (5001, 6000), (6001, 7500), (7501, 10000),
        (10001, 13000), (13001, 17000), (17001, 25000), (25001, 40000), (40001, 70000), (70001, 150000),
        (150001, 450000)]
MIN_INTERVAL = 6.5
_last = [0.0]


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def append(path: Path, row: dict):
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def search(q: str, page: int):
    """One paced code-search request with exponential backoff. Returns (json|None, attempts, error)."""
    err = None
    for attempt in range(6):
        wait = MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            p = subprocess.run(["gh", "api", "-X", "GET", "search/code", "-f", f"q={q}", "-f", "per_page=100",
                                "-f", f"page={page}"], capture_output=True, text=True, encoding="utf-8", timeout=90)
            if p.returncode == 0:
                return json.loads(p.stdout), attempt + 1, None
            err = (p.stderr or p.stdout).strip()[:300]
        except subprocess.TimeoutExpired:
            err = "timeout"
        if "422" in (err or "") and "Validation" in (err or ""):
            return None, attempt + 1, err
        time.sleep(30 * (2 ** attempt))
    return None, 6, err


def done_cells():
    ok, short = set(), set()
    if LOG.exists():
        for line in open(LOG, encoding="utf-8"):
            r = json.loads(line)
            if r["status"] == "ok":
                ok.add((r["query_id"], r["bin"], r["page"]))
                if r["n_items"] < 100 or r["page"] * 100 >= (r.get("total_count") or 0):
                    short.add((r["query_id"], r["bin"]))
    return ok, short


def commit_of(item) -> str | None:
    ref = parse_qs(urlparse(item.get("url", "")).query).get("ref", [None])[0]
    if ref:
        return ref
    parts = item.get("html_url", "").split("/blob/", 1)
    return parts[1].split("/", 1)[0] if len(parts) == 2 else None


def run(qids, retry_failed=False):
    ok, short = done_cells()
    for qid in qids:
        q, cap = QUERIES[qid]
        for lo, hi in BINS:
            b = f"{lo}..{hi}"
            if (qid, b) in short:
                continue
            for page in range(1, cap + 1):
                if (qid, b, page) in ok:
                    continue
                full = f"{q} size:{b}"
                data, attempts, err = search(full, page)
                row = {"ts": now(), "query_id": qid, "query": q, "bin": b, "page": page, "q_full": full,
                       "attempts": attempts}
                if data is None:
                    row.update({"status": "failed", "error": err, "n_items": 0})
                    append(LOG, row)
                    print(f"[{row['ts']}] {qid} {b} p{page} FAILED {err}", flush=True)
                    break
                items = data.get("items", [])
                row.update({"status": "ok", "total_count": data.get("total_count"),
                            "incomplete_results": data.get("incomplete_results"), "n_items": len(items)})
                for rank, it in enumerate(items):
                    repo = it.get("repository") or {}
                    append(HITS, {"query_id": qid, "bin": b, "page": page, "rank": rank,
                                  "repo": repo.get("full_name"), "repo_id": repo.get("id"), "fork": repo.get("fork"),
                                  "path": it.get("path"), "blob_sha": it.get("sha"), "commit_sha": commit_of(it),
                                  "html_url": it.get("html_url"), "score": it.get("score")})
                append(LOG, row)
                print(f"[{row['ts']}] {qid} {b} p{page} total={row['total_count']} items={len(items)}", flush=True)
                if len(items) < 100 or page * 100 >= (data.get("total_count") or 0):
                    break


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reserve", nargs="*", default=[])
    args = ap.parse_args()
    run(MAIN + list(args.reserve))
    # one retry pass for failed cells
    run(MAIN + list(args.reserve))
    print("DONE", now(), flush=True)


if __name__ == "__main__":
    main()
