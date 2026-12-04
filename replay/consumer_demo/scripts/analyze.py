"""Analyse the RQ4 consumer demo: per-rule timelines (Prometheus -> Alertmanager -> Alerta) against the ground-truth SLI.

  python analyze.py [results_root]   (default results/)
                        -> results/<mode>/timeline.csv, results/<mode>/fig_<rule>.png, results/<mode>/fig_overview.png,
                            results/<mode>/sli_10s.csv, results/summary.json, results/TIMELINES.md
Times are seconds relative to the fault start (t = 0). SLI: share of probe requests completed OK within 150 ms (the
rules' threshold), per 10 s bin; SLO 99 % -> a bin is "users affected" when the share is below 99 %.
"""
import csv
import json
import math
import os
import re
import sys
from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import RESULTS as DEFAULT_RESULTS  # noqa: E402

RESULTS = DEFAULT_RESULTS

MODES = ["block", "sdremove"]
PAGE = ["paperS_H3q_dest", "paperS_kff5m", "paperS_H2_gate", "paperS_latch", "paperS_latch_hold"]
INFO = ["paperS_unknown", "paperS_insufficient"]
NAMES = {
    "paperS_H3q_dest": "plain p99 rule (R-H3q-dest)",
    "paperS_kff5m": "keep_firing_for: 5m (R-kff)",
    "paperS_H2_gate": "up-count gate (R-H2)",
    "paperS_latch": "latch (R-latch)",
    "paperS_latch_hold": "latch + hold (R-hold)",
    "paperS_unknown": "insufficient-evidence signal (R-unk)",
    "paperS_insufficient": "insufficient-evidence signal (R-insuff)",
}
MODE_TXT = {"block": "telemetry loss = scrape blocked (up = 0)",
            "sdremove": "telemetry loss = removed from service discovery"}
THRESH_MS = 150.0
SLO = 0.99
BIN = 10.0
STATUS_COL = {"open": "#d62728", "ack": "#ff7f0e", "closed": "#2ca02c", "shelved": "#9467bd"}


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def load_jsonl(p):
    out = []
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    return out


def fmt(rel):
    if rel is None or (isinstance(rel, float) and math.isnan(rel)):
        return "-"
    sign = "-" if rel < 0 else "+"
    s = int(round(abs(rel)))
    return f"{sign}{s // 60}:{s % 60:02d}"


def pct(x):
    return "-" if x is None else f"{100 * x:.1f} %"


