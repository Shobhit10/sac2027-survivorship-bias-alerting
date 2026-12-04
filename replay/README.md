# Replays and local drills

Everything here runs on one machine (127.0.0.1) with real Prometheus, Alertmanager and Grafana binaries and synthetic
exporters, or with promtool; no cluster is needed. The binaries are not included (Prometheus 3.15.0 and 3.13.2,
Alertmanager 0.33.1, Grafana 13.2.3, from their official release pages). Tool locations are read from environment
variables: `PROMTOOL` (promtool 3.15.0), `PS_TOOLS` (a folder with `prometheus-3.15.0.windows-amd64/`, `grafana-13.2.3/`,
as used by the local semantics study), `GRAFANA_HOME` (Grafana 13.2.3 for the protections drill), `DRILL_PROMETHEUS`
(Prometheus 3.13.2 server; default `prometheus` on `PATH`) and `DRILL_ALERTMANAGER` (Alertmanager 0.33.1; default
`restart_drills/drill2b_alertmanager/tools/alertmanager-0.33.1.windows-amd64/alertmanager.exe`). The drills were run on
Windows; on Linux and macOS point these variables at the Linux/macOS release binaries.

| Folder | Paper | What it does | Re-run (offline) |
|---|---|---|---|
| `semantics_promtool/` | Sec. 2, Fig. 2 | the Prometheus 3.15.0 rule tester replays 14 rules under nine loss variants (staleness marker or gap, partial or total, return of the lost pods) and reads the firing state back at every minute | `cd replay/semantics_promtool && PROMTOOL=... python rq1_offline.py` (also `rq1_l3ab.py`); outputs as in `data/semantics/promtool/` |
| `semantics_local/` | Sec. 2, Fig. 2 | live Prometheus 3.15.0 and Grafana 13.2.3 watch six synthetic pods, two of which turn faulty and lose telemetry in four ways (HTTP 500, timeout, port closed, file_sd removal) | `driver.py` with `stack.py`, `exporters.py`, `gen_configs.py`; summary in `data/semantics/local/` |
| `protections_drill/` | Fig. 2 (protocol-locked) | eight lanes (four with partial, four with total loss) of synthetic exporters + Prometheus 3.13.2 + Grafana 13.2.3: which protection (absent(), keep_firing_for, Grafana NoData, v2c) catches each loss shape | `python replay/protections_drill/analyze.py --logs data/protections_drill/logs --out <dir>` reproduces `summary.json` and `HEADLINE.json` byte for byte |
| `restart_drills/drill2_restart/` | Table 2, Sec. 5.5 (protocol-locked) | Prometheus 3.13.2 killed and restarted during a held incident (3 s, 15 s, 120 s, double restart) with v2c and the persisted-state variant | per-incident results in `data/restart_drills/drill2_restart/` |
| `restart_drills/drill2b_alertmanager/` | Table 2, Sec. 5.5 (protocol-locked) | the same with Alertmanager 0.33.1 behind each Prometheus: does Alertmanager close the incident after a restart? | `data/restart_drills/drill2b_alertmanager/summary.json` |
| `restart_drills/drill2c_mitigation/` | Sec. 5.5, Table 3 (protocol-locked) | the two candidate mitigations: Prometheus flags `--rules.alert.resend-delay=3m --rules.alert.for-grace-period=1m` (M1) and an amnesia hold (M2) | `data/restart_drills/drill2c_mitigation/summary.json` |
| `restart_drills/drill2d_ha_restart/` | Sec. 5.5, Table 3 (protocol-locked) | outages of 5-15 min for one monitor and for a replica pair with the tested setting | `data/restart_drills/drill2d_ha_restart/` |
| `alerta/` | Sec. 5.2 | replays each trial's recorded Alertmanager notifications into the unmodified Alerta 9.1.0 incident tool (`pip install alerta-server==9.1.0 waitress psycopg2 pgserver`) | needs the raw notifications; result in `data/staged_loss/alerta_replay.json` |

The 10-minute `keep_firing_for` hold of Figure 6 and the hold grid of 0-30 minutes are replays of the recorded series
(`testbed/staged_loss/analysis/kff_extrapolate.py` and the `kff*_sim` rules in the per-trial records).

Each drill folder holds the locked protocol (`PROTOCOL.md` with `PROTOCOL.sha256` or `LOCK.md`), the harness
(`harness/`: chain driver, synthetic exporter, webhook receiver), the rule files and the analysis scripts. The raw runs
(Prometheus and Alertmanager process logs, polls, webhook logs; 2-20 MB per drill) are not included; the analysis
outputs in `data/restart_drills/` are the per-incident and per-row results behind the paper's counts.
