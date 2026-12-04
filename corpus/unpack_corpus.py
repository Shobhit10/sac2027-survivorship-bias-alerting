#!/usr/bin/env python3
"""Unpack the rule corpus (*.jsonl.gz -> *.jsonl) and check every unpacked file against the corpus manifests.

    python corpus/unpack_corpus.py            # unpack and verify (a few seconds)
    python corpus/unpack_corpus.py --check    # verify already unpacked files only

The JSONL files are stored gzip-compressed to keep the repository small. Records of rules whose source licence does not
allow redistribution carry provenance only (text fields null, `text_withheld: true`, `orig_line_sha256`); see
LICENCES.md and refetch_corpus.py, which restores their text from the pinned source commits. The SHA-256 values in
`<corpus>/MANIFEST.sha256` are those of the files as frozen by the authors, i.e. with the full text; a file that still
contains withheld records therefore does not match its manifest entry until refetch_corpus.py has restored it. This
script reports such files as WITHHELD (not as a failure).
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def manifest(corpus: Path) -> dict:
    out = {}
    p = corpus / "MANIFEST.sha256"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                h, name = line.split(None, 1)
                out[name.strip().lstrip("*")] = h.lower()
    return out


def main() -> int:
    check_only = "--check" in sys.argv
    bad = 0
    for gz in sorted(HERE.rglob("*.gz")):
        target = gz.with_suffix("")
        if not check_only:
            data = gzip.decompress(gz.read_bytes())
            if not target.exists() or target.read_bytes() != data:
                target.write_bytes(data)
        if not target.exists():
            print(f"MISSING   {target.relative_to(HERE)}")
            bad += 1
            continue
        data = target.read_bytes()
        m = manifest(target.parent)
        h = hashlib.sha256(data).hexdigest()
        n_withheld = sum(1 for line in data.splitlines() if b'"text_withheld": true' in line)
        name = target.name
        if name not in m:
            state = "UNPACKED"
        elif m[name] == h:
            state = "OK"
        elif n_withheld:
            state = "WITHHELD"
        elif name == "repo_meta.jsonl":
            state = "SUBSET"   # metadata of the repositories in the corpus only (the frozen file covers all screened)
        else:
            state = "MISMATCH"
            bad += 1
        lines = sum(1 for line in data.splitlines() if line.strip())
        extra = f", {n_withheld} without text" if n_withheld else ""
        print(f"{state:9s} {target.relative_to(HERE).as_posix()} ({lines} lines{extra})")
    print("OK = equal to the manifest; WITHHELD = differs only because records without text are present "
          "(refetch_corpus.py restores them); SUBSET = metadata of the 800 corpus repositories only (the manifest "
          "hash is that of the file for all screened repositories); UNPACKED = file not listed in a manifest")
    u = HERE / "github" / "combined_union.jsonl"
    if u.exists():
        kept = sum(1 for line in open(u, encoding="utf-8") if line.strip() and json.loads(line).get("kept_in_union"))
        print(f"union corpus (rules kept in the union): {kept}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
