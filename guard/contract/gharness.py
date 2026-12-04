"""Write promtool test files for one scenario family and variant, run promtool, parse the printed values."""
import os
import re
import subprocess
from pathlib import Path

from gsim import THETA, build_series, cmp_series

HERE = Path(__file__).resolve().parent
PROMTOOL = os.environ.get("PROMTOOL", "promtool")  # promtool 3.15.0
RULES = {"v1": HERE / "rules" / "v1_locked_paper-s-rq4.rules.yml", "v2": HERE / "rules" / "v2_paper-s-rq4.rules.yml",
         "v2b": HERE / "rules" / "v2b_paper-s-rq4.rules.yml"}
CHECKS = list(range(360, 1201, 30))
PROBE = ('label_replace(paperS:catalogue_suff, "k", "suff", "", "")'
         ' or label_replace(paperS:catalogue_p99_dest_ms, "k", "p99", "", "")'
         ' or label_replace(histogram_quantile(0.99, sum by (le) (rate(ref_istio_request_duration_milliseconds_bucket[2m]))), "k", "ref", "", "")'
         ' or label_replace(ALERTS{alertstate="firing"}, "k", "alert", "", "")')


CMP_PROBE = (' or label_replace(histogram_quantile(0.99, sum by (le) (rate(cmp_istio_request_duration_milliseconds_bucket[2m]))),'
             ' "k", "cmp", "", "")')


def write_test(path, variant, cases, with_cmp=False):
    """cases: list of (group_name, Scenario). with_cmp adds the complete-world D* series and probe."""
    lines = ["rule_files:", f"  - '{RULES[variant]}'", "evaluation_interval: 30s", "tests:"]
    for gi, (name, sc) in enumerate(cases):
        lines += [f"  - name: '{name}'", "    interval: 1s", "    input_series:"]
        for s, v in build_series(sc) + (cmp_series(sc) if with_cmp else []):
            lines += [f"      - series: '{s}'", f"        values: '{v}'"]
        lines.append("    promql_expr_test:")
        probe = PROBE + (CMP_PROBE if with_cmp else "") + f' or label_replace(vector({gi}), "k", "grp", "", "")'
        for t in CHECKS:
            lines += [f"      - expr: '{probe}'", f"        eval_time: {t}s",
                      "        exp_samples:", "          - labels: '{k=\"never\"}'", "            value: -1"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(path):
    p = subprocess.run([PROMTOOL, "test", "rules", str(path)], cwd=HERE, capture_output=True, text=True)
    return p.stdout + p.stderr


GROUP_RE = re.compile(r"^\s*name:\s*(.+?),\s*$", re.M)


def dur_s(s):
    tot = 0
    for n, u in re.findall(r"(\d+(?:\.\d+)?)(h|ms|m|s)", s):
        tot += float(n) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[u]
    return int(round(tot))


def parse(out, names):
    """-> {group_name: {t: {'suff','p99','ref','alerts'}}}; the group is identified by the k="grp" sample."""
    res = {}
    for em in re.finditer(r"time: ([0-9hms.]+),\s*\n\s*exp: [^\n]*\n\s*got: ([^\n]*)", out):
        t = dur_s(em.group(1))
        rec = {"suff": None, "p99": None, "ref": None, "cmp": None, "alerts": set()}
        gi = None
        for sm in re.finditer(r"\{([^{}]*)\}\s+([-+0-9.eEInfNa]+)", em.group(2)):
            labs = dict(re.findall(r'(\w+)="([^"]*)"', sm.group(1)))
            k, v = labs.get("k"), float(sm.group(2))
            if k in ("suff", "p99", "ref", "cmp"):
                rec[k] = v
            elif k == "alert":
                rec["alerts"].add(labs.get("alertname"))
            elif k == "grp":
                gi = int(v)
        if gi is None:
            raise ValueError("no group id in " + em.group(0)[:200])
        res.setdefault(names[gi], {})[t] = rec
    return res


def outcomes(rec):
    """Pre-registered outcome definitions (PREREG.md §2) for one group."""
    ts = sorted(rec)
    o = {}
    for alert, key in (("paperS_latch", "latch"), ("paperS_latch_hold", "hold"), ("paperS_H3q_dest", "plain")):
        fired = False
        fr = []
        for t in ts:
            r = rec[t]
            if alert in r["alerts"]:
                fired = True
            elif fired and r["ref"] is not None and r["ref"] > THETA:
                fr.append(t)
        o[key + "_fired"] = fired
        o[key + "_FR"] = fr
    fc = [t for t in ts if rec[t]["suff"] == 1 and rec[t]["ref"] is not None and rec[t]["ref"] > THETA
          and not (rec[t]["p99"] is not None and rec[t]["p99"] > THETA)]
    o["FC"] = fc
    o["FCstar"] = [t for t in ts if rec[t].get("cmp") is not None and rec[t]["suff"] == 1 and rec[t]["cmp"] > THETA
                   and not (rec[t]["p99"] is not None and rec[t]["p99"] > THETA)]
    o["hazard"] = bool(o["plain_FR"])
    o["suff0"] = [t for t in ts if rec[t]["suff"] == 0]
    o["unknown"] = [t for t in ts if "paperS_unknown" in rec[t]["alerts"]]
    healthy = [t for t in ts if rec[t]["ref"] is not None and not rec[t]["ref"] > THETA and t > 840]
    o["ref_healthy_from"] = healthy[0] if healthy else None
    for key, alert in (("latch", "paperS_latch"), ("hold", "paperS_latch_hold")):
        rel = [t for t in ts if t > 840 and alert not in rec[t]["alerts"]]
        o[key + "_released_at"] = rel[0] if rel else None
    o["n_checks"] = len(ts)
    return o
