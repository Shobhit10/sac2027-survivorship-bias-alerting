"""C7 rule sets (a)-(e) for one grid cell, derived from the frozen guard files by checked text substitution.

Sources (copied read-only into ..\\src_rules, SHA-256 asserted here):
  v2c_paper-s-rq4.rules.yml              A045E80C...0786  (rq5_remedies\\guard_contract\\v2c\\rules)
  locked_v1.1_paper-s-rq4.rules.yml      DBE9540B...6262  (testbed\\main\\locked\\paper-s-rq4.rules.yml)

The synthetic workload reuses the study's metric names and labels (namespace sock-shop, workload catalogue, pods
catalogue-<rs>-<5>, job istio-pods-by-annotation, kube-state-metrics), so every selector stays verbatim. Only the
constants that encode the study's 5 s scrape / 30 s evaluation / 13-bucket layout are re-parameterised, each with an
asserted occurrence count (PROTOCOL.md section 3.3):
  coverage  ">= 22)"            -> floor(11/12 * 120 / s)       (locked suff + missing_count; v2c missing_count)
  freshness "<= 10)"            -> 2 s                           (v2c: time() - timestamp(up))
  start     "[15s] offset 2m"   -> [3 s] offset 2m              (v2c)
  layout    ">= 13)"            -> B                             (v2c: count without(le) per combination)
  horizon   "[2m15s]"           -> [120 + 3 s]                  (v2c: resets)
  hold      "[90s]"             -> [3 I]                         (both: M = 3 evaluations)
  group     "interval: 30s"     -> I
The four non-guard alerts (paperS_H3q_dest, _H3q_src, _H2_gate, _kff5m) are removed from the guard groups; H3q_dest is
rule set (a), the other three are part of rule set (d). Everything else (latch, hold, Unknown, insufficient, records,
order) is byte-identical to the source file.

  python gen_rules.py --out DIR --s 15 --i 15 --b 20 --n 200      (writes the four files and prints their hashes)
"""
import argparse
import hashlib
import math
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("C7_SRC_RULES", os.path.join(HERE, "..", "src_rules"))
V2C_FILE, V2C_SHA = "v2c_paper-s-rq4.rules.yml", "A045E80CA9E5741AB3195032CEA3A65423F9258A321172F99ED254F11E160786"
LCK_FILE, LCK_SHA = "locked_v1.1_paper-s-rq4.rules.yml", "DBE9540B01D889FBC67D53F1BECDCD0E0F395D74DE28023BA3C7C8FFEC856262"
NON_GUARD = ("paperS_H3q_dest", "paperS_H3q_src", "paperS_H2_gate", "paperS_kff5m")
RE_POD = 'catalogue-[0-9a-z]+-[0-9a-z]{5}'
BK = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",'
      'destination_workload_namespace="sock-shop",reporter="destination"}')
BKP = ('istio_request_duration_milliseconds_bucket{destination_workload="catalogue",destination_workload_namespace='
       f'"sock-shop",reporter="destination",namespace="sock-shop",pod=~"{RE_POD}"}}')
READY = f'(kube_pod_status_ready{{namespace="sock-shop",pod=~"{RE_POD}",condition="true"}} == 1)'
UP = f'(up{{job="istio-pods-by-annotation",namespace="sock-shop",pod=~"{RE_POD}"}} == 1)'
REQ = 'istio_requests_total{destination_workload="catalogue",destination_workload_namespace="sock-shop",reporter="destination"'


def sha(b):
    return hashlib.sha256(b).hexdigest().upper()


def load(name, want):
    b = open(os.path.join(SRC, name), "rb").read()
    assert sha(b) == want, f"{name} changed: {sha(b)}"
    return b.decode("utf-8")


def cov_n(s):
    return math.floor(11 / 12 * 120 / s + 1e-9)


def split_rules(text):
    """Return (head, [rule blocks]) where each block starts with '  - record:' or '  - alert:'."""
    lines = text.split("\n")
    idx = [i for i, l in enumerate(lines) if l.startswith("  - record:") or l.startswith("  - alert:")]
    head = "\n".join(lines[:idx[0]])
    blocks = ["\n".join(lines[a:b]) for a, b in zip(idx, idx[1:] + [len(lines)])]
    return head, blocks


def block_name(b):
    return b.split("\n")[0].split(":", 1)[1].strip()


def sub(text, old, new, count):
    n = text.count(old)
    assert n == count, f"expected {count} x {old!r}, found {n}"
    return text.replace(old, new)


def guard_group(kind, s, i, b):
    """kind 'v2c' or 'locked' -> (yaml text, list of rule names)."""
    if kind == "v2c":
        t = load(V2C_FILE, V2C_SHA)
        t = sub(t, "[90s]", f"[{3 * i}s]", 2)                 # hold window first (3 s can equal 90)
        t = sub(t, ">= 22)", f">= {cov_n(s)})", 1)            # missing_count diagnostic
        t = sub(t, "})) <= 10)", "})) <= %d)" % (2 * s), 1)      # freshness of the pod's last attempt
        t = sub(t, "[15s] offset 2m", f"[{3 * s}s] offset 2m", 1)
        t = sub(t, ">= 13)", f">= {b})", 1)
        t = sub(t, "[2m15s]", f"[{120 + 3 * s}s]", 1)
        name = "paper-s-v2c"
    else:
        t = load(LCK_FILE, LCK_SHA)
        t = sub(t, ">= 22)", f">= {cov_n(s)})", 2)            # missing_count diagnostic + suff coverage clause
        t = sub(t, "[90s]", f"[{3 * i}s]", 2)
        name = "paper-s-locked"
    t = sub(t, "  interval: 30s", f"  interval: {i}s", 1)
    t = sub(t, "- name: paper-s-rq4\n", f"- name: {name}\n", 1)
    head, blocks = split_rules(t)
    kept = [x for x in blocks if block_name(x) not in NON_GUARD]
    assert len(blocks) - len(kept) == 4
    first = head.split("\n")[0]
    head = head.replace(first, f"# C7 {kind} guard group (gen_rules.py: s={s}s I={i}s B={b} cov={cov_n(s)}); source: {first[2:]}", 1)
    out = head + "\n" + "\n".join(x.rstrip("\n") for x in kept) + "\n"
    return out, [block_name(x) for x in kept]


