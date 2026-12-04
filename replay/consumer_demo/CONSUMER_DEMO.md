# RQ4 consumer demo: a false resolution auto-closes a real incident while users are still affected

**Status (13 Oct 2026):** complete. Two telemetry-loss modes (scrape blocked; removed from service discovery), n = 1
each (run A), plus a reproduction of both modes with the one-command script (run B, see §5).
**Kind of evidence:** a live, end-to-end demonstration with a **real, unmodified open-source incident consumer**
(Alerta 9.1.0 from PyPI, on PostgreSQL 16.2). It is **not** a mechanistic stand-in: no consumer logic was
written by us. Descriptive only (no inference); the service under test is synthetic (§6).

## 1. Paper-ready paragraph

> *Downstream consequence.* To show what a false resolution does after Alertmanager, we connected an unmodified
> open-source incident consumer, Alerta 9.1.0 (PyPI `alerta-server`, Alertmanager webhook receiver), to Prometheus
> 3.15.0 and Alertmanager 0.28.1 running the RQ4 rules on a synthetic four-replica service. A latency fault on two
> of four replicas made all five page rules fire; Alerta opened five incidents, which an operator acknowledged.
> Sixty seconds later the two faulty replicas' telemetry was lost (scrape blocked, or removed from service
> discovery) while they kept failing; an independent client-side probe measured that only 50 % of requests met the
> 150 ms objective (client p99 ≈ 900 ms) throughout. The up-count gate, the p99 rule and `keep_firing_for: 5m`
> resolved 0.3, 2.3 and 7.3 min after the loss; Alertmanager sent `resolved`, and Alerta, as documented
> ("change the status of an alert to `closed` if a `normal`, `ok` or `cleared` is received"), auto-closed the
> acknowledged incidents. They stayed closed for 11.5, 9.5 and 4.5 min of ongoing user impact, ending only when the
> scenario restored telemetry; the re-fire then re-opened them without the operator's acknowledgement. Under the same loss the
> latched rules (latch, latch + hold) kept their incidents acknowledged, Alerta showed an informational
> insufficient-evidence signal within 30 s of the loss, and the incidents closed only after the fault was repaired.
> Both loss modes and an independent scripted re-run reproduced every incident time to within ±1 s (Table X, Fig. Y).

(Numbers: run A, mode `block`; mode `sdremove` and run B give the same durations, page-incident times within ±1 s,
§4.2, §5.)

## 2. The consumer and its documented auto-resolve behaviour

