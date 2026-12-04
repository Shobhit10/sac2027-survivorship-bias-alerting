"""Build SEMANTICS_MATRIX_LIVE.md (and results\\S2.csv, results\\S8.csv) from the driver's timelines.

Only observed poll rows are used; every transition time is the t_rel of the first 5 s poll that showed the new
state (relative to the telemetry-loss action; for S8 relative to the recovery action). Grafana state-history
entries (exact evaluation timestamps) are listed per scenario as a cross-check.
"""
import csv
import json
from collections import OrderedDict, defaultdict
from datetime import datetime
from pathlib import Path

LIVE = Path(__file__).resolve().parent.parent
RES = LIVE / "results"
RAW = RES / "raw"

PROM_RULES = ["ErrRatio_kff0", "ErrRatio_kff1m", "SvcMetricsAbsent", "MaxP99_kff0", "Unhealthy_gate",
              "Unhealthy_nogate", "ErrRatio_by_pod", "TargetDown_per_pod", "AllTargetsAbsent", "TargetDown",
              "TargetDown_for15s"]
G_SHAPES = ["ErrRatio", "MaxP99", "UnhealthyGate", "UnhealthyGateMath", "ErrRatioByPod"]
G_CFGS = ["a", "b", "c", "a_range"]
AGGS = ["agg_ErrRatio", "agg_MaxP99", "agg_Unhealthy_frac", "agg_Unhealthy_frac_grafana", "agg_Reporters",
        "agg_Unhealthy_gate_query_grafana", "agg_TargetDown", "agg_http_series", "agg_absent_http", "agg_absent_up"]
SCEN_DESC = {
    "S0": "control: p1,p2 fault 5 min, telemetry intact (t=0 = fault+120 s, no action)",
    "S1": "L1: fault p1,p2; at t=0 all pods `down`",
    "S2": "L3-500: fault p1,p2; at t=0 p1,p2 `/metrics` -> HTTP 500",
    "S3": "L3-hang: fault p1,p2; at t=0 p1,p2 `/metrics` hangs 8 s (> 4 s timeout)",
    "S4": "L3-down: fault p1,p2; at t=0 p1,p2 port closed",
    "S5": "L3-SD: fault p1,p2; at t=0 p1,p2 removed from file_sd",
    "S6": "gate: p1..p4 unhealthy; at t=0 p1,p2 (unhealthy) and p5 (healthy) -> `metrics_500`",
    "S7a": "L2: fault p1 only; at t=0 p1 `down` (target kept)",
    "S7b": "L2: fault p1 only; at t=0 p1 removed from file_sd",
    "S8": "recovery after S2: at t=0 (= S2 loss +240 s) p1,p2 -> ok (telemetry back, fault gone)",
}


def fnum(x):
    try:
        v = float(x)
        return f"{v:.3g}"
    except (TypeError, ValueError):
        return str(x)


