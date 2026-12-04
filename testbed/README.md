# Live-study harness (Kubernetes + Istio)

The live studies of Sections 3 and 5 ran on one Kubernetes 1.35.6 cluster with the Istio 1.30.3 mesh, Sock Shop and
Online Boutique, and a dedicated Prometheus 3.13.2 per application instance (scrape every 5 s, one rule group evaluated
every 30 s, so all rules see the same data). The four live studies (staged loss with its long-loss study, sample limit,
push pipeline, within-pod loss) were protocol-locked as the paper states: the SHA-256 of the protocol and analysis
plan was recorded locally before the first confirmatory trial (`PROTOCOL.sha256`, `LONGLOSS_LOCK.json` or `LOCK.md`),
without an external registry. The cost study followed a protocol with pre-set budgets written before any measurement
(`guard_cost/PROTOCOL.md`). The protocols here are copies with the authors' cluster details (node and pool names, process notes)
redacted, so their own hashes differ from the recorded ones. The scripts were changed only to turn paths, node names
and images into parameters and to remove process notes from comments; where a hashed script
was changed, its hash differs from the recorded one too. The authors' amendment records are not included; deviations that
affect reported numbers are stated in the paper (for example the two quarantined trials of the live guard study).

| Folder | Study (paper) | Loss | What is here |
|---|---|---|---|
| `staged_loss/` | live guard study and its long-loss study (Sec. 3.1, 5.2, 5.4; Fig. 3 row 1, Fig. 6) | scrape block (the slow pods' metrics port closed to the alerting Prometheus by an iptables rule), discovery removal (the slow pods leave the target list), stressed variants | protocol, renderer of the monitor/inventory/driver manifests (`infra/`), in-cluster driver and injector (`driver/`), trial plans, analysis (`analysis/`) |
| `sample_limit/` | loss caused by the fault (Sec. 3.2; Fig. 3 row 2) | an injected database fault (Toxiproxy) makes two catalogue replicas answer HTTP 500; their sidecars export new series and exceed the calibrated `sample_limit`, so Prometheus rejects their scrapes | protocol, manifests (`k8s/`), driver, calibration and trial plans, rules, `analyze_cc.py` |
| `otel_push/` | push pipeline (Sec. 3.3; Fig. 3 row 3) | OpenTelemetry demo shipping service x4 -> Collector -> Prometheus OTLP receiver; export dropped on the network (A_a) or by a Collector filter (A_b) | protocol, manifests, driver, injector, rule and promtool test generators, analysis and report scripts |
| `within_pod/` | within-pod loss (Sec. 5.3; Fig. 6 last row) | Prometheus stops ingesting the slow replicas' bucket series above 150 ms by a metric-relabel drop switched by a config reload (`infra/cfgswitch.py`); lower buckets and `up` continue | protocol, renderer, driver (generated from the long-loss driver), `analyze.py` |
| `guard_cost/` | cost of the guard (Sec. 5.5; Table 2 rows 4-5) | none (synthetic exporters, 10-200 pods, pod churn) | protocol, Job manifest, supervisor and exporter, rule generator, analysis |

## Running on your own cluster

You need a cluster you may modify (namespaces, namespaced Roles, a few pods), Istio with sidecar injection, the
applications (Sock Shop: https://github.com/microservices-demo/microservices-demo; Online Boutique:
https://github.com/GoogleCloudPlatform/microservices-demo; OpenTelemetry demo 3.0.0), `kubectl`, and Python 3.12.

1. **Placement.** The study pinned the target replicas and the infrastructure pods to fixed nodes. The renderers read
   node names from environment variables; unset means no node pinning:
   `PS_NODES_SOCKSHOP`, `PS_NODES_BOUTIQUE` (comma-separated, four nodes each in the study), `PS_AVOID_NODES` (nodes
   the infrastructure pods avoid), and for the additional Sock Shop instances `PS_NODES_SS2_CATALOGUE`,
   `PS_NODE_SS2_SUPPORT`, `PS_NODES_SS3_CATALOGUE`, `PS_NODE_SS3_SUPPORT` (`render_a4.py`) and
   `PS_NODES_WPA_CATALOGUE`, `PS_NODE_WPA_SUPPORT`, `PS_NODES_WPB_CATALOGUE`, `PS_NODE_WPB_SUPPORT` (`render_wp.py`).
   Hand-written manifests (`sample_limit/k8s/`, `otel_push/manifests/`) name the nodes `node-NN` in their
   `nodeAffinity`; replace them with your node names or delete the affinity block.
2. **Images.** The manifests pin public images by digest (Prometheus, Alertmanager, kube-state-metrics, curl, netshoot,
   Toxiproxy, the application images). The Python helper pods use `python:3.12-slim`.
3. **Render and deploy** (live guard study):
   `python -B testbed/staged_loss/infra/render_infra.py` writes `infra/out/` (namespace `ps-v2c`, RBAC, inventory
   shim, one monitor per application with the rule group of `guard/rules/live/`, driver Job and its plan). The
   additional instances are copies of the running Sock Shop namespace: save
   `kubectl get deploy,svc,pod -n sock-shop -o json` snapshots into `infra/snap/` (`sockshop_deploys.json`,
   `sockshop_svcs.json`, `sockshop_pods.json`, and `orders-index-patch.json` for `render_a4.py`; `sockshop_cms.json`
   for `render_wp.py`) before running `render_a4.py` / `render_wp.py`.
4. **Injection.** Network delay (netem, 400 ms on two of four replicas) and the scrape block (iptables on the pod's
   eth0, port 15020 from the alerting Prometheus only) are applied by `driver/inj_v2c.sh` from a per-node debug pod
   (`kubectl debug node/...`, netshoot) or, in the `eph` variant (`inj_v2c_eph.sh`), from an ephemeral container in
   the target pod with `NET_ADMIN` and `NET_RAW` only. Every injection is transactional, has a self-limiting watchdog and is
   verified on removal.
5. **Prober.** An independent prober requests a front-end page about once a second; the user-facing SLI is degraded
   when more than 10 % of the probes in the last 60 s fail or exceed 250 ms (Boutique: a per-trial limit of 250-400 ms).

In a staged-loss trial the fault starts at minute 2, the loss lasts from minute 8 to 18 and the fault ends at minute 20;
the live guard study ran 100 trials in four parallel streams (three Sock Shop instances, one Boutique). The drivers write per-trial raw records (`meta.json`,
`events.jsonl`, Prometheus range exports of the rules, alerts and buckets, prober log, Alertmanager notifications);
`analysis/analyze_v2c.py` turns them into `trials.json` and `summary.json` (`data/staged_loss/analysis/`).

## Re-running the analysis

The raw per-trial records are not in this repository but in the file `sac2027_raw_deposit_v1.zip` of the same Zenodo deposit (https://doi.org/10.5281/zenodo.24842391); `data/README.md` lists their size per study. The commands, as run:

```
python -B testbed/staged_loss/analysis/analyze_v2c.py <raw_ss> <raw_ss2> <raw_ss3> <raw_ob> --out <dir>
python -B testbed/staged_loss/analysis/make_results.py <dir> <dir>/RESULTS_TABLES.md <dir>/results_v2c_live.json
python -B testbed/staged_loss/analysis/kff_extrapolate.py <raw dirs> --trials-json <dir>/trials.json --out <dir>/kff_extrapolated.json
python -B testbed/staged_loss/analysis/longloss_analysis.py <raw_ll_ss2> <raw_ll_ss3> --out <dir2>
WP_RAW=<raw> WP_OUT=<dir> python -B testbed/within_pod/analyze.py
cd testbed/sample_limit/driver && python analyze_cc.py trials <raw trials dir> <out>
python testbed/otel_push/scripts/make_report.py <raw main dir> <out>/results.json <out>/fr_table_fragment.md
cd testbed/guard_cost/analysis && python analyze.py --results <raw_main/c7-main> --out <dir> && python make_tables.py <dir>
```

`make_results.py` runs on the shipped `trials.json` and `summary.json` and reproduces `results_v2c_live.json` byte for
byte (`python analysis/reproduce_paper.py --regen`).