**Choice: Alerta** (<https://github.com/alerta/alerta>, Apache-2.0, ≈ 2.5 k GitHub stars, active since 2012;
docs <https://docs.alerta.io/>). It ships a built-in Alertmanager webhook receiver (`/webhooks/prometheus`), installs
from PyPI and runs natively on Windows (no Docker available here) with a local PostgreSQL from the `pgserver`
wheel. Grafana OnCall and Keep were not attempted: both are normally deployed with Docker/Helm as multi-service
stacks, and Docker is not available on this host. Grafana OnCall documents the same auto-resolve behaviour (quote 5
below), so the consequence is not Alerta-specific; we did not run it.

Documented semantics (quoted verbatim; list items joined by ";"; fetched 13 Oct 2026):

1. Alerta *Server & API → State-based Browser* (<https://docs.alerta.io/server.html#state-based-browser>):
   "Alerta is called state-based because it will **automatically** change the alert status based on the current and
   previous severity of alerts and subsequent user actions. The Alerta API will: […] change the status of an alert
   to `closed` if a `normal`, `ok` or `cleared` is received; change the status of a `closed` alert to `open` if the
   event reoccurs".
2. Alerta *Alert Lifecycle* (<https://docs.alerta.io/lifecycle.html>), table "Severity Changes (automatic, no
   operator action)": current status `ack` + "Normal severity" → `closed`; and "normal-severity alerts […] are
   always auto-closed regardless of the plugin-set status."
3. Alerta's Prometheus webhook maps an Alertmanager `resolved` to the normal severity
   (`alerta/webhooks/prometheus.py`, lines 42–45, identical in the installed 9.1.0 wheel and on `master`;
   <https://github.com/alerta/alerta/blob/master/alerta/webhooks/prometheus.py>):
   ```python
   if status == 'firing':
       severity = labels.pop('severity', 'warning')
   elif status == 'resolved':
       severity = alarm_model.DEFAULT_NORMAL_SEVERITY
   ```
   and the state machine closes it from any state (`alerta/models/alarms/alerta.py`, rule `CLS-*`:
   `# auto-close normal severity alerts from ANY state`).
4. Alertmanager `webhook_config` (<https://prometheus.io/docs/alerting/latest/configuration/>):
   "# Whether to notify about resolved alerts. [ send_resolved: <boolean> | default = true ]".
5. Grafana OnCall, Alertmanager integration
   (<https://grafana.com/docs/oncall/latest/configure/integrations/references/alertmanager/>): "Set `send_resolved`
   to `true`, so Grafana OnCall can autoresolve alert groups when they are resolved in Alertmanager".

**Isolated check** (`scripts/consumer_check.py`, no Prometheus; `results/consumer_check.json`, repeated in run B):
Alertmanager v4 payload `firing` → HTTP 201, `open`; operator `ack` → `ack`; same alert `resolved` → HTTP 201,
**`closed`** (severity `normal`); `firing` again → `open` (the ack is gone). The live runs log the same rules in
Alerta's own server log (`results/run_A/<mode>/alerta_state_transitions.txt`): `Rule #CLS-* STATE=ack … =>
STATUS=closed` at each false resolution and `Rule #CLS-3 … => STATUS=open` at each re-fire.

## 3. Setup

Everything runs natively on one Windows host, bound to 127.0.0.1, ports 19120–19139 only.

| Component | Version / source | Port | Role |
|---|---|---|---|
| Prometheus | 3.15.0 (rev 5241a27f), `$PS_TOOLS\prometheus-3.15.0.windows-amd64` | 19120 | scrape 5 s (timeout 4 s), rule evaluation 30 s, file_sd refresh 5 s |
| Alertmanager | 0.28.1 (rev b2099eaa), `$PS_TOOLS\alertmanager-0.28.1.windows-amd64` | 19121 | `group_by: [alertname]`, `group_wait: 10s`, `group_interval: 30s`, webhook `send_resolved: true` to Alerta and to a recorder (`config/alertmanager.yml`) |
| Alerta | `alerta-server` 9.1.0 (PyPI, unmodified) under waitress 3.0.2 | 19122 | the consumer; Alertmanager webhook `/webhooks/prometheus`; shipped defaults (alarm model `Alerta`, plugins `remote_ip, reject, heartbeat, blackout, forwarder`), `AUTH_REQUIRED = False` (`scripts/alerta_settings.py`) |
| PostgreSQL | 16.2 from the `pgserver` 0.1.4 wheel | 19123 | Alerta's database (fresh `initdb` per run) |
| Synthetic service | `scripts/service.py` | 19124–19127 | four `catalogue` replicas: `GET /work` (20–60 ms; **400–900 ms under the fault**, no errors), `GET /metrics` (destination-side `istio_request_duration_milliseconds` histogram, the metric family and labels the locked rules select) |
| Readiness oracle | `scripts/service.py` | 19128 | kube-state-metrics stand-in: `kube_pod_status_ready{…,condition="true"} = 1` for all four pods throughout (they keep serving) |
| Ground-truth probe | `scripts/probe.py` | – | the only client: 8 req/s round-robin over the four `/work` endpoints, client-side latency per request; never talks to Prometheus, Alertmanager or Alerta. SLI = share of requests ≤ 150 ms (SLO 99 %) |
| Webhook recorder | `scripts/recorder.py` | 19129 | logs every Alertmanager notification verbatim (`am_notifications.jsonl`) |
| Driver / analysis | `scripts/driver.py`, `scripts/analyze.py`; Python 3.12 venv (`requirements.lock.txt`) | – | scenario, 1 Hz polling of Prometheus `/api/v1/rules` + Alerta `/alerts`, timelines, figures |

The RQ5 synthetic exporters (`rq5_remedies/live/scripts/exporters.py`) were not reused as-is: they expose a request
counter, whereas the RQ4 rules evaluate a destination-side latency histogram. `service.py` follows the same design
(JSON control file, `metrics_hang`-style blocking: `/metrics` held 8 s > 4 s scrape timeout, oracle stand-in) but
serves real requests and the Istio histogram, so that the locked rule expressions run unchanged.

**Rules** (`config/paper-s-rq4.consumer.rules.yml`, generated by `scripts/gen_config.py` from
`testbed/main/locked/paper-s-rq4.rules.yml`, SHA-256 `dbe9540b…6262`; diff in `config/ADAPTATION.json`): every
kept `expr`, `for`, `keep_firing_for` and the 30 s group interval are byte-identical to the locked file (asserted by
the generator). Changes: the source-reporter recording rule and alert are dropped (no source-side telemetry here);
`severity` set to `critical` on the five page rules and `informational` on the two evidence signals (Alerta's
severity names); a `summary` annotation added. promtool: `SUCCESS: 15 rules found`.

| Rule | id | Resolves when |
|---|---|---|
| plain p99 | `paperS_H3q_dest` (R-H3q-dest) | p99 over the scraped pods ≤ 150 ms (`for: 2m` to fire) |
| `keep_firing_for: 5m` | `paperS_kff5m` (R-kff) | as plain, 5 min later |
| up-count gate | `paperS_H2_gate` (R-H2) | p99 ≤ 150 ms **or** fewer than 3 pods `up` |
| latch | `paperS_latch` (R-latch) | p99 ≤ 150 ms **and** evidence sufficient (`paperS:catalogue_suff == 1`: every Ready pod scraped, fresh, ≥ 22 samples in 2 min) |
| latch + hold | `paperS_latch_hold` (R-hold) | latch condition on 3 consecutive evaluations (90 s) |
| insufficient evidence | `paperS_unknown` (R-unk), `paperS_insufficient` (R-insuff) | informational signals: latched alert unconfirmable / evidence insufficient |

**Scenario** (`driver.py`, adaptive waits; every action time-stamped in `results/<run>/<mode>/events.json`):
1. Baseline: all four pods healthy until evidence is sufficient, then 60 s.
2. **t = 0: fault** on 2 of 4 pods (p99 400–900 ms; serving continues, pods stay Ready).
3. All five page rules fire → Alertmanager `firing` → Alerta opens five incidents → after 5 s the "on-call" ACKs
   all five through Alerta's API (`PUT /alert/<id>/action {"action": "ack"}`).
4. **+60 s after the ACK: telemetry of the 2 faulty pods is lost** while they keep failing:
   `block` = their `/metrics` hangs past the scrape timeout (`up = 0`, series stale-marked);
   `sdremove` = they are removed from file_sd (no `up` series at all), while the oracle still lists them as Ready.
5. Wait until Alerta has closed the plain, gate and kff incidents, then 120 s.
6. Telemetry restored (fault still active) → wait for the plain incident to re-open, then 30 s.
7. Fault repaired → wait until every incident is closed, then 30 s.

## 4. Results, run A (`results/run_A/`)

Times are m:ss after the fault start. "Closed while users affected" = time the Alerta incident was `closed` while the
fault was active and the probe SLI was below the SLO. Generated by `scripts/analyze.py`
(`results/run_A/TIMELINES.md`, `summary.json`, per-mode `timeline.csv`, `sli_10s.csv`).

**Ground truth (probe):** baseline SLI 100 % (client p99 83–88 ms); fault before the loss 50 % (p99 ≈ 900 ms);
**while telemetry was lost 50.0 % / 49.9 % (p99 901 / 908 ms, n ≈ 4 560 requests)**; after repair 100 % / 98.8 %.
What the rules saw: `paperS:catalogue_p99_dest_ms` fell from ≈ 950 ms to ≈ 100 ms at the loss, because only the two
healthy pods were still scraped (figure, top panel).

### 4.1 Mode `block` (scrape blocked, `up = 0`): loss +3:31, restored +13:00, repaired +16:00

| Rule | fires | incident opened | ack'ed | rule resolves | AM `resolved` | **incident closed** | SLI while closed (client p99) | **closed while users affected** | re-opened | final close |
|---|---|---|---|---|---|---|---|---|---|---|
| plain p99 (R-H3q-dest) | +2:18 | +2:28 | +2:35 | +5:48 | +5:58 | **+5:58** | **50.0 %** (901 ms) | **9.5 min** | +15:28 (un-ack'ed) | +18:28 |
| `keep_firing_for: 5m` (R-kff) | +2:18 | +2:28 | +2:35 | +10:48 | +10:58 | **+10:58** | **50.0 %** (900 ms) | **4.5 min** | +15:28 (un-ack'ed) | +23:28 |
| up-count gate (R-H2) | +2:18 | +2:28 | +2:35 | +3:48 | +3:58 | **+3:58** | **50.0 %** (901 ms) | **11.5 min** | +15:28 (un-ack'ed) | +18:28 |
| latch (R-latch) | +2:18 | +2:28 | +2:35 | +18:18 | +18:28 | +18:28 (after repair) | stayed ack'ed | **0** | – | +18:28 |
| latch + hold (R-hold) | +2:18 | +2:28 | +2:36 | +19:18 | +19:28 | +19:28 (after repair) | stayed ack'ed | **0** | – | +19:28 |

Insufficient-evidence signals in Alerta (severity `informational`): R-unk and R-insuff open **+3:58** (27 s after
the loss), closed +14:58 (evidence sufficient again after the restore).

### 4.2 Mode `sdremove` (removed from file_sd): loss +3:31, restored +13:01, repaired +16:02

| Rule | fires | incident opened | ack'ed | rule resolves | AM `resolved` | **incident closed** | SLI while closed (client p99) | **closed while users affected** | re-opened | final close |
|---|---|---|---|---|---|---|---|---|---|---|
| plain p99 (R-H3q-dest) | +2:19 | +2:29 | +2:35 | +5:49 | +5:59 | **+5:59** | **49.8 %** (912 ms) | **9.5 min** | +15:29 (un-ack'ed) | +18:29 |
| `keep_firing_for: 5m` (R-kff) | +2:19 | +2:29 | +2:36 | +10:49 | +10:59 | **+10:59** | **49.7 %** (915 ms) | **4.5 min** | +15:29 (un-ack'ed) | +23:29 |
| up-count gate (R-H2) | +2:19 | +2:29 | +2:36 | +3:49 | +3:59 | **+3:59** | **49.9 %** (911 ms) | **11.5 min** | +15:29 (un-ack'ed) | +18:29 |
| latch (R-latch) | +2:19 | +2:29 | +2:36 | +18:19 | +18:29 | +18:29 (after repair) | stayed ack'ed | **0** | – | +18:29 |
| latch + hold (R-hold) | +2:19 | +2:29 | +2:36 | +19:19 | +19:29 | +19:29 (after repair) | stayed ack'ed | **0** | – | +19:29 |

Insufficient-evidence signals: R-unk and R-insuff open **+3:59**, closed +15:29.

In `sdremove` the gate resolves because the removed pods have no `up` series, so `count(up == 1)` drops to 2 < 3;
the latch keeps firing because the oracle still reports four Ready pods, two of which have no fresh telemetry.

### 4.3 Figures (one PNG per rule and mode)

Each figure: top = client-side p99 (probe) vs the p99 the rules see; middle = user SLI; bottom = Prometheus alert
state (top bar) and the Alerta incident status (bottom bar: open / ack'ed / closed) with every Alertmanager webhook.

| Rule | `block` | `sdremove` |
|---|---|---|
| plain p99 | [fig](results/run_A/block/fig_paperS_H3q_dest.png) | [fig](results/run_A/sdremove/fig_paperS_H3q_dest.png) |
| `keep_firing_for: 5m` | [fig](results/run_A/block/fig_paperS_kff5m.png) | [fig](results/run_A/sdremove/fig_paperS_kff5m.png) |
| up-count gate | [fig](results/run_A/block/fig_paperS_H2_gate.png) | [fig](results/run_A/sdremove/fig_paperS_H2_gate.png) |
| latch (+ R-unk, R-insuff) | [fig](results/run_A/block/fig_paperS_latch.png) | [fig](results/run_A/sdremove/fig_paperS_latch.png) |
| latch + hold (+ R-unk, R-insuff) | [fig](results/run_A/block/fig_paperS_latch_hold.png) | [fig](results/run_A/sdremove/fig_paperS_latch_hold.png) |
| all five rules | [fig](results/run_A/block/fig_overview.png) | [fig](results/run_A/sdremove/fig_overview.png) |

Suggested paper figure: `results/run_A/block/fig_overview.png` (or the plain-rule and latch + hold pair).

### 4.4 What the consumer did, step by step (plain rule, `block`)

1. +2:28 Alertmanager `firing` → Alerta creates the incident (`Rule #ALL-*`, `open`, `critical`).
2. +2:35 on-call ACK (`Rule #OPEN-1`, `ack`).
3. +3:31 the two faulty pods' telemetry is lost; users still get 50 % of requests in ≈ 900 ms.
4. +5:48 the p99 over the two remaining pods is ≈ 100 ms, so the rule resolves; +5:58 Alertmanager sends `resolved`.
5. +5:58 Alerta maps `resolved` to severity `normal` and auto-closes the ACK'ed incident
   (`Rule #CLS-* STATE=ack … => SEVERITY=normal, STATUS=closed`). No operator action is involved.
6. +13:00 telemetry returns; the rule needs `for: 2m` again; +15:28 Alerta re-opens the incident as `open`
   (`Rule #CLS-3`): the earlier acknowledgement is not restored.
7. +16:00 fault repaired; +18:28 resolved and closed (a correct close).

## 5. Reproduction, run B (`results/run_B/`)

Produced on 13 Oct 2026 (16:58–17:55 IST) by the one-command script `run_demo.ps1` exactly as documented in §7, on
the same host while it was heavily loaded by other work (CPU ≈ 99 %); no poll gaps > 6 s in either mode
(`run_demo_console.log`, exit code 0). The isolated consumer check gave the same four outcomes as before
(`results/consumer_check.json`). Timelines (`results/run_B/TIMELINES.md`; figures in `results/run_B/<mode>/`):

| Rule | `block`: rule resolves → **incident closed** | closed while users affected (SLI, client p99) | `sdremove`: rule resolves → **incident closed** | closed while users affected (SLI, client p99) |
|---|---|---|---|---|
| plain p99 | +5:49 → **+5:59** | **9.5 min** (49.9 %, 896 ms) | +5:48 → **+5:59** | **9.5 min** (50.0 %, 898 ms) |
| `keep_firing_for: 5m` | +10:49 → **+10:59** | **4.5 min** (50.0 %, 893 ms) | +10:48 → **+10:59** | **4.5 min** (50.0 %, 898 ms) |
| up-count gate | +3:49 → **+3:59** | **11.5 min** (49.9 %, 899 ms) | +3:48 → **+3:59** | **11.5 min** (50.0 %, 899 ms) |
| latch | +18:19 → +18:29 (after repair +16:01) | 0 (stayed ack'ed) | +18:18 → +18:29 (after repair +16:00) | 0 (stayed ack'ed) |
| latch + hold | +19:19 → +19:29 (after repair +16:01) | 0 (stayed ack'ed) | +19:18 → +19:29 (after repair +16:00) | 0 (stayed ack'ed) |

Fault start → fire +2:18/+2:19, incident opened +2:29, ACK +2:35/+2:37, loss +3:32/+3:31, restore +13:01/+13:00,
non-latched incidents re-opened un-ack'ed +15:29. Insufficient-evidence signals open +3:59, closed +14:59 in both
modes. Ground truth while the telemetry was lost: SLI 49.9 % / 50.0 % (client p99 901 / 899 ms, n ≈ 4 550).

**Agreement with run A:** every page-incident time (fire, open, resolve, `resolved` webhook, close, re-open, final
close) is within ±1 s across the 2 runs × 2 modes, and all closed-while-affected durations are identical
(11.5 / 9.5 / 4.5 / 0 / 0 min). The only larger difference is the close of the insufficient-evidence signals in
`sdremove` (+15:29 in run A, +14:59 in run B), one 30 s evaluation, i.e. when the restored pods' 2 min coverage
window first counted ≥ 22 samples. One baseline blip in run B `block` (SLI 99.8 %, client p99 133 ms before the
fault) reflects the host load and does not overlap the fault.

## 6. Limits

- **Synthetic service, one host.** The four "pods" are threads of one Python process; the fault is injected latency,
  not netem; there is no Kubernetes, Istio or real Sock Shop. The demo shows the consumer mechanism, not RQ4's
  effect sizes (those come from the pre-registered cluster runs, `testbed/`).
- **n = 1 per mode per run**, two runs; descriptive only. Timings are deterministic up to the 30 s evaluation
  grid, `for: 2m`, the 2 m rate window and Alertmanager's `group_wait`/`group_interval`, which is why run A, run B
  and the two modes agree to within about a second.
- **Closed-while-affected durations are scenario-bounded lower bounds.** They end when the driver restores
  telemetry (120 s after the last non-latched close). With a persistent loss the plain, kff and gate incidents
  would have stayed closed until the fault itself was repaired; the kff value (4.5 min) is the most truncated.
- **Rule adaptation.** The source-reporter rule (and the source-reported control) are not exercised; severities and
  summaries were added for Alerta (§3). All other kept expressions are byte-identical to the locked file.
- **Consumer configuration.** Alerta runs with shipped defaults except `AUTH_REQUIRED = False` and a Windows log-file
  setting. No `ALERT_TIMEOUT`/housekeeping effect occurs within a run (default timeout 86 400 s). One consumer was
  run; for Grafana OnCall the same consequence is inferred from its documentation only (§2, quote 5).
- **The "on-call" is scripted** (ACK 5 s after all five incidents are open); we do not model what a human would do
  after an auto-close (e.g. stop investigating). The re-open after the restore arrives un-acknowledged, i.e. it would
  page again under a typical escalation policy; we did not run an escalation policy.
- **Host.** Windows, shared and heavily loaded during run B (CPU ≈ 99 % from other workloads). Poll gaps > 6 s
  are recorded in `events.json` (`run_stop.poll_gaps_over_6s`).
- An earlier reproduction attempt (13 Oct 14:51 IST) aborted before the scenario because Prometheus did not report
  ready within 60 s on the loaded host; its partial output is kept in `results/invalid_repro_attempt1/` and is not
  used. The start-up wait was raised to 300 s (`driver.py`, `start_stack`); nothing else changed.

## 7. Reproduce (one command)

From the Paper S root, on Windows with Python 3.12 (no Docker; ports 19120–19139 must be free):

```powershell
powershell -ExecutionPolicy Bypass -File replay\consumer_demo\run_demo.ps1
```

It creates `replay\consumer_demo\.venv` from `requirements.lock.txt` if missing, runs the isolated consumer check
(`results/consumer_check.json`), regenerates `config/` from the locked rules, runs both modes
(`results/block/`, `results/sdremove/`, ≈ 30 min each) and the analysis (`results/TIMELINES.md`, `summary.json`,
figures). Prometheus and Alertmanager are taken from `$PS_TOOLS\`. Other entry points:
`run_demo.ps1 -Analyze` (analysis only), `run_demo.ps1 -ConsumerCheck`; with the venv's Python, from `scripts\`:
`driver.py run <block|sdremove>`, `driver.py cleanup` (stops only processes recorded in `run\<mode>\pids.json`,
matched by PID and create time), `analyze.py <results dir>` (re-analyse an archived run, e.g. `..\results\run_A`).
Run A and run B are archived copies of `results/block` and `results/sdremove`.

## 8. Files

- `CONSUMER_DEMO.md` (this file); `run_demo.ps1`; `requirements.txt`, `requirements.lock.txt`.
- `config/`: `paper-s-rq4.consumer.rules.yml`, `ADAPTATION.json` (diff vs. the locked rules), `alertmanager.yml`.
- `scripts/`: `driver.py`, `service.py`, `probe.py`, `recorder.py`, `alerta_server.py`, `alerta_settings.py`,
  `consumer_check.py`, `gen_config.py`, `analyze.py`, `common.py`.
- `results/run_A/`, `results/run_B/`: per mode `events.json`, `driver.log`, `am_notifications.jsonl` (every
  webhook), `alerta_alerts.json` (final Alerta state with full history), `alerta_state_transitions.txt` (Alerta's
  own state-machine log), `polls.jsonl` (1 Hz Prometheus rules + Alerta), `probe.jsonl` (every probe request),
  `prometheus_end.json`, `alertmanager_end.json`, `timeline.csv`, `sli_10s.csv`, the configs used, `promtool.txt`,
  figures; per run `TIMELINES.md`, `summary.json`.
- `results/consumer_check.json` (run B), `results/consumer_check_attempt1.json` (earlier, identical outcome).
- `results/invalid_repro_attempt1/`: aborted attempt, not used. `run/`: scratch (databases, TSDB, process logs).
