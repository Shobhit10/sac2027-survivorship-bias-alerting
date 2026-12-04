"""C7 calibration of the pre-stated memory model from the shakedown P0 (PROTOCOL.md 4.3).

RSS_peak(i) = a + b * head_series_peak(i) + q_i * bucket_series
a, b: least squares over (A0, A, D of P0a) and (A of P0b) using measured peak RSS and peak head series;
q_C, q_B: mean residual of C (P0a, P0b) and B (P0a) per bucket series (3 * B * N * (1 + churn * min(run, 3 h) / 60)).
  python calibrate.py ..\\results\\raw_p0\\summary_dir     (reads summary.json written by analyze.py)
"""
import json
import sys

HEAD_SPAN = 3 * 3600


def bucket_series(c):
    return 3 * c["B"] * c["N"] * (1 + c["churn"] * min(c["warm"] + c["soak"], HEAD_SPAN) / 60.0)


def main(path):
    runs = {r["run"]: r for r in json.load(open(path))}
    pa = next(v for k, v in runs.items() if k.startswith("P0a"))
    pb = next(v for k, v in runs.items() if k.startswith("P0b"))
    pts = [(pa["inst"][i]["head_series_max"], pa["inst"][i]["rss_max_mib"] * 2**20) for i in ("A0", "A", "D")]
    pts.append((pb["inst"]["A"]["head_series_max"], pb["inst"]["A"]["rss_max_mib"] * 2**20))
    n = len(pts)
    mx = sum(x for x, _ in pts) / n
    my = sum(y for _, y in pts) / n
    b = sum((x - mx) * (y - my) for x, y in pts) / sum((x - mx) ** 2 for x, _ in pts)
    a = my - b * mx

    def resid(run, i):
        s = run["inst"][i]
        return (s["rss_max_mib"] * 2**20 - a - b * s["head_series_max"]) / bucket_series(run["cell"])
    qc = [resid(pa, "C"), resid(pb, "C")]
    qb = [resid(pa, "B")]
    out = {"a": a, "b": b, "q": {"C": max(0.0, sum(qc) / len(qc)), "B": max(0.0, sum(qb) / len(qb))},
           "points": pts, "qC_each": qc, "qB_each": qb}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
