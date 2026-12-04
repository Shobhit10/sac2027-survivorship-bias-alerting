"""Sample-size planning for C1 (PROTOCOL.md §3.3). Uses only frame stratum sizes and ASSUMED planning values (no
outcome of any sample rule). Expected 95 % half-widths (normal approximation, linearisation, fpc) of the unit-level
precision and recall of v1.6.1 (declared) for candidate allocations and scenarios.

    python -B plan.py   # -> frame/PLAN.json
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = json.loads((HERE / "frame" / "FRAME_SUMMARY.json").read_text(encoding="utf-8"))["strata"]
ST = list(S)
N = {s: S[s]["units"] for s in ST}
# scenario: (in-model rate q_h, P(hazard | in model) p_h); S1/S2 flagged, S3-S5 not (S5 = unsupported abstains)
SCEN = {
    "central": {"S1_flagged_witnessed": (.95, .92), "S2_flagged_unconfirmed": (.85, .5), "S3_conditional": (.9, .1),
                "S4_not_flagged": (.9, .02), "S5_unsupported": (.2, .4)},
    "pessimistic": {"S1_flagged_witnessed": (.95, .85), "S2_flagged_unconfirmed": (.85, .5),
                    "S3_conditional": (.9, .2), "S4_not_flagged": (.9, .04), "S5_unsupported": (.2, .5)},
    "optimistic": {"S1_flagged_witnessed": (.95, .96), "S2_flagged_unconfirmed": (.85, .6), "S3_conditional": (.9, .05),
                   "S4_not_flagged": (.9, .01), "S5_unsupported": (.2, .3)},
}
FLAG = {"S1_flagged_witnessed", "S2_flagged_unconfirmed"}
ALLOC = {
    "A250": {"S1_flagged_witnessed": 80, "S2_flagged_unconfirmed": 50, "S3_conditional": 20, "S4_not_flagged": 80,
             "S5_unsupported": 20},
    "A300": {"S1_flagged_witnessed": 95, "S2_flagged_unconfirmed": 60, "S3_conditional": 25, "S4_not_flagged": 95,
             "S5_unsupported": 25},
    "A350": {"S1_flagged_witnessed": 110, "S2_flagged_unconfirmed": 65, "S3_conditional": 25, "S4_not_flagged": 125,
             "S5_unsupported": 25},
    "A350b": {"S1_flagged_witnessed": 100, "S2_flagged_unconfirmed": 60, "S3_conditional": 30, "S4_not_flagged": 135,
              "S5_unsupported": 25},
}


def hw(alloc, sc):
    # totals: T = sum N q p (flagged strata) ; F = sum N q (flagged) ; B = sum N q p (unflagged strata)
    T = sum(N[s] * sc[s][0] * sc[s][1] for s in FLAG)
    F = sum(N[s] * sc[s][0] for s in FLAG)
    B = sum(N[s] * sc[s][0] * sc[s][1] for s in ST if s not in FLAG)
    P, R = T / F, T / (T + B)
    vP = vR = 0.0
    for s in ST:
        q, p = sc[s]
        n = alloc[s]
        fpc = 1 - n / N[s]
        if s in FLAG:
            # linearised precision: z = in-model * (hazard - P)
            m2 = q * ((1 - P) ** 2 * p + P ** 2 * (1 - p))
            mu = q * (p - P)
            vP += N[s] ** 2 * fpc * (m2 - mu ** 2) / n / F ** 2
            # recall: z = hazard*in-model*(flag - R) with flag = 1
            m2r, mur = q * p * (1 - R) ** 2, q * p * (1 - R)
        else:
            m2r, mur = q * p * R ** 2, -q * p * R
        vR += N[s] ** 2 * fpc * (m2r - mur ** 2) / n / (T + B) ** 2
    return P, 1.96 * vP ** .5, R, 1.96 * vR ** .5


def main():
    out = {"N_units": N, "scenarios": SCEN, "allocations": ALLOC, "results": {}}
    for an, al in ALLOC.items():
        for sn, sc in SCEN.items():
            P, hp, R, hr = hw(al, sc)
            out["results"][f"{an}|{sn}"] = {"n": sum(al.values()), "precision": round(P, 3), "hw_precision": round(hp, 3),
                                           "recall": round(R, 3), "hw_recall": round(hr, 3)}
            print(f"{an:6s} n={sum(al.values())} {sn:11s} P={P:.3f} ±{hp:.3f}  R={R:.3f} ±{hr:.3f}")
    (HERE / "frame" / "PLAN.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
