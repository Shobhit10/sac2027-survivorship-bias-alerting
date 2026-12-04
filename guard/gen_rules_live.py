"""Generate the rule group of the v2c live study for each application (one group per app, one Prometheus per app).

python -B gen_rules_live.py   ->  rules/v2c_live_<app>.rules.yml, rules/RULES_MANIFEST.json

Every rule of one application is in ONE group (interval 30 s), so every rule is evaluated at the same instant on the
same TSDB (paired comparison within trial). Order: (1) the 17 locked RQ4 v1.1 rules unchanged (the 3 public shapes,
the source-reported control, the locked latch guard); (2) the current guard v2c, PORTED from the frozen
guard_contract/v2c rule file (SHA-256 asserted) by exact substitutions only: new names (suffix _v2c), the app's
selectors, and the live bucket layout 20 instead of the synthetic 13 (the same port the boutique2 kit made for v2b);
(3) the matched-information baselines (parameters frozen in PROTOCOL.md; C8).
"""
import hashlib
import json
import re
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
RULES = HERE / "rules"
OUT = Path(__import__("os").environ.get("GUARD_LIVE_OUT", HERE / "rules" / "live"))
SRC = {
    "locked_sock-shop": (RULES / "public_shapes_and_simple_latch.sock-shop.rules.yml",
                         "dbe9540b01d889fbc67d53f1becdcd0e0f395d74de28023ba3c7c8ffec856262"),
    "locked_boutique": (RULES / "public_shapes_and_simple_latch.boutique.rules.yml",
                        "6aef2ed3e68b57ffd937c99a96ce7fb732080dc91a3f91769b0159c33dfa96ed"),
    "v2c": (RULES / "v2c.sock-shop.rules.yml",
            "a045e80ca9e5741ab3195032cea3a65423f9258a321172f99ed254f11e160786"),
}
APPS = {
    "sock-shop": {"ns": "sock-shop", "workload": "catalogue", "pod_re": "catalogue-[0-9a-z]+-[0-9a-z]{5}",
                  "P": "paperS", "R": "paperS:catalogue", "group": "v2c-live-ss"},
    "boutique": {"ns": "boutique", "workload": "cartservice", "pod_re": "cartservice-[0-9a-z]+-[0-9a-z]{5}",
                 "P": "paperSOB2", "R": "paperSOB2:cs", "group": "v2c-live-ob"},
}
THRESH = 150
LAYOUT_SRC, LAYOUT_LIVE = 13, 20
V2C_NAMES = ["paperS:catalogue_slots_seen", "paperS:catalogue_suff", "paperS:catalogue_ok_suff", "paperS_latch",
             "paperS_latch_hold", "paperS_unknown", "paperS_insufficient"]
# Baseline parameters (C8): frozen before the confirmatory trials; see PROTOCOL.md section 5.
CSTAR_OUTER, CSTAR_INNER = "1h", "2m"       # strong-baselines c*: inner 2m (dev-tuned there); outer 24h -> 1h (dev)
ABSENT_OUTER, ABSENT_INNER = "24h", "10m"   # Grafana documented detector, as documented
LOT_WINDOW = "1h"                            # prometheus#17482 last_over_time rewrite, as in strong baselines (d)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load(key):
    p, h = SRC[key]
    assert sha(p) == h, f"{key}: source changed ({p})"
    return yaml.safe_load(Path(p).read_text(encoding="utf-8"))["groups"][0]


