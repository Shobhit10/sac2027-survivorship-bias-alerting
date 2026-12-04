"""Shared helpers for the pilot alert-rule corpus scripts.

All GitHub REST API calls go through the authenticated GitHub CLI (`gh api`),
read-only. File contents are downloaded from raw.githubusercontent.com at a
pinned commit SHA and verified against the git blob SHA from the tree API.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

PILOT_DIR = Path(__file__).resolve().parent.parent


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def gh_api(endpoint: str, retries: int = 3):
    """Read-only GET via the GitHub CLI; returns parsed JSON."""
    last = None
    for attempt in range(retries):
        proc = subprocess.run(["gh", "api", "-X", "GET", endpoint],
                              capture_output=True, text=True, encoding="utf-8")
        if proc.returncode == 0:
            return json.loads(proc.stdout)
        last = proc.stderr.strip()
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"gh api {endpoint} failed: {last}")


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def sha1_hex(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# Expression normalisation
# ---------------------------------------------------------------------------
_WORDCH = re.compile(r"[A-Za-z0-9_:.]")


def normalize_ws(expr: str) -> str:
    """Whitespace-canonical form of a PromQL expression.

    Outside string literals ("...", '...', `...`) and '#' comments, all
    whitespace is removed except that a single space is kept between two
    word characters ([A-Za-z0-9_:.]) so that e.g. `a and b` stays intact.
    Comments are dropped. String literal contents are kept verbatim.
    Thus `sum by (job) (x) > 0` and `sum by(job)(x)>0` normalise identically.
    Nothing other than whitespace/comments is changed (keyword case,
    parenthesisation and label order are preserved).
    """
    out = []
    i, n = 0, len(expr)
    pending_space = False
    while i < n:
        c = expr[i]
        if c in "\"'`":
            j = i + 1
            while j < n:
                if expr[j] == "\\" and c != "`":
                    j += 2
                    continue
                if expr[j] == c:
                    break
                j += 1
            lit = expr[i:j + 1]
            pending_space = False
            out.append(lit)
            i = j + 1
            continue
        if c == "#":
            while i < n and expr[i] != "\n":
                i += 1
            pending_space = True
            continue
        if c.isspace():
            pending_space = True
            i += 1
            continue
        if pending_space and out and _WORDCH.match(out[-1][-1]) and _WORDCH.match(c):
            out.append(" ")
        pending_space = False
        out.append(c)
        i += 1
    return "".join(out)


_DUR_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|y|w|d|h|m|s)")
_DUR_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}


def duration_seconds(value) -> float | None:
    """Parse a Prometheus duration ("1h30m", "5m", "0s"); None if absent/invalid."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    pos, total = 0, 0.0
    for m in _DUR_RE.finditer(s):
        if m.start() != pos:
            return None
        total += float(m.group(1)) * _DUR_UNITS[m.group(2)]
        pos = m.end()
    if pos != len(s):
        return None
    return total


def canonical_for(value) -> str:
    """Canonical `for` string used in lineage_key: seconds as an integer-ish
    string; an absent `for` is semantically 0s in Prometheus."""
    if value is None or str(value).strip() == "":
        return "0s"
    secs = duration_seconds(value)
    if secs is None:
        return "RAW:" + str(value).strip()
    return (f"{secs:g}s")


def lineage_key(expr: str, for_value, alert_name: str) -> str:
    return sha1_hex(normalize_ws(expr) + "\n" + canonical_for(for_value) + "\n" + alert_name)


def expr_family_key(expr: str) -> str:
    return sha1_hex(normalize_ws(expr))


def write_jsonl(path: Path, rows) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n")


def read_jsonl(path: Path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]
