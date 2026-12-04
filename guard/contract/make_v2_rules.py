"""Build rules\\v2_paper-s-rq4.rules.yml from the byte-identical copy of the locked v1 rules.

Only two edits: (1) a learned slot-universe record `paperS:catalogue_slots_seen` is inserted before
`paperS:catalogue_suff`; (2) the expression of `paperS:catalogue_suff` is replaced by the v2 guard (PREREG.md §4).
Every alert text, record name and the group interval stay as locked, so the latch/hold/Unknown rules are unchanged.
"""
import hashlib
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
V1 = HERE / "rules" / "v1_locked_paper-s-rq4.rules.yml"
V2 = HERE / "rules" / "v2_paper-s-rq4.rules.yml"
V2B = HERE / "rules" / "v2b_paper-s-rq4.rules.yml"
V1_SHA = "DBE9540B01D889FBC67D53F1BECDCD0E0F395D74DE28023BA3C7C8FFEC856262"

POD = 'pod=~"catalogue-[0-9a-z]+-[0-9a-z]{5}"'
BK_COND = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",'
           'destination_workload_namespace="sock-shop",reporter="destination"}')
BK = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",'
      'destination_workload_namespace="sock-shop",reporter="destination",namespace="sock-shop",' + POD + '}')
UP = 'up{job="istio-pods-by-annotation",namespace="sock-shop",' + POD + '}'
EXP = 'kube_pod_status_ready{namespace="sock-shop",' + POD + ',condition="true"} == 1'
KSM = 'up{job="kube-state-metrics"}'
NBUCKETS = 13          # declared Istio bucket layout used by the testbed (1 ... 10000, +Inf)

SEEN = f"""  - record: paperS:catalogue_slots_seen
    expr: |-
      ((1 + 0 * {BK}) and on(pod) ({EXP}))
      or
      (paperS:catalogue_slots_seen and on(pod) ({EXP}))
"""

EVID = "\n".join([
    f"(({UP}) == 1)",
    f"and on(pod) ((time() - timestamp({UP})) <= 10)",
    f"and on(pod) (min_over_time({UP}[2m]) == 1)",
    f"and on(pod) (count_over_time({UP}[15s] offset 2m) >= 1)",
    f"and on(pod) group by (pod) ({BK})",
    f"and on(pod) group by (pod) (rate({BK}[2m]))",
    f"and on(pod) (min by (pod) (count without (le) ({BK})) >= {NBUCKETS})",
    f"unless on(pod) (count_over_time({BK}[2m]) != on(pod) group_left() count_over_time({UP}[2m]))",
    f"unless on(pod) (resets({BK}[2m]) > 0)",
    f"unless on(pod) (paperS:catalogue_slots_seen unless {BK})",
])

SUFF = "\n".join([
    "(",
    "  absent(",
    f"    ({EXP})",
    "    unless on(pod) (",
    "\n".join("      " + ln for ln in EVID.splitlines()),
    "    )",
    "  )",
    f"  and on() (count({EXP}) >= 1)",
    f"  and on() (count({KSM} == 1) >= 1)",
    f"  and on() (max(time() - timestamp({KSM})) <= 45)",
    f"  and on() absent(group by (pod) ({BK_COND}) unless on(pod) ({EXP}))",
    ")",
    "or on() vector(0)",
])

# v2b (GUARD_CONTRACT.md D4, post hoc after the exploratory SDs result): objects that left the expected set inside
# the last window keep a window obligation until W after their departure: every scrape attempt of theirs in the
# window succeeded and every slot of theirs was exposed at every such attempt.
EXP_W = 'kube_pod_status_ready{namespace="sock-shop",' + POD + ',condition="true"}'
DEP = f"((max_over_time({EXP_W}[2m]) == 1) unless on(pod) ({EXP}))"
BAD_DEP = (f"{DEP} and on(pod) ((min_over_time({UP}[2m]) < 1) "
           f"or (count_over_time({BK}[2m]) != on(pod) group_left() count_over_time({UP}[2m])))")
SUFF_B = SUFF.replace("  and on() (count(" + EXP + ") >= 1)",
                      "  and on() absent(" + BAD_DEP + ")\n  and on() (count(" + EXP + ") >= 1)", 1)
# v2b also widens the reset horizon to W + 15 s: a reset just before the window can make rate's zero-point clamp bind
SUFF_B = SUFF_B.replace(f"resets({BK}[2m])", f"resets({BK}[2m15s])", 1)


def main():
    raw = V1.read_bytes()
    assert hashlib.sha256(raw).hexdigest().upper() == V1_SHA, "v1 copy is not the locked file"
    txt = raw.decode("utf-8")
    m = re.search(r"  - record: paperS:catalogue_suff\n    expr: \|-\n((?:      .*\n)+)", txt)
    assert m, "suff record not found"
    new_suff = "  - record: paperS:catalogue_suff\n    expr: |-\n" + "".join("      " + ln + "\n" for ln in SUFF.splitlines())
    out = txt[:m.start()] + SEEN + new_suff + txt[m.end():]
    out = out.replace("# RQ4 v1.1 rules", "# G-guard v2 (rq5_remedies/guard_contract/make_v2_rules.py) derived from the locked RQ4 v1.1 rules", 1)
    V2.write_text(out, encoding="utf-8", newline="\n")
    print("wrote", V2, hashlib.sha256(V2.read_bytes()).hexdigest().upper())
    assert SUFF_B != SUFF
    new_b = "  - record: paperS:catalogue_suff\n    expr: |-\n" + "".join("      " + ln + "\n" for ln in SUFF_B.splitlines())
    out_b = txt[:m.start()] + SEEN + new_b + txt[m.end():]
    out_b = out_b.replace("# RQ4 v1.1 rules", "# G-guard v2b (v2 + departed-object window obligation; make_v2_rules.py) derived from the locked RQ4 v1.1 rules", 1)
    V2B.write_text(out_b, encoding="utf-8", newline="\n")
    print("wrote", V2B, hashlib.sha256(V2B.read_bytes()).hexdigest().upper())


if __name__ == "__main__":
    main()
