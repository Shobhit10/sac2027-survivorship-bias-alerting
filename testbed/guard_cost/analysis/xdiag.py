"""C7 post-hoc diagnostic [post hoc, not in the protocol]: does obligation X explain v2c's Unknown at churn 0?

Re-creates the deterministic exporter world of a run (harness/exporter.py, same cell.json incl. t0 and seed), and for
every v2c evaluation in the soak checks obligation X on every destination bucket series of the catalogue pods:
Delta = 0 or min * (n - 1) >= 1.1000001 * Delta over the samples in (t - 120 s, t]. Scrape instants are approximated
by a fixed per-pod offset in [0, s) (Prometheus spreads targets by a hash; the exact offsets were not recorded), so the
result is an approximation of what the engine saw. Reports the share of evaluations with an X violation and its overlap
with the recorded suff = 0 evaluations.
  python xdiag.py <run dir>
"""
import json
import math
import os
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "harness"))
import exporter  # noqa: E402


def main(d):
    cell = json.load(open(os.path.join(d, "cell.json")))
    meta = json.load(open(os.path.join(d, "meta.json")))
    s = meta["cell"]["s"]
    endc = json.load(open(os.path.join(d, "end_C.json")))
    suff = [(float(t), float(v)) for t, v in endc["range"]["paperS:catalogue_suff"][0]["values"]]
    w = exporter.World(cell, 1)
    viol_steps, both, only_x, only_s = 0, 0, 0, 0
    detail = []
    for t, v in suff:
        w.advance(t)
        bad = []
        for p in list(w.pods.values()):
            if p.kind != "catalogue":
                continue
            off = (zlib.crc32(p.name.encode()) % (1000 * s)) / 1000.0
            taus = []
            k = 0
            while True:
                tau = math.floor((t - off) / s) * s + off - k * s
                if tau <= t - 120:
                    break
                if tau >= p.created:
                    taus.append(tau)
                k += 1
            taus.sort()
            for src, code, share in exporter.COMBOS:
                if share is None:
                    share = 0.8 * (w.e if code == "503" else (1 - w.e))
                rate = p.rate * share
                for j, le in enumerate(w.les):
                    xs = []
                    for tau in taus:
                        eh, ef = w.exposure(p, tau)
                        if math.floor(rate * (eh + ef) + p.phase) < 1:
                            continue          # series not exposed yet
                        xs.append(math.floor(rate * (w.F["h"][j] * eh + w.F["f"][j] * ef) + p.phase))
                    n = len(xs)
                    if n < 2:
                        continue
                    dlt = max(xs) - min(xs)
                    if dlt > 0 and min(xs) * (n - 1) < 1.1000001 * dlt:
                        bad.append((p.name, src, code, le, xs))
        xv = bool(bad)
        sv = v == 0
        viol_steps += xv
        both += xv and sv
        only_x += xv and not sv
        only_s += sv and not xv
        if bad:
            detail.append({"t": t, "suff": v, "n_bad": len(bad), "example": bad[:3]})
    n = len(suff)
    out = {"run": os.path.basename(d), "steps": n, "x_violation_steps": viol_steps, "suff0_steps":
           sum(1 for _, v in suff if v == 0), "both": both, "x_only": only_x, "suff0_only": only_s,
           "detail": detail[:20]}
    print(json.dumps({k: v for k, v in out.items() if k != "detail"}))
    return out


if __name__ == "__main__":
    res = [main(d) for d in sys.argv[1:]]
    if len(sys.argv) > 1:
        json.dump(res, open(os.path.join(os.path.dirname(sys.argv[1]), "..", "..", "xdiag.json"), "w"), indent=1)