def load_rows(run):
    p = RES / f"{run}.csv"
    if not p.exists():
        return None
    with open(p, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def polls_of(rows, loss_ts=None):
    """OrderedDict ts -> {'t': float, 'rows': [...]}, excluding driver events. t = poll start (ts_utc) - loss
    action time (the CSV column t_rel_s is taken at poll completion; they differ only when an API call is slow)."""
    out = OrderedDict()
    for r in rows:
        if r["source"] == "driver":
            continue
        if r["ts_utc"] not in out:
            t = float(r["t_rel_s"])
            if loss_ts is not None:
                t = datetime.fromisoformat(r["ts_utc"].replace("Z", "+00:00")).timestamp() - loss_ts
            out[r["ts_utc"]] = {"t": t, "rows": []}
        out[r["ts_utc"]]["rows"].append(r)
    return out


def gstate(r):
    return f"{r['state']}({r['reason']})" if r["reason"] else r["state"]


def tracks(polls):
    """Return dict key -> list of (t, state) per poll. Keys: ('prom', rule, inst) / ('graf', title, inst)."""
    seq = defaultdict(list)
    seen_keys = set()
    for p in polls.values():
        for r in p["rows"]:
            if r["source"] == "prom_alert":
                seen_keys.add(("prom", r["rule"], r["instance"]))
            elif r["source"] == "graf_alert":
                seen_keys.add(("graf", r["rule"], r["instance"]))
    prom_rules_seen = set()
    for p in polls.values():
        cur = {}
        prom_rule_state = {}
        for r in p["rows"]:
            if r["source"] == "prom_alert":
                cur[("prom", r["rule"], r["instance"])] = r["state"]
            elif r["source"] == "graf_alert":
                cur[("graf", r["rule"], r["instance"])] = gstate(r)
            elif r["source"] == "prom_rule":
                prom_rule_state[r["rule"]] = r["state"]
                prom_rules_seen.add(r["rule"])
        # a poll whose Grafana (or Prometheus) API call failed carries no information for that engine
        graf_ok = any(r["source"] == "graf_rule" and r["rule"] != "_api" for r in p["rows"])
        prom_ok = bool(prom_rule_state)
        for k in seen_keys:
            if (k[0] == "graf" and not graf_ok) or (k[0] == "prom" and not prom_ok):
                continue
            default = "inactive" if k[0] == "prom" else "unlisted"
            seq[k].append((p["t"], cur.get(k, default)))
        for rule, st in prom_rule_state.items():
            seq[("promrule", rule, "")].append((p["t"], st))
    return seq


def transitions(s, t0=0.0, t_end=None):
    """State just before t0 and the list of (t, state) changes in [t0, t_end)."""
    before = None
    changes = []
    last = None
    for t, st in s:
        if t_end is not None and t >= t_end:
            break
        if t < t0:
            before = st
            last = st
            continue
        if last is None:
            last = st
            changes.append((t, st))
            continue
        if st != last:
            changes.append((t, st))
            last = st
    return before, changes


def fmt_changes(before, changes, t0=0.0):
    if before is None and not changes:
        return "n/a"
    parts = [before if before is not None else "?"]
    for t, st in changes:
        if st == parts[-1].split(" @")[0]:
            continue
        parts.append(f"{st} @{t - t0:+.0f}s")
    if len(parts) == 1:
        return f"stays {parts[0]}"
    return " -> ".join(parts)


def short_inst(inst):
    if not inst:
        return ""
    if "datasource_uid=" in inst or "ref_id=" in inst:
        return "[NoData/Error instance] "
    return f"[{inst}] "


def prom_cell(seq, rule, t0, t_end, pod=None):
    if rule in ("ErrRatio_by_pod", "TargetDown_per_pod"):
        k = ("prom", rule, f"pod={pod or 'p1'}")
        if k not in seq:
            return "never active"
        b, ch = transitions(seq[k], t0, t_end)
        return fmt_changes(b, ch, t0)
    k = ("promrule", rule, "")
    if k not in seq:
        return "n/a"
    b, ch = transitions(seq[k], t0, t_end)
    return fmt_changes(b, ch, t0)


def hist_instance(text):
    try:
        inner = text[text.index("{") + 1:text.index("}")]
    except ValueError:
        return ""
    d = {}
    for kv in inner.split(", "):
        if "=" in kv:
            k, v = kv.split("=", 1)
            d[k] = v
    drop = ("alertname", "grafana_folder", "rq1_cfg", "rq1_shape")
    return ",".join(f"{k}={v}" for k, v in sorted(d.items()) if k not in drop)


def annotate_gone(ch, title, inst, hist_idx):
    """An instance that disappears from the API listing: take the exact state/time from Grafana state history."""
    out = []
    for t, st in ch:
        if st == "unlisted" and hist_idx is not None:
            cands = [h for h in hist_idx.get((title, inst), []) if t - 25 <= h[0] <= t + 1 and h[2].startswith("Normal")]
            if cands:
                th, prev, nxt = cands[-1]
                out.append((th, nxt.replace(" (", "(") + "[hist; then evicted]"))
                continue
        out.append((t, st))
    return out


def graf_cell(seq, title, t0, t_end, pod=None, hist_idx=None):
    keys = [k for k in seq if k[0] == "graf" and k[1] == title]
    if pod:
        keys = [k for k in keys if k[2] == f"pod={pod}" or "ref_id=" in k[2]]
    parts = []
    for k in sorted(keys, key=lambda k: (("ref_id=" in k[2]), k[2])):
        b, ch = transitions(seq[k], t0, t_end)
        ch2 = annotate_gone(ch, title, k[2], hist_idx)
        txt = fmt_changes(b, ch2, t0)
        if "ref_id=" in k[2] and txt in ("stays unlisted",):
            continue
        parts.append(short_inst(k[2] if "ref_id=" in k[2] else "") + txt)
    return "<br>".join(parts) if parts else "no instance"


def agg_summary(polls, name, t0, t_end):
    pts = []
    for p in polls.values():
        if t_end is not None and p["t"] >= t_end:
            break
        vals = [r for r in p["rows"] if r["source"] == "prom_agg" and r["rule"] == name]
        if not vals:
            continue
        if vals[0]["state"] == "empty":
            v = "empty"
        elif len(vals) == 1:
            v = fnum(vals[0]["value"])
        else:
            v = "{" + ",".join(f"{r['instance']}:{fnum(r['value'])}" for r in vals) + "}"
        pts.append((p["t"], v))
    pre = [v for t, v in pts if t < t0]
    post = [(t, v) for t, v in pts if t >= t0]
    n_sample = sum(1 for _, v in post if v != "empty")

    def at(x):
        c = [v for t, v in post if t - t0 >= x]
        return c[0] if c else "-"

    return {"pre": pre[-1] if pre else "-", "+10": at(10), "+60": at(60), "+120": at(120),
            "end": post[-1][1] if post else "-", "present": f"{n_sample}/{len(post)}"}


def history_lines(run, titles, t0_iso):
    p = RAW / f"{run}_end.json"
    if not p.exists():
        return []
    d = json.loads(p.read_text())
    t0 = datetime.fromisoformat(t0_iso.replace("Z", "+00:00")).timestamp()
    out = []
    for title in titles:
        h = d.get("grafana_state_history", {}).get(title, {})
        data = h.get("data", {}).get("values") if isinstance(h, dict) else None
        if not data:
            continue
        fields = [f["name"] for f in h["schema"]["fields"]]
        cols = dict(zip(fields, data))
        n = len(cols.get("time", []))
        for i in range(n):
            ts = cols["time"][i]
            ts = ts / 1e6 if ts > 1e14 else (ts / 1e3 if ts > 1e11 else ts)
            lab = cols.get("labels", [{}] * n)[i] if "labels" in cols else {}
            txt = cols.get("text", [""] * n)[i]
            out.append((ts - t0, title, cols.get("prev", [""] * n)[i], cols.get("next", [""] * n)[i], txt))
    out.sort()
    return out


def scenario_block(run_key, rows, marks, t_ref_mark="loss", t_end_mark=None, label=None):
    loss_ts0 = datetime.fromisoformat(marks["loss"].replace("Z", "+00:00")).timestamp()
    polls = polls_of(rows, loss_ts0)
    seq = tracks(polls)
    # t_rel in CSV is relative to the loss action; shift for other reference marks
    def rel(mark):
        if mark is None or mark not in marks:
            return None
        loss_ts = datetime.fromisoformat(marks["loss"].replace("Z", "+00:00")).timestamp()
        return datetime.fromisoformat(marks[mark].replace("Z", "+00:00")).timestamp() - loss_ts
    t0 = rel(t_ref_mark) or 0.0
    t_end = rel(t_end_mark)
    pod = "p1"
    res = {"prom": {}, "graf": {}, "agg": {}}
    hist_ref = marks[t_ref_mark] if t_ref_mark in marks else marks["loss"]
    hist_all = history_lines(rows[0]["run"], [f"G_{s}_{c}" for s in G_SHAPES for c in G_CFGS], hist_ref)
    hist_idx = defaultdict(list)
    for th, title, prev, nxt, txt in hist_all:
        hist_idx[(title, hist_instance(txt))].append((th + t0, prev, nxt))
    for r in PROM_RULES:
        res["prom"][r] = prom_cell(seq, r, t0, t_end, pod)
    for s in G_SHAPES:
        for c in G_CFGS:
            res["graf"][(s, c)] = graf_cell(seq, f"G_{s}_{c}", t0, t_end, pod if s == "ErrRatioByPod" else None,
                                            hist_idx)
    for a in AGGS:
        res["agg"][a] = agg_summary(polls, a, t0, t_end)
    if run_key in ("S2", "S3", "S4", "S5", "S6", "S7a", "S7b", "S1", "S8"):
        res["prom"]["TargetDown_per_pod[p2]"] = prom_cell(seq, "TargetDown_per_pod", t0, t_end, "p2")
    end_abs = None
    if t_end_mark and t_end_mark in marks:
        end_abs = marks[t_end_mark]
    # every track that was not quiet just before t0, and what happened to it after t0
    quiet = {"inactive", "Normal", "unlisted", "Normal(MissingSeries)"}
    active = []
    for k, s in seq.items():
        if k[0] == "promrule":
            continue
        b, ch = transitions(s, t0, t_end)
        if b is not None and b not in quiet:
            if k[0] == "graf":
                ch = annotate_gone(ch, k[1], k[2], hist_idx)
            active.append((k[0], k[1], k[2], fmt_changes(b, ch, t0)))
    res["active_at_t0"] = sorted(active)
    hist = hist_all
    lo = -15
    hi = (t_end - t0) if t_end is not None else 1e9
    res["hist"] = [h for h in hist if lo <= h[0] < hi]
    return res


def md_escape(s):
    return s.replace("|", "\\|")


def main():
    prog = json.loads((RES / "progress.json").read_text())["completed"]
    blocks = OrderedDict()
    for run in ["S0", "S1", "S2_S8", "S3", "S4", "S5", "S6", "S7a", "S7b"]:
        if run not in prog:
            continue
        rows = load_rows(run)
        marks = prog[run]
        if run == "S2_S8":
            blocks["S2"] = scenario_block("S2", rows, marks, "loss", "recovery")
            blocks["S8"] = scenario_block("S8", rows, marks, "recovery", None)
            # split CSVs
            rec_ts = marks["recovery"]
            loss_ts = datetime.fromisoformat(marks["loss"].replace("Z", "+00:00")).timestamp()
            rec = datetime.fromisoformat(rec_ts.replace("Z", "+00:00")).timestamp()
            fields = list(rows[0].keys())
            with open(RES / "S2.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                for r in rows:
                    if r["ts_utc"] < rec_ts:
                        w.writerow(r)
            with open(RES / "S8.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                for r in rows:
                    if r["ts_utc"] >= marks["loss"] or (r["source"] == "driver" and r["state"] == "recovery"):
                        r2 = dict(r)
                        r2["t_rel_s"] = f"{float(r['t_rel_s']) - (rec - loss_ts):.1f}"
                        w.writerow(r2)
        else:
            blocks[run] = scenario_block(run, rows, marks, "loss", None)
    (RES / "summary.json").write_text(json.dumps(
        {k: {"prom": v["prom"], "graf": {f"{s}_{c}": x for (s, c), x in v["graf"].items()}, "agg": v["agg"]}
         for k, v in blocks.items()}, indent=1))

    L = []
    L.append("# RQ1 live layer: semantics matrix (observed)\n")
    fnd = LIVE / "scripts" / "matrix_findings.md"
    if fnd.exists():
        L.append(fnd.read_text(encoding="utf-8").strip() + "\n")
    L.append("Generated by `scripts/analyze.py` from `results/<scenario>.csv` (5 s polls). Engines: Prometheus 3.15.0, "
             "Grafana OSS 13.2.3. Times are relative to the telemetry-loss action (t=0; S0: fault+120 s with no "
             "action; S8: the recovery action). A time is the first 5 s poll that showed the new state, so it "
             "carries up to ~5 s poll lag (Grafana also evaluates only every 10 s). Prometheus states: "
             "inactive / pending / firing (rule-level for aggregate rules; per instance pod=p1 for per-pod rules). "
             "Grafana states are the instance states reported by `/api/prometheus/grafana/api/v1/rules`, with the "
             "reason in parentheses; `unlisted` = the instance is not (or no longer) listed by that API; when Grafana's state history recorded a transition to Normal for that instance, the exact history state and evaluation time are shown instead, marked `[hist; then evicted]`. `[NoData/Error instance]` = the "
             "separate instance Grafana creates (labels `datasource_uid`, `ref_id`) when the query returns no data. "
             "Observation window after t=0: 240 s (S0: 180 s; S8: 180 s).\n")
    # Key matrix
    L.append("## 1. Key matrix (primary rule per scenario)\n")
    L.append("| Scenario | Prometheus | Grafana (a) defaults | Grafana (b) NoData/Error=Alerting | Grafana (c) missing-series=6 | Grafana a_range (suppl.) |")
    L.append("|---|---|---|---|---|---|")
    primary = {"S0": ("ErrRatio_kff0", "ErrRatio"), "S1": ("ErrRatio_kff0", "ErrRatio"), "S2": ("ErrRatio_kff0", "ErrRatio"),
               "S3": ("ErrRatio_kff0", "ErrRatio"), "S4": ("ErrRatio_kff0", "ErrRatio"), "S5": ("ErrRatio_kff0", "ErrRatio"),
               "S6": ("Unhealthy_gate", "UnhealthyGate"), "S7a": ("ErrRatio_by_pod", "ErrRatioByPod"),
               "S7b": ("ErrRatio_by_pod", "ErrRatioByPod"), "S8": ("TargetDown_per_pod", "ErrRatioByPod")}
    for k, b in blocks.items():
        pr, gs = primary[k]
        L.append(f"| **{k}** {SCEN_DESC[k]} — {pr} / G_{gs} | {md_escape(b['prom'][pr])} | " +
                 " | ".join(md_escape(b["graf"][(gs, c)]) for c in G_CFGS) + " |")
    L.append("")
    # L3 aggregate persistence
    L.append("## 2. Did the pre-threshold aggregate keep returning a sample? (L3 check)\n")
    L.append("Value of the rule expression without its threshold, queried via `/api/v1/query` at each poll. "
             "`present` = polls after t=0 that returned a sample / all polls after t=0.\n")
    L.append("| Scenario | Aggregate | before t=0 | +10 s | +60 s | +120 s | end | present |")
    L.append("|---|---|---|---|---|---|---|---|")
    for k, b in blocks.items():
        for a in AGGS:
            s = b["agg"][a]
            L.append(f"| {k} | `{a}` | {s['pre']} | {s['+10']} | {s['+60']} | {s['+120']} | {s['end']} | {s['present']} |")
    L.append("")
    # Per scenario full tables
    L.append("## 3. Per-scenario detail (all rules)\n")
    for k, b in blocks.items():
        L.append(f"### {k}: {SCEN_DESC[k]}\n")
        L.append("| Prometheus rule | Observed |")
        L.append("|---|---|")
        for r, v in b["prom"].items():
            L.append(f"| `{r}` | {md_escape(v)} |")
        L.append("")
        L.append("| Grafana shape | (a) defaults | (b) NoData/Error=Alerting | (c) missing-series=6 | a_range (suppl.) |")
        L.append("|---|---|---|---|---|")
        for s in G_SHAPES:
            L.append(f"| `{s}`{' [pod=p1]' if s == 'ErrRatioByPod' else ''} | " +
                     " | ".join(md_escape(b["graf"][(s, c)]) for c in G_CFGS) + " |")
        L.append("")
        if b.get("active_at_t0"):
            L.append("Every alert instance that was active (not inactive/Normal) just before t=0, and what it did after t=0:\n")
            L.append("| Engine | Rule | Instance | Observed |")
            L.append("|---|---|---|---|")
            for eng, rule, inst, txt in b["active_at_t0"]:
                L.append(f"| {eng} | `{rule}` | {inst or '-'} | {md_escape(txt)} |")
            L.append("")
        if b["hist"]:
            L.append("<details><summary>Grafana state-history entries (exact evaluation times, t relative to t=0)</summary>\n")
            L.append("| t | rule | prev | next | text |")
            L.append("|---|---|---|---|---|")
            for t, title, prev, nxt, txt in b["hist"]:
                L.append(f"| {t:+.1f}s | {title} | {prev} | {nxt} | {md_escape(str(txt))[:160]} |")
            L.append("\n</details>\n")
    (LIVE / "SEMANTICS_MATRIX_LIVE.md").write_text("\n".join(L), encoding="utf-8")
    print("written", LIVE / "SEMANTICS_MATRIX_LIVE.md", list(blocks))


if __name__ == "__main__":
    main()