def extract_alert(name):
    _, blocks = split_rules(load(V2C_FILE, V2C_SHA))
    return [x for x in blocks if block_name(x) == name][0].rstrip("\n")


def public_group(i):
    rules = [
        extract_alert("paperS_H3q_dest"),
        "  - record: pub:catalogue_rps\n"
        f"    expr: sum(rate({REQ}}}[2m]))",
        "  - alert: Pub_error_ratio\n"
        f"    expr: (sum(rate({REQ},response_code=~\"5..\"}}[2m])) or on() vector(0)) / sum(rate({REQ}}}[2m])) > 0.05\n"
        "    for: 2m\n    labels:\n      severity: none\n      rule_id: P-err",
        "  - alert: Pub_target_down\n"
        "    expr: up{job=\"istio-pods-by-annotation\",namespace=\"sock-shop\"} == 0\n"
        "    for: 5m\n    labels:\n      severity: none\n      rule_id: P-down",
    ]
    return ("# C7 rule set (a): public-shape rules (plain pooled p99 alert verbatim from the v2c file, request-rate "
            "record, error-ratio alert, target-down alert)\ngroups:\n- name: public\n"
            f"  interval: {i}s\n  rules:\n" + "\n".join(rules) + "\n")


def baselines_group(s, i, n):
    gate = math.ceil(0.75 * n)
    h2 = extract_alert("paperS_H2_gate")
    h2 = sub(h2, "== 1) >= 3)", f"== 1) >= {gate})", 1)
    gap = f"count({READY} unless on(pod) {UP})"
    cond = f"(histogram_quantile(0.99, sum by (le) (rate({BK}[2m]))) > 150)"
    rules = [
        extract_alert("paperS_H3q_src"),
        h2,
        extract_alert("paperS_kff5m"),
        "  - alert: Bl_oracle_gap\n"
        f"    expr: {gap} > 0\n"
        "    for: 1m\n    labels:\n      severity: info\n      rule_id: B-oracle-gap",
        "  - alert: Bl_coverage_low\n"
        f"    expr: {READY} unless on(pod) (min by (pod) (count_over_time({BKP}[2m])) >= {cov_n(s)})\n"
        "    labels:\n      severity: info\n      rule_id: B-coverage",
        "  - alert: Bl_cov_latch\n"
        "    expr: |-\n"
        f"      {cond}\n"
        "      or on() (\n"
        "        max(ALERTS{alertname=\"Bl_cov_latch\",alertstate=\"firing\"})\n"
        f"        and on() ({gap} > 0)\n"
        "      )\n"
        "    for: 2m\n    labels:\n      severity: none\n      rule_id: B-cov-latch",
    ]
    return ("# C7 rule set (d): matched-information baselines (source SLI, count gate at ceil(0.75 N), keep_firing_for 5m "
            "verbatim from the v2c file; oracle-aware gap alert; per-target coverage alert; coverage-gated keep-firing)\n"
            f"groups:\n- name: baselines\n  interval: {i}s\n  rules:\n" + "\n".join(rules) + "\n")


def rule_exprs(text):
    """{rule name: expr} from a rules file written by this module (single-line or block-scalar `expr`)."""
    _, blocks = split_rules(text)
    out = {}
    for b in blocks:
        lines = b.rstrip("\n").split("\n")
        name = block_name(b)
        for k, l in enumerate(lines):
            if l.startswith("    expr:"):
                v = l[len("    expr:"):].strip()
                if v in ("|-", "|"):
                    body = []
                    for m in lines[k + 1:]:
                        if m.startswith("      "):
                            body.append(m[6:])
                        else:
                            break
                    v = "\n".join(body)
                out[name] = v
                break
    return out


def write_all(out, s, i, b, n):
    os.makedirs(out, exist_ok=True)
    files = {"public.rules.yml": public_group(i), "baselines.rules.yml": baselines_group(s, i, n)}
    files["v2c.rules.yml"], v2c_names = guard_group("v2c", s, i, b)
    files["locked.rules.yml"], lck_names = guard_group("locked", s, i, b)
    hashes = {}
    for k, v in files.items():
        with open(os.path.join(out, k), "w", newline="\n", encoding="utf-8") as f:
            f.write(v)
        hashes[k] = sha(v.encode())
    return {"hashes": hashes, "v2c_rules": v2c_names, "locked_rules": lck_names, "cov_n": cov_n(s),
            "h2_gate": math.ceil(0.75 * n)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--s", type=int, required=True)
    ap.add_argument("--i", type=int, required=True)
    ap.add_argument("--b", type=int, required=True)
    ap.add_argument("--n", type=int, required=True)
    a = ap.parse_args()
    import json
    print(json.dumps(write_all(a.out, a.s, a.i, a.b, a.n), indent=1))
