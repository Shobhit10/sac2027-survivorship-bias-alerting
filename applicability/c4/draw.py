"""C4 draws (PROTOCOL_C4 §2).
    python -B c4/draw.py pilot    -> c4/pilot.csv   (5 development units, seed 4401, removed from the frame)
    python -B c4/draw.py sample   -> c4/sample.csv  (n = 100, systematic within explicit strata, seed 4402)
"""
from __future__ import annotations

import csv
import hashlib
import json
import pathlib
import random
import sys

HERE = pathlib.Path(__file__).resolve().parent
ALLOC = {"S1-N2": 24, "S2-github": 46, "S3-apa": 12, "S4-mixins": 12, "S5-kube-prometheus": 6}
SHAPE_ORDER = ["quantile", "ratio", "avg", "count", "sum", "other"]


def frame():
    return [r for r in csv.DictReader(open(HERE / "frame.csv", encoding="utf-8")) if r["accessible"] == "yes"]


def pilot():
    rng = random.Random(4401)
    rows = frame()
    out = []
    for h in sorted(ALLOC):
        units = sorted((r for r in rows if r["stratum"] == h), key=lambda r: r["key"])
        out.append(rng.choice(units))
    write(HERE / "pilot.csv", out)
    print([(r["stratum"], r["key"]) for r in out])


def sample():
    pil = {r["key"] for r in csv.DictReader(open(HERE / "pilot.csv", encoding="utf-8"))}
    rows = [r for r in frame() if r["key"] not in pil]
    rng = random.Random(4402)
    out, sizes = [], {}
    for h in sorted(ALLOC):
        units = [r for r in rows if r["stratum"] == h]
        units.sort(key=lambda r: (SHAPE_ORDER.index(r["shape"]), r["witness"],
                                  hashlib.sha256(f"4402:{r['key']}".encode()).hexdigest()))
        N, n = len(units), ALLOC[h]
        sizes[h] = N
        step = N / n
        start = rng.random() * step
        idx = [int(start + i * step) for i in range(n)]
        assert len(set(idx)) == n and max(idx) < N
        for j, i in enumerate(idx):
            u = dict(units[i])
            u["N_h"], u["n_h"], u["weight"] = N, n, N / n
            u["sample_id"] = f"{h.split('-')[0]}-{j + 1:02d}"
            out.append(u)
    write(HERE / "sample.csv", out)
    (HERE / "sample_sizes.json").write_text(json.dumps({"N_h": sizes, "n_h": ALLOC, "N": sum(sizes.values()),
                                                        "pilot_removed": sorted(pil)}, indent=1), encoding="utf-8")
    print(sizes, sum(sizes.values()))


def write(p, rows):
    with open(p, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    {"pilot": pilot, "sample": sample}[sys.argv[1]]()
