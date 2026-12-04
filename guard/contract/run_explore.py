"""EXPLORATORY (post hoc, not pre-registered; GUARD_CONTRACT.md §Deviations D3): boundary tests for v2.

SDb       : liveness check for v2b: a healthy pod is deleted without loss (added after the v2b run, D4).
SD1 / SDs : the faulty pod(s) lose telemetry at 10 min and are deleted at 12 min + k without replacement
            (scale-down); REF stops the deleted replicas at deletion. Tests "departure inside the window".
NS        : at 10 min + k every pod's front-end traffic moves to a new label value (front-end-v2); on the faulty
            pods that new combination is never exposed (never-seen slot, violates H-seen).
python run_explore.py
"""
import sys

import run_all
from gsim import PODS0, Pod, Scenario, get_profile

A, B = PODS0["A"], PODS0["B"]


def scale_down(sid, prof, both):
    reps = ("A", "B") if both else ("B",)

    def f(k):
        sc = Scenario(sid, prof)
        t_del = 720 + k
        sc.pods = [Pod(PODS0[r], r, 0, end=t_del if r in reps else None, off=run_all.OFFS[r]) for r in "ABCD"]
        lost = {PODS0[r] for r in reps}
        sc.fail = lambda p, t: p.name in lost and t >= 600
        sc.ref_end = {r: t_del for r in reps}
        return sc
    return f


def never_seen(sid):
    fe_slow = get_profile("near1")["front-end"]

    def f(k):
        sc = Scenario(sid, "near1")
        tp = 600 + k
        sc.combos = {"front-end": 16.0, "orders": 4.0, "front-end-v2": 16.0}

        def dist(rep, combo, t):
            if combo == "front-end" and t >= tp:
                return "ZERO"
            if combo == "front-end-v2":
                if t < tp:
                    return "ZERO"
                return fe_slow if sc.faulty_at(rep, t) else None
            return None
        sc.dist_override = dist
        sc.expose = lambda p, c, le, t: not (p.name in (A, B) and c == "front-end-v2")
        return sc
    return f


def benign_scale_down(sid):
    """SDb (liveness of v2b): healthy pod D is deleted at 12 min + k without any loss; the fault persists on A, B."""
    def f(k):
        sc = Scenario(sid, "strong")
        t_del = 720 + k
        sc.pods = [Pod(PODS0[r], r, 0, end=t_del if r == "D" else None, off=run_all.OFFS[r]) for r in "ABCD"]
        sc.ref_end = {"D": t_del}
        return sc
    return f


run_all.FAMILIES.update({
    "SDb": (benign_scale_down("SDb"), run_all.PHASES),
    "SD1": (scale_down("SD1", "near1", False), run_all.PHASES),
    "SDs": (scale_down("SDs", "strong", True), run_all.PHASES),
    "NS": (never_seen("NS"), run_all.PHASES),
})

if __name__ == "__main__":
    sys.argv = [sys.argv[0]] + (sys.argv[1:] or ["SD1", "SDs", "NS"])
    run_all.main()
