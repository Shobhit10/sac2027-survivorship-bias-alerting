"""Upsert C4 evidence records: python -B c4/rec.py < records.json   (a JSON list of objects keyed by sample_id).
Fields: sample_id, tier (B1|B2|B3|none), refs (list of 'URL#Lx — fact'), a, b, c (yes|no|unknown), d, e, cls
(supported|contradicted|unknown), reason, option (yes|no|n/a), cluster_dependent (yes|no), recording (yes|no), notes."""
from __future__ import annotations

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
P = HERE / "evidence.jsonl"
REQ = {"sample_id", "tier", "refs", "a", "b", "c", "d", "e", "cls", "reason"}
CLS = {"supported", "contradicted", "unknown"}


def main():
    new = json.loads(sys.stdin.read())
    cur = {}
    if P.exists():
        for l in P.read_text(encoding="utf-8").splitlines():
            if l.strip():
                r = json.loads(l)
                cur[r["sample_id"]] = r
    for r in new:
        miss = REQ - set(r)
        assert not miss, (r.get("sample_id"), miss)
        assert r["cls"] in CLS and r["c"] in {"yes", "no", "unknown"}, r["sample_id"]
        assert r["tier"] in {"B1", "B2", "B3", "none"}, r["sample_id"]
        r.setdefault("option", "n/a")
        r.setdefault("cluster_dependent", "no")
        r.setdefault("recording", "no")
        r.setdefault("notes", "")
        cur[r["sample_id"]] = r
    P.write_text("".join(json.dumps(cur[k], ensure_ascii=False) + "\n" for k in sorted(cur)), encoding="utf-8")
    print(len(cur), "records")


if __name__ == "__main__":
    main()