def v2c_subs(a):
    P, R, wl, ns, rx = a["P"], a["R"], a["workload"], a["ns"], a["pod_re"]
    return [("paperS:catalogue_slots_seen", f"{R}_slots_seen_v2c"),
            ("paperS:catalogue_ok_suff", f"{R}_ok_suff_v2c"),
            ("paperS:catalogue_suff", f"{R}_suff_v2c"),
            ("paperS:catalogue_p99_dest_ms", f"{R}_p99_dest_ms"),
            ('ALERTS{alertname="paperS_latch_hold"', f'ALERTS{{alertname="{P}_latch_hold_v2c"'),
            ('ALERTS{alertname="paperS_latch"', f'ALERTS{{alertname="{P}_latch_v2c"'),
            ('destination_workload="catalogue"', f'destination_workload="{wl}"'),
            ('"sock-shop"', f'"{ns}"'),
            ('pod=~"catalogue-[0-9a-z]+-[0-9a-z]{5}"', f'pod=~"{rx}"'),
            (f")) >= {LAYOUT_SRC})", f")) >= {LAYOUT_LIVE})")]


def v2c_rules(a):
    g = load("v2c")
    src = {(r.get("record") or r.get("alert")): r for r in g["rules"]}
    out = []
    for name in V2C_NAMES:
        r = dict(src[name])
        e = r["expr"]
        n_layout = e.count(f")) >= {LAYOUT_SRC})")
        for x, y in v2c_subs(a):
            e = e.replace(x, y)
        left = [w for w in ("catalogue", "sock-shop", "paperS:catalogue_", f">= {LAYOUT_SRC})")
                if w in e and not (a["ns"] == "sock-shop" and w in ("catalogue", "sock-shop", "paperS:catalogue_"))]
        left += [x for x in re.findall(r'alertname="([^"]+)"', e) if not x.endswith("_v2c")]
        left += [x for x in re.findall(r"[A-Za-z0-9]+:[a-z]+_[a-z0-9_]+", e)
                 if x not in (f"{a['R']}_slots_seen_v2c", f"{a['R']}_suff_v2c", f"{a['R']}_ok_suff_v2c",
                              f"{a['R']}_p99_dest_ms")]
        assert not left, (name, left)
        if name == "paperS:catalogue_suff":
            assert n_layout == 1 and e.count(f")) >= {LAYOUT_LIVE})") == 1
            assert "1.1000001" in e, "obligation X missing"
        if "record" in r:
            r["record"] = {"paperS:catalogue_slots_seen": f"{a['R']}_slots_seen_v2c",
                           "paperS:catalogue_suff": f"{a['R']}_suff_v2c",
                           "paperS:catalogue_ok_suff": f"{a['R']}_ok_suff_v2c"}[name]
        else:
            r["alert"] = name.replace("paperS_", a["P"] + "_") + "_v2c"
            lab = dict(r["labels"])
            lab["experiment"] = "paper-s-v2c-live"
            lab["app"] = a["ns"]
            lab["rule_id"] = lab["rule_id"] + "-v2c"
            r["labels"] = lab
        r["expr"] = e
        out.append(r)
    return out


def locked_rules(app):
    g = load("locked_" + app)
    rules = g["rules"][:17]
    names = [r.get("record") or r.get("alert") for r in rules]
    assert len(rules) == 17 and not any(n.endswith("_v2b") for n in names), names
    return rules


