"""E1 rule sets (PROTOCOL.md section 3), derived from the frozen v2c file through C7's generator (gen_rules.py,
copied unchanged, SHA-256 3403F1C8...) by checked text substitutions with asserted occurrence counts.

Files written for one cell (s = scrape interval, i = evaluation interval, b = bucket layout, n = pods):
  public.rules.yml  rule set (a), C7 public_group(i)                         -> instances A, A2 and every other
  v2c.rules.yml     C   v2c as frozen, C7 guard_group("v2c", s, i, b)
  cs.rules.yml      Cs  only paperS:eval_tick + paperS:catalogue_slots_seen (cost attribution; not a guard)
  od.rules.yml      Od  v2c without the five diagnostic records (no decision reads them)
  ob.rules.yml      Ob  v2c restricted to the deciding buckets S_theta = {l, u, u+, +Inf}
  oc.rules.yml      Oc  v2c with guard group interval 4i (hold window 3 x 4i), C7 guard_group("v2c", s, 4i, b)
  obc.rules.yml     Obc (b) + (c) + (d)

  python gen_rules_e1.py --out DIR --s 30 --i 30 --b 20 --n 100
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("C7_SRC_RULES", os.path.join(HERE, "src_rules"))
sys.path.insert(0, HERE)
import gen_rules as G  # noqa: E402  (C7, unchanged)

assert hashlib.sha256(open(os.path.join(HERE, "gen_rules.py"), "rb").read()).hexdigest().upper().startswith(
    "3403F1C8AD90B9C9"), "C7 gen_rules.py changed"

DIAG = ("paperS:catalogue_p99_src_ms", "paperS:catalogue_up_count", "paperS:catalogue_expected_count",
        "paperS:catalogue_coverage_min", "paperS:catalogue_missing_count")
THETA = 150.0
ISTIO19 = [0.5, 1, 5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000, 300000, 600000, 1800000,
           3600000]


def layout(b):
    """the exporter's bucket boundaries (exporter.layout), as the strings it emits."""
    if b == 20:
        les = ISTIO19
    elif b == 10:
        les = [1, 5, 10, 25, 50, 100, 250, 500, 1000]
    elif b == 40:
        les = [0.25]
        for x, y in zip(ISTIO19, ISTIO19[1:]):
            les += [x, float("%.3g" % math.sqrt(x * y))]
        les += [ISTIO19[-1], 7200000]
    else:
        raise ValueError(b)
    return [float(x) for x in les]


def s_theta(b):
    f = layout(b)
    lo = max(x for x in f if x < THETA)
    up = min(x for x in f if x >= THETA)
    nxt = min(x for x in f if x > up)
    return ["%g" % lo, "%g" % up, "%g" % nxt, "+Inf"]


def le_matcher(b):
    return 'le=~"%s"' % "|".join(x if x != "+Inf" else "[+]Inf" for x in s_theta(b))


def blocks_of(text):
    head, blocks = G.split_rules(text)
    return head, blocks


def join(head, blocks):
    return head + "\n" + "\n".join(x.rstrip("\n") for x in blocks) + "\n"


def drop_diag(text):
    head, blocks = blocks_of(text)
    kept = [x for x in blocks if G.block_name(x) not in DIAG]
    assert len(blocks) - len(kept) == len(DIAG), "expected to drop %d records" % len(DIAG)
    out = join(head, kept)
    for d in DIAG:
        assert d not in out.split("\n", 1)[1], "%s still referenced" % d
    return out


def only_slots(text):
    head, blocks = blocks_of(text)
    kept = [x for x in blocks if G.block_name(x) in ("paperS:eval_tick", "paperS:catalogue_slots_seen")]
    assert len(kept) == 2
    return join(head, kept)


def deciding_buckets(text, b, with_diag=True):
    """(b): add the S_theta matcher to every destination bucket selector; layout constant >= B -> >= |S_theta|."""
    m = le_matcher(b)
    bk = G.BK
    bkp = G.BKP
    assert bk.endswith('reporter="destination"}') and bkp.endswith('{5}"}')
    n_bk, n_bkp = text.count(bk), text.count(bkp)
    assert n_bk >= 5 and n_bkp >= 8, (n_bk, n_bkp)
    t = text.replace(bk, bk[:-1] + "," + m + "}")
    t = t.replace(bkp, bkp[:-1] + "," + m + "}")
    assert t.count(m) == n_bk + n_bkp
    t = G.sub(t, "})) >= %d)" % b, "})) >= %d)" % len(s_theta(b)), 1)
    # the source-side p99 (reporter="source") is not a destination selector and stays unchanged
    return t, {"bk": n_bk, "bkp": n_bkp, "matcher": m}


def rename_group(text, name):
    return G.sub(text, "- name: paper-s-v2c\n", "- name: %s\n" % name, 1)


def write_all(out, s, i, b, n):
    os.makedirs(out, exist_ok=True)
    v2c, names = G.guard_group("v2c", s, i, b)
    v2c4, _ = G.guard_group("v2c", s, 4 * i, b)
    files = {"public.rules.yml": G.public_group(i), "v2c.rules.yml": v2c}
    files["cs.rules.yml"] = rename_group(only_slots(v2c), "paper-s-v2c-slots")
    files["od.rules.yml"] = rename_group(drop_diag(v2c), "paper-s-v2c-od")
    ob, info_b = deciding_buckets(v2c, b)
    files["ob.rules.yml"] = rename_group(ob, "paper-s-v2c-ob")
    files["oc.rules.yml"] = rename_group(v2c4, "paper-s-v2c-oc")
    obc, _ = deciding_buckets(drop_diag(v2c4), b)
    files["obc.rules.yml"] = rename_group(obc, "paper-s-v2c-obc")
    hashes = {}
    for k, v in files.items():
        with open(os.path.join(out, k), "w", newline="\n", encoding="utf-8") as f:
            f.write(v)
        hashes[k] = hashlib.sha256(v.encode()).hexdigest().upper()
    return {"hashes": hashes, "s_theta": s_theta(b), "ob": info_b, "guard_interval_oc": 4 * i,
            "v2c_rules": names, "cov_n": G.cov_n(s)}


INSTANCES = {   # name -> rule files (all scrape the inventory)
    "A": ["public.rules.yml"], "A2": ["public.rules.yml"], "C": ["public.rules.yml", "v2c.rules.yml"],
    "Cs": ["public.rules.yml", "cs.rules.yml"], "Od": ["public.rules.yml", "od.rules.yml"],
    "Ob": ["public.rules.yml", "ob.rules.yml"], "Oc": ["public.rules.yml", "oc.rules.yml"],
    "Obc": ["public.rules.yml", "obc.rules.yml"],
}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--s", type=int, required=True)
    ap.add_argument("--i", type=int, required=True)
    ap.add_argument("--b", type=int, required=True)
    ap.add_argument("--n", type=int, required=True)
    a = ap.parse_args()
    print(json.dumps(write_all(a.out, a.s, a.i, a.b, a.n), indent=1))