def quantile(vals, q):
    if not vals:
        return None
    v = sorted(vals)
    k = (len(v) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


class ModeData:
    def __init__(self, mode):
        self.mode = mode
        d = RESULTS / mode
        self.events = json.load(open(d / "events.json", encoding="utf-8"))
        self.ev = {}
        for e in self.events:
            self.ev.setdefault(e["event"], e["t"])
        self.t0 = self.ev["fault_start"]
        self.probe = load_jsonl(d / "probe.jsonl")
        self.am = load_jsonl(d / "am_notifications.jsonl")
        self.alerta = json.load(open(d / "alerta_alerts.json", encoding="utf-8"))
        self.prom = json.load(open(d / "prometheus_end.json", encoding="utf-8"))
        self.dir = d

    # ------------------------------------------------------------ ground truth
    def sli_bins(self):
        t_start = min(p["t"] for p in self.probe)
        t_end = max(p["t"] for p in self.probe)
        k0 = math.floor((t_start - self.t0) / BIN)
        k1 = math.floor((t_end - self.t0) / BIN)
        bins = {k: [] for k in range(k0, k1 + 1)}
        for p in self.probe:
            bins[math.floor((p["t"] - self.t0) / BIN)].append(p)
        rows = []
        for k, items in sorted(bins.items()):
            if not items:
                continue
            good = sum(1 for p in items if p["ok"] and p["ms"] <= THRESH_MS)
            rows.append({"t_rel": k * BIN, "n": len(items), "good_frac": good / len(items),
                         "client_p99_ms": quantile([p["ms"] for p in items], 0.99)})
        return rows

    def sli_window(self, a, b):
        items = [p for p in self.probe if a <= p["t"] < b]
        if not items:
            return None, None, 0
        good = sum(1 for p in items if p["ok"] and p["ms"] <= THRESH_MS)
        return good / len(items), quantile([p["ms"] for p in items], 0.99), len(items)

    # ------------------------------------------------------------ Prometheus
    def startup_fill(self):
        """Prometheus 3.15 writes no ALERTS samples for the first two evaluations after a process start (rule-state
        restoration; see rq5_remedies/live/README.md caveat 6). For those ticks take the state from the
        /api/v1/rules poll that saw that evaluation (lastEvaluation equal to the tick)."""
        if hasattr(self, "_fill"):
            return self._fill
        ticks = sorted({round(float(v[0]), 3) for s in self.prom["eval_tick"] for v in s["values"]})
        alert_ts = {round(float(v[0]), 3) for s in self.prom["alerts"] for v in s["values"]}
        first_alerts = min(alert_ts) if alert_ts else float("inf")
        early = [t for t in ticks if t < first_alerts]
        polls = load_jsonl(self.dir / "polls.jsonl")
        fill = {}
        for t in early:
            for p in polls:
                le = p.get("last_eval")
                if not le or "prom" not in p:
                    continue
                m = re.match(r"(.*?\.\d{1,6})\d*(Z|[+-]\d\d:\d\d)$", le)
                lt = ts(m.group(1) + m.group(2)) if m else ts(le)
                if abs(lt - t) < 0.5:
                    fill[t] = {k: v["state"] for k, v in p["prom"].items()}
                    break
        self._fill = fill
        return fill

    def prom_segments(self, alertname):
        ticks = sorted({round(float(v[0]), 3) for s in self.prom["eval_tick"] for v in s["values"]})
        firing, pending = set(), set()
        for s in self.prom["alerts"]:
            if s["metric"].get("alertname") != alertname:
                continue
            tgt = firing if s["metric"].get("alertstate") == "firing" else pending
            tgt.update(round(float(v[0]), 3) for v in s["values"])
        for t, states in self.startup_fill().items():
            if states.get(alertname) == "firing":
                firing.add(t)
            elif states.get(alertname) == "pending":
                pending.add(t)
        segs, cur, pend_start = [], None, None
        for t in ticks:
            if t in pending and cur is None and pend_start is None:
                pend_start = t
            if t in firing:
                if cur is None:
                    cur = {"pending": pend_start, "fire": t, "resolve": None}
                pend_start = None
            else:
                if cur is not None:
                    cur["resolve"] = t
                    segs.append(cur)
                    cur = None
                if t not in pending:
                    pend_start = None
        if cur is not None:
            segs.append(cur)
        return segs, ticks

    def prom_series(self, key):
        out = []
        for s in self.prom.get(key, []):
            out += [(float(v[0]), float(v[1])) for v in s["values"]]
        return sorted(out)

    # ------------------------------------------------------------ Alertmanager
    def am_notifications(self, alertname):
        out = []
        for n in self.am:
            for a in n["payload"].get("alerts", []):
                if a["labels"].get("alertname") == alertname:
                    out.append((n["recv"], a["status"]))
        return out

    # ------------------------------------------------------------ Alerta
    def alerta_transitions(self, event):
        for a in self.alerta["alerts"]:
            if a["event"] == event:
                hist = sorted(a["history"], key=lambda h: h["updateTime"])
                tr = []
                for h in hist:
                    st = h.get("status")
                    if not st:
                        continue
                    if not tr or tr[-1][1] != st:
                        tr.append((ts(h["updateTime"]), st, h.get("type")))
                return tr, a
        return [], None

    def status_at(self, tr, t):
        st = None
        for (tt, s, _) in tr:
            if tt <= t:
                st = s
        return st

    # ------------------------------------------------------------ per-rule timeline
    def rule_row(self, rule, bins):
        r = lambda t: None if t is None else t - self.t0  # noqa: E731
        segs, _ = self.prom_segments(rule)
        post = [s for s in segs if s["fire"] >= self.t0]
        first = post[0] if post else None
        refire = post[1] if len(post) > 1 else None
        am = [x for x in self.am_notifications(rule) if x[0] >= self.t0]
        am_fire = next((t for t, s in am if s == "firing"), None)
        am_res = next((t for t, s in am if s == "resolved" and (am_fire is None or t > am_fire)), None)
        tr, alert = self.alerta_transitions(rule)
        trp = [x for x in tr if x[0] >= self.t0 - 1]
        opened = next((t for t, s, _ in trp if s == "open"), None)
        acked = next((t for t, s, _ in trp if s == "ack"), None)
        closes = [t for t, s, _ in trp if s == "closed"]
        first_close = closes[0] if closes else None
        reopened = next((t for t, s, _ in trp if s == "open" and first_close and t > first_close), None)
        final_close = closes[-1] if closes else None
        loss, restored, repaired = self.ev.get("telemetry_loss"), self.ev.get("telemetry_restored"), self.ev.get("fault_repaired")
        early_close = first_close is not None and repaired is not None and first_close < repaired
        # Ground truth while the incident was closed but the fault was still active.
        closed_affected = 0.0
        closed_total = 0.0
        if tr and repaired:
            for b in bins:
                a0 = self.t0 + b["t_rel"]
                mid = a0 + BIN / 2
                if self.t0 <= a0 and a0 + BIN <= repaired and self.status_at(tr, mid) == "closed":
                    closed_total += BIN
                    if b["good_frac"] < SLO:
                        closed_affected += BIN
        sli_close, p99_close, n_close = (self.sli_window(first_close - 60, first_close) if first_close else (None, None, 0))
        if early_close:
            end_closed = min(x for x in [reopened, repaired] if x)
            sli_closed, p99_closed, n_closed = self.sli_window(first_close, end_closed)
        else:
            sli_closed, p99_closed, n_closed = None, None, 0
        return {
            "rule": rule, "name": NAMES[rule], "alerta_id": alert["id"] if alert else None,
            "pending": r(first["pending"]) if first and first["pending"] else None,
            "fire": r(first["fire"]) if first else None,
            "am_firing": r(am_fire), "incident_open": r(opened), "ack": r(acked),
            "telemetry_loss": r(loss), "rule_resolve": r(first["resolve"]) if first else None,
            "am_resolved": r(am_res), "incident_closed": r(first_close),
            "closed_before_repair": early_close,
            "sli_60s_before_close": sli_close, "client_p99_60s_before_close_ms": p99_close,
            "sli_while_closed": sli_closed, "client_p99_while_closed_ms": p99_closed, "probe_n_while_closed": n_closed,
            "closed_while_users_affected_s": closed_affected if tr else None,
            "closed_during_fault_s": closed_total if tr else None,
            "telemetry_restored": r(restored), "rule_refire": r(refire["fire"]) if refire else None,
            "incident_reopened": r(reopened), "fault_repaired": r(repaired),
            "final_rule_resolve": r(post[-1]["resolve"]) if post and post[-1]["resolve"] else None,
            "incident_final_close": r(final_close),
            "alerta_transitions": [(round(t - self.t0, 3), s, ty) for t, s, ty in tr],
            "prom_segments": [{k: (None if v is None else round(v - self.t0, 3)) for k, v in s.items()} for s in segs],
            "am_notifications": [(round(t - self.t0, 3), s) for t, s in self.am_notifications(rule)],
        }

    # ------------------------------------------------------------ figures
    def spans(self, ax):
        e = self.ev
        rel = lambda k: e[k] - self.t0 if k in e else None  # noqa: E731
        f0, f1 = 0, rel("fault_repaired")
        l0, l1 = rel("telemetry_loss"), rel("telemetry_restored")
        if f1:
            ax.axvspan(f0 / 60, f1 / 60, color="#d62728", alpha=0.07, lw=0)
        if l0 and l1:
            ax.axvspan(l0 / 60, l1 / 60, facecolor="none", edgecolor="#555555", hatch="///", alpha=0.35, lw=0)

    def draw_rule_bars(self, ax, rows, y0=0):
        labels = []
        xmax = (self.ev["end"] - self.t0) / 60
        n = len(rows)
        for i, rule in enumerate(rows):
            y = y0 + (n - 1 - i)   # first rule on top
            segs, _ = self.prom_segments(rule)
            for s in segs:
                if s["pending"]:
                    ax.broken_barh([((s["pending"] - self.t0) / 60, (s["fire"] - s["pending"]) / 60)], (y + 0.62, 0.3),
                                   color="#1f77b4", alpha=0.3)
                end = s["resolve"] if s["resolve"] else self.ev["end"]
                ax.broken_barh([((s["fire"] - self.t0) / 60, (end - s["fire"]) / 60)], (y + 0.62, 0.3), color="#1f77b4")
            for t, st in self.am_notifications(rule):
                ax.plot((t - self.t0) / 60, y + 0.5, marker="^" if st == "firing" else "v",
                        color="#d62728" if st == "firing" else "#2ca02c", ms=6, mec="k", mew=0.4, zorder=5)
            tr, _ = self.alerta_transitions(rule)
            for j, (t, st, _) in enumerate(tr):
                t1 = tr[j + 1][0] if j + 1 < len(tr) else self.ev["end"]
                ax.broken_barh([((t - self.t0) / 60, (t1 - t) / 60)], (y + 0.08, 0.3), color=STATUS_COL.get(st, "grey"))
            labels.append((y + 0.5, NAMES[rule] + "\n(top: Prometheus, bottom: Alerta)" if i == 0 else NAMES[rule]))
        ax.set_yticks([l[0] for l in labels])
        ax.set_yticklabels([l[1] for l in labels], fontsize=8)
        ax.set_ylim(y0 - 0.1, y0 + n + 0.1)
        ax.set_xlim(min(-3.5, (self.ev["baseline_sufficient"] - self.t0) / 60), xmax)
        return y0 + n

    def top_panels(self, ax1, ax2, bins):
        x = [(b["t_rel"] + BIN / 2) / 60 for b in bins]
        ax1.plot(x, [b["client_p99_ms"] for b in bins], color="k", lw=1.2, label="client-side p99 (ground-truth probe)")
        pp = self.prom_series("p99")
        ax1.step([(t - self.t0) / 60 for t, _ in pp], [v for _, v in pp], where="post", color="#1f77b4", lw=1.5,
                 label="paperS:catalogue_p99_dest_ms (what the rules see)")
        ax1.axhline(THRESH_MS, color="#7f7f7f", ls="--", lw=1)
        ax1.text(0.01, THRESH_MS * 1.08, "threshold 150 ms", transform=ax1.get_yaxis_transform(),
                 fontsize=7, color="#555555")
        ax1.set_yscale("log")
        ax1.set_ylabel("p99 latency [ms]", fontsize=8)
        ax1.legend(fontsize=7, loc="center left", bbox_to_anchor=(0.36, 0.5), framealpha=0.9)
        ax2.plot(x, [100 * b["good_frac"] for b in bins], color="#9467bd", lw=1.2)
        ax2.axhline(100 * SLO, color="#7f7f7f", ls="--", lw=1)
        ax2.fill_between(x, [100 * b["good_frac"] for b in bins], 100 * SLO,
                         where=[b["good_frac"] < SLO for b in bins], color="#9467bd", alpha=0.2, step=None)
        ax2.set_ylim(0, 105)
        ax2.set_ylabel("user SLI\n% requests\n<= 150 ms", fontsize=8)

    def figure(self, rules, path, title, highlight=None):
        bins = self.sli_bins()
        n = len(rules)
        fig, axes = plt.subplots(3, 1, figsize=(11, 3.2 + 0.55 * n + 2.4), sharex=True,
                                 gridspec_kw={"height_ratios": [2.0, 1.2, 0.55 * n + 0.4]})
        self.top_panels(axes[0], axes[1], bins)
        self.draw_rule_bars(axes[2], rules)
        for ax in axes:
            self.spans(ax)
            ax.grid(axis="x", alpha=0.3)
            ax.tick_params(labelsize=8)
        for key, lab in (("telemetry_loss", "telemetry\nlost"), ("telemetry_restored", "telemetry\nrestored"),
                         ("fault_repaired", "fault\nrepaired")):
            if key in self.ev:
                xx = (self.ev[key] - self.t0) / 60
                for ax in axes:
                    ax.axvline(xx, color="#444444", lw=0.8, ls=":")
                axes[0].text(xx, 1.02, lab, transform=axes[0].get_xaxis_transform(), fontsize=7, ha="center", va="bottom")
        axes[0].text(0, 1.02, "fault\nstarts", transform=axes[0].get_xaxis_transform(), fontsize=7, ha="center", va="bottom")
        axes[0].axvline(0, color="#444444", lw=0.8, ls=":")
        if highlight and highlight.get("closed_before_repair"):
            tc = highlight["incident_closed"] / 60
            for ax in axes:
                ax.axvline(tc, color="#2ca02c", lw=1.6, ls="--", zorder=6)
            axes[1].text(tc + 0.15, 62, f"Alerta auto-closes the incident ({fmt(highlight['incident_closed'])})\n"
                         f"users still affected: only {pct(highlight['sli_while_closed'])} of requests <= 150 ms\n"
                         f"(client p99 {highlight['client_p99_while_closed_ms']:.0f} ms) until "
                         + ("re-open" if highlight.get("incident_reopened") else "repair")
                         + f" {fmt(highlight['incident_reopened'] or highlight['fault_repaired'])}",
                         fontsize=7.5, color="#1a6e1a", fontweight="bold", va="bottom",
                         bbox=dict(facecolor="white", edgecolor="#2ca02c", alpha=0.9, lw=0.6))
        elif highlight:
            info = [x for x in self.alerta_transitions("paperS_unknown")[0] if x[0] >= self.ev["telemetry_loss"]]
            t_unk = info[0][0] - self.t0 if info else None
            axes[1].text(((self.ev["telemetry_loss"] - self.t0) / 60) + 0.15, 62,
                         f"incident stays ack'ed through the telemetry loss;\n"
                         f"insufficient-evidence signal opened {fmt(t_unk)}; closed {fmt(highlight['incident_closed'])}"
                         f" (after repair {fmt(highlight['fault_repaired'])})",
                         fontsize=7.5, color="#b35900", fontweight="bold", va="bottom",
                         bbox=dict(facecolor="white", edgecolor="#ff7f0e", alpha=0.9, lw=0.6))
        axes[2].set_xlabel("minutes since fault start (2 of 4 catalogue pods slow)", fontsize=8)
        handles = [Patch(color="#1f77b4", label="Prometheus alert firing (light: pending)"),
                   Patch(color=STATUS_COL["open"], label="Alerta incident open"),
                   Patch(color=STATUS_COL["ack"], label="Alerta incident ack'ed"),
                   Patch(color=STATUS_COL["closed"], label="Alerta incident closed"),
                   plt.Line2D([], [], marker="^", ls="", color="#d62728", mec="k", label="AM webhook: firing"),
                   plt.Line2D([], [], marker="v", ls="", color="#2ca02c", mec="k", label="AM webhook: resolved"),
                   Patch(facecolor="#d62728", alpha=0.15, label="fault active"),
                   Patch(facecolor="none", edgecolor="#555555", hatch="///", label="telemetry of faulty pods lost")]
        fig.suptitle(title, fontsize=10)
        fig.tight_layout(rect=(0, 0.045 if n > 2 else 0.07, 1, 1))
        fig.legend(handles=handles, fontsize=6.5, ncol=4, loc="lower center", bbox_to_anchor=(0.5, 0.0))
        fig.savefig(path, dpi=150, bbox_inches="tight")
        plt.close(fig)


def write_csv(path, rows, keys):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def main():
    summary = {}
    md = ["# RQ4 consumer demo: timelines (generated by scripts/analyze.py)", "",
          "Times are m:ss relative to the fault start. SLI = share of ground-truth probe requests completed within "
          "150 ms (SLO 99 %).", ""]
    for mode in MODES:
        if not (RESULTS / mode / "alerta_alerts.json").exists():
            continue
        m = ModeData(mode)
        app_log = DEFAULT_RESULTS.parent / "run" / mode / "alerta_app.log"
        if RESULTS == DEFAULT_RESULTS and app_log.exists():
            with open(app_log, encoding="utf-8", errors="replace") as f, \
                    open(m.dir / "alerta_state_transitions.txt", "w", encoding="utf-8") as g:
                g.write("# 'State Transition' lines of the Alerta 9.1.0 server log (local time, UTC+05:30)\n")
                g.writelines(line for line in f if "State Transition" in line)
        bins = m.sli_bins()
        write_csv(m.dir / "sli_10s.csv", bins, ["t_rel", "n", "good_frac", "client_p99_ms"])
        rows = [m.rule_row(r, bins) for r in PAGE + INFO]
        keys = ["rule", "name", "pending", "fire", "am_firing", "incident_open", "ack", "telemetry_loss", "rule_resolve",
                "am_resolved", "incident_closed", "closed_before_repair", "sli_60s_before_close",
                "client_p99_60s_before_close_ms", "sli_while_closed", "client_p99_while_closed_ms",
                "closed_while_users_affected_s", "closed_during_fault_s", "telemetry_restored", "rule_refire",
                "incident_reopened", "fault_repaired", "final_rule_resolve", "incident_final_close"]
        write_csv(m.dir / "timeline.csv", rows, keys)
        base = m.sli_window(m.ev["baseline_sufficient"], m.t0)
        fault_pre_loss = m.sli_window(m.t0 + 60, m.ev["telemetry_loss"])
        lost = m.sli_window(m.ev["telemetry_loss"], m.ev["telemetry_restored"])
        after = m.sli_window(m.ev["fault_repaired"] + 10, m.ev["end"])
        startup_insuff = [x for x in m.alerta_transitions("paperS_insufficient")[0] if x[0] < m.t0]
        summary[mode] = {"t0_utc": next(e["utc"] for e in m.events if e["event"] == "fault_start"),
                         "events_rel_s": {e["event"]: round(e["t"] - m.t0, 3) for e in m.events},
                         "sli": {"baseline": base, "fault_before_loss": fault_pre_loss, "telemetry_lost": lost,
                                 "after_repair": after},
                         "startup_insufficient_alerta": [(round(t - m.t0, 1), s) for t, s, _ in startup_insuff],
                         "ticks_filled_from_rules_polls": [round(t - m.t0, 3) for t in m.startup_fill()],
                         "rules": rows,
                         "alerta_manifest": m.alerta["manifest"], "postgres": m.alerta["postgres"],
                         "prometheus_build": m.prom["buildinfo"],
                         "alertmanager_version": json.load(open(m.dir / "alertmanager_end.json",
                                                                encoding="utf-8"))["status"]["versionInfo"]}
        # figures
        for r in rows:
            if r["rule"] in PAGE:
                extra = [r["rule"]] + (INFO if r["rule"] in ("paperS_latch", "paperS_latch_hold") else [])
                if r["closed_before_repair"]:
                    verdict = (f"incident auto-closed at {fmt(r['incident_closed'])}, fault still active; "
                               f"{pct(r['sli_while_closed'])} of requests within 150 ms while closed")
                else:
                    verdict = (f"incident stayed open/ack'ed through the telemetry loss; closed at "
                               f"{fmt(r['incident_closed'])}, after the repair at {fmt(r['fault_repaired'])}")
                m.figure(extra, m.dir / f"fig_{r['rule']}.png",
                         f"{NAMES[r['rule']]} - {MODE_TXT[mode]}\n{verdict}", highlight=r)
        m.figure(PAGE + INFO, m.dir / "fig_overview.png", f"All rules, one fault - {MODE_TXT[mode]}")
        # markdown
        md += [f"## Mode `{mode}`: {MODE_TXT[mode]}", "",
               f"Fault start (t = 0): {summary[mode]['t0_utc']}. Telemetry lost {fmt(m.ev['telemetry_loss'] - m.t0)}, "
               f"restored {fmt(m.ev['telemetry_restored'] - m.t0)}; fault repaired {fmt(m.ev['fault_repaired'] - m.t0)}.",
               f"Ground-truth SLI: baseline {pct(base[0])} (client p99 {base[1]:.0f} ms); fault before loss "
               f"{pct(fault_pre_loss[0])} (p99 {fault_pre_loss[1]:.0f} ms); while telemetry lost {pct(lost[0])} "
               f"(p99 {lost[1]:.0f} ms, n = {lost[2]}); after repair {pct(after[0])} (p99 {after[1]:.0f} ms).", "",
               "| Rule | fires | incident opened | ack'ed | telemetry lost | rule resolves | AM 'resolved' sent | "
               "incident closed | SLI while closed (client p99) | closed while users affected | re-opened | "
               "fault repaired | final close |",
               "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            if r["rule"] not in PAGE:
                continue
            closed_txt = (f"**{fmt(r['incident_closed'])}**" if r["closed_before_repair"] else fmt(r["incident_closed"]))
            sli_txt = (f"**{pct(r['sli_while_closed'])}** ({r['client_p99_while_closed_ms']:.0f} ms)"
                       if r["closed_before_repair"] else "n/a (open)")
            aff = (f"**{r['closed_while_users_affected_s'] / 60:.1f} min**" if r["closed_before_repair"] else "0")
            md.append(f"| {r['name']} | {fmt(r['fire'])} | {fmt(r['incident_open'])} | {fmt(r['ack'])} | "
                      f"{fmt(r['telemetry_loss'])} | {fmt(r['rule_resolve'])} | {fmt(r['am_resolved'])} | {closed_txt} | "
                      f"{sli_txt} | {aff} | {fmt(r['incident_reopened'])} | {fmt(r['fault_repaired'])} | "
                      f"{fmt(r['incident_final_close'])} |")
        md += ["", "Insufficient-evidence signals (Alerta, severity informational):", ""]
        for r in rows:
            if r["rule"] in INFO:
                tr = [x for x in r["alerta_transitions"] if x[0] >= -1]
                md.append(f"- {r['name']}: " + ", ".join(f"{s} {fmt(t)}" for t, s, _ in tr))
        md.append("")
        md.append(f"Startup (before the fault, cold-start coverage window): R-insuff in Alerta "
                  + ", ".join(f"{s} {fmt(t)}" for t, s in summary[mode]["startup_insufficient_alerta"]) + ".")
        md.append("")
    with open(RESULTS / "summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    with open(RESULTS / "TIMELINES.md", "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        from pathlib import Path
        RESULTS = Path(sys.argv[1]).resolve()
    main()