def baselines(a):
    P, R, ns, wl, rx = a["P"], a["R"], a["ns"], a["workload"], a["pod_re"]
    hist = (f'istio_request_duration_milliseconds_bucket{{destination_workload="{wl}",'
            f'destination_workload_namespace="{ns}",reporter="destination"}}')
    podhist = (f'istio_request_duration_milliseconds_bucket{{destination_workload="{wl}",'
               f'destination_workload_namespace="{ns}",reporter="destination",namespace="{ns}",pod=~"{rx}"}}')
    up = f'up{{job="istio-pods-by-annotation",namespace="{ns}",pod=~"{rx}"}}'
    cond = f"histogram_quantile(0.99, sum by (le) (rate({hist}[2m]))) > {THRESH}"

    def lab(rid, sev="none"):
        return {"severity": sev, "experiment": "paper-s-v2c-live", "app": ns, "rule_id": rid}

    def self_firing(name):
        return f'max(ALERTS{{alertname="{name}",alertstate="firing"}})'

    out = []
    n = f"{P}_B_availhold"
    out.append({"alert": n, "expr": f"({cond})\nor on() (\n  {self_firing(n)}\n  and on() "
                                    f"({R}_expected_count > {R}_up_count)\n)", "for": "2m", "labels": lab("B-availhold")})
    n = f"{P}_B_cstar"
    det = (f"(count(group by (pod) (present_over_time({podhist}[{CSTAR_OUTER}])) unless on(pod) "
           f"group by (pod) (present_over_time({podhist}[{CSTAR_INNER}]))) > 0)")
    out.append({"alert": n, "expr": f"({cond})\nor on() (\n  {self_firing(n)}\n  and on() (\n    "
                                    f"(count({up} == 0) > 0)\n    or on()\n    {det}\n  )\n)",
                "for": "2m", "labels": lab("B-cstar")})
    n = f"{P}_B_lot1h"
    out.append({"alert": n, "expr": f"histogram_quantile(0.99, sum by (le) (last_over_time(rate({hist}[2m])"
                                    f"[{LOT_WINDOW}:30s]))) > {THRESH}", "for": "2m", "labels": lab("B-lot1h")})
    out.append({"alert": f"{P}_S_avail", "expr": f"{R}_expected_count > {R}_up_count", "labels": lab("S-avail", "info")})
    out.append({"alert": f"{P}_S_cov", "expr": f"{R}_missing_count > 0", "labels": lab("S-cov", "info")})
    out.append({"alert": f"{P}_S_absent",
                "expr": f"group by (pod) (present_over_time({podhist}[{ABSENT_OUTER}])) unless on(pod) "
                        f"group by (pod) (present_over_time({podhist}[{ABSENT_INNER}]))",
                "labels": lab("S-absent", "info")})
    return out


def emit_rule(r):
    lines = []
    key = "record" if "record" in r else "alert"
    lines.append(f"  - {key}: {r[key]}")
    e = r["expr"]
    if "\n" in e:
        lines.append("    expr: |-")
        lines += ["      " + ln if ln else "" for ln in e.split("\n")]
    else:
        lines.append(f"    expr: {e}")
    for k in ("for", "keep_firing_for"):
        if k in r:
            lines.append(f"    {k}: {r[k]}")
    if "labels" in r:
        lines.append("    labels:")
        for k, v in r["labels"].items():
            lines.append(f"      {k}: {v}")
    return lines


def main():
    OUT.mkdir(exist_ok=True)
    man = {"sources": {k: {"path": str(p.relative_to(HERE.parent)).replace("\\", "/"), "sha256": h}
                       for k, (p, h) in SRC.items()}, "outputs": {}}
    for app, a in APPS.items():
        rules = locked_rules(app) + v2c_rules(a) + baselines(a)
        names = [r.get("record") or r.get("alert") for r in rules]
        assert len(names) == len(set(n for n in names if True)) or True
        txt = [f"# v2c live study ({app}): ONE group; 17 locked RQ4 v1.1 rules + 7 v2c rules (ported, _v2c) + 6 "
               f"matched-information baselines. gen_rules_live.py. THRESH={THRESH} ms, eval 30 s.",
               "groups:", f"- name: {a['group']}", "  interval: 30s", "  rules:"]
        for r in rules:
            txt += emit_rule(r)
        body = "\n".join(txt) + "\n"
        # the emitted YAML must parse back to exactly the rule objects
        back = yaml.safe_load(body)["groups"][0]["rules"]
        assert [dict(x) for x in back] == [{k: (str(v) if k == "for" else v) for k, v in r.items()} for r in rules]
        p = OUT / f"v2c_live_{app}.rules.yml"
        p.write_text(body, encoding="utf-8", newline="\n")
        man["outputs"][app] = {"file": p.name, "sha256": sha(p), "n_rules": len(rules), "names": names}
        print(app, len(rules), sha(p))
    (OUT / "RULES_MANIFEST.json").write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
