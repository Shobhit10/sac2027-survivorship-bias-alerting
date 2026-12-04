"""Drill 2 rule files: cost-study rule sets (gen_rules.py, s=30 I=30 B=20 N=4 = the L1 probe cell's timing) plus the
candidate v2c-persist group, derived from the generated v2c group by checked text substitution.

  python make_rules.py --out ..\\rules

v2c-persist (deployable form = v2c with the four changes below; in the drill its records/alerts are renamed
paperS -> paperSP only so that both groups can run in one Prometheus without sharing ALERTS / record series):
  (1) latch:   self-reference ALERTS{latch,firing}  ->  last_over_time(paperSP:latch_state[15m]) == 1
  (2) record paperSP:latch_state right after the latch: 1 when the latch fired at this evaluation (fresh ALERTS sample
      only), explicit 0 when the guard deliberately releases (suff == 1 and onset condition false), else no sample
  (3) hold + record paperSP:hold_state: same construction with the hold's own release condition (M = 3 ok_suff)
  (4) Unknown: keyed on the persisted latch state instead of ALERTS; plus an amnesia clause (no remembered state
      within W and evidence insufficient -> Unknown)
Sufficiency (suff, ok_suff, slots_seen, missing ...) is byte-identical apart from the rename.
"""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
COST = os.path.normpath(os.path.join(HERE, "..", "..", "costs_v2c"))
os.environ["C7_SRC_RULES"] = os.path.join(COST, "src_rules")
sys.dont_write_bytecode = True          # never write __pycache__ into the read-only cost-study folder
sys.path.insert(0, os.path.join(COST, "harness"))
import gen_rules  # noqa: E402  (read-only import of the cost study's generator; asserts source hashes)

W = "15m"
P99 = ('histogram_quantile(0.99, sum by (le) (rate(istio_request_duration_milliseconds_bucket{destination_workload='
       '"catalogue",destination_workload_namespace="sock-shop",reporter="destination"}[2m])))')
LABELS = "    labels:\n      severity: none\n      experiment: paper-s-rq4\n      app: sock-shop\n"


def sha(t):
    return hashlib.sha256(t.encode()).hexdigest().upper()


def sub1(t, old, new):
    n = t.count(old)
    assert n == 1, (n, old[:80])
    return t.replace(old, new)


def persist(v2c):
    t = v2c
    n1, n2 = t.count("paperS:"), t.count("paperS_")
    t = t.replace("paperS:", "paperSP:").replace("paperS_", "paperSP_")
    t = sub1(t, "- name: paper-s-v2c\n", "- name: paper-s-v2c-persist\n")
    head, blocks = gen_rules.split_rules(t)
    names = [gen_rules.block_name(b) for b in blocks]
    out = []
    for b, nm in zip(blocks, names):
        b = b.rstrip("\n")
        if nm == "paperSP_latch":
            b = sub1(b, '        max(ALERTS{alertname="paperSP_latch",alertstate="firing"})\n',
                     f'        max(last_over_time(paperSP:latch_state[{W}]) == 1)\n')
            out.append(b)
            out.append(
                "  - record: paperSP:latch_state\n    expr: |-\n"
                '      (max(timestamp(ALERTS{alertname="paperSP_latch",alertstate="firing"}) >= time() - 1) * 0 + 1)\n'
                "      or on() (\n"
                "        max(0 * (paperSP:catalogue_suff == 1))\n"
                f"        unless on() ({P99} > 150)\n"
                "      )")
        elif nm == "paperSP_latch_hold":
            b = sub1(b, '        max(ALERTS{alertname="paperSP_latch_hold",alertstate="firing"})\n',
                     f'        max(last_over_time(paperSP:hold_state[{W}]) == 1)\n')
            out.append(b)
            out.append(
                "  - record: paperSP:hold_state\n    expr: |-\n"
                '      (max(timestamp(ALERTS{alertname="paperSP_latch_hold",alertstate="firing"}) >= time() - 1) * 0 + 1)\n'
                "      or on() (\n"
                "        max(0 * (count_over_time(paperSP:catalogue_ok_suff[90s]) == 3 and on() "
                "min_over_time(paperSP:catalogue_ok_suff[90s]) == 1))\n"
                f"        unless on() ({P99} > 150)\n"
                "      )")
        elif nm == "paperSP_unknown":
            b = sub1(b, '      max(ALERTS{alertname="paperSP_latch",alertstate="firing"})\n'
                        '      unless on() (paperSP:catalogue_suff == 1)\n',
                     f'      (max(last_over_time(paperSP:latch_state[{W}]) == 1) unless on() (paperSP:catalogue_suff == 1))\n'
                     f'      or on() (absent(last_over_time(paperSP:latch_state[{W}])) unless on() (paperSP:catalogue_suff == 1))\n')
            out.append(b)
        else:
            out.append(b)
    first = head.split("\n")[0]
    head = head.replace(first, "# Drill 2 v2c-persist candidate (make_rules.py; W=%s); derived from: %s" % (W, first[2:]), 1)
    return head + "\n" + "\n".join(out) + "\n", {"renamed_colon": n1, "renamed_underscore": n2}


def simple_latch_group():
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    info = gen_rules.write_all(a.out, 30, 30, 20, 4)
    v2c = open(os.path.join(a.out, "v2c.rules.yml"), encoding="utf-8").read()
    p, ren = persist(v2c)
    with open(os.path.join(a.out, "v2c_persist.rules.yml"), "w", newline="\n", encoding="utf-8") as f:
        f.write(p)
    info["hashes"]["v2c_persist.rules.yml"] = sha(p)
    info["persist_rename_counts"] = ren
    info["W"] = W
    json.dump(info, open(os.path.join(a.out, "RULES_MANIFEST.json"), "w"), indent=1)
    print(json.dumps(info, indent=1))


if __name__ == "__main__":
    main()
