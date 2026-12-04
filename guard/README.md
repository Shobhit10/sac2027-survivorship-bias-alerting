# Guard v2c and the simple latch (Prometheus rules)

Guard v2c (Section 5 of the paper) keeps a firing alert until an independent inventory of the serving (Ready) pods,
read by kube-state-metrics from the Kubernetes API, confirms complete evidence: every inventoried pod was scraped at
every attempt in the rate window, all its remembered bucket series (slots) are present, and no counter decrease or lost
counter offset distorts the rate. While the evidence is insufficient the alert stays firing and a separate `Unknown`
alert informs the on-call engineer. The guard lives entirely in the rule group (it reads the previous firing state from
`ALERTS`), so it needs no change to Prometheus or Alertmanager. *v2c with hold* also waits for three sufficient
evaluations in a row. The *simple latch* is the weaker guard: it only checks that the Ready pods were scraped and have
usable rates.

## Files

```
rules/v2c.sock-shop.rules.yml          guard v2c for a classic-histogram p99 alert (Sock Shop catalogue, 13 buckets,
                                       threshold 150 ms): records paperS:catalogue_* and alerts paperS_latch (v2c),
                                       paperS_latch_hold (v2c with hold), paperS_unknown, paperS_insufficient, plus
                                       the public-shape alerts of the same group
rules/v2b.sock-shop.rules.yml          its predecessor; make_v2c_rules.py derives v2c from it (obligation X)
rules/public_shapes_and_simple_latch.{sock-shop,boutique}.rules.yml
                                       the public-shape rules (plain p99 paperS_H3q_dest, up-count gate
                                       paperS_H2_gate, 5-min keep_firing_for paperS_kff5m), the caller-side p99
                                       (paperS_H3q_src) and the simple latch (paperS_latch, paperS_latch_hold),
                                       as locked for the live studies; also as a PrometheusRule resource (.prometheusrule.yaml)
rules/live/v2c_live_{sock-shop,boutique}.rules.yml
                                       the rule group that ran in the live guard study: the locked rules above, v2c
                                       ported to the live bucket layout (suffix _v2c) and the matched baselines
                                       (availability hold B_availhold, absence hold B_cstar, last_over_time rewrite
                                       B_lot1h); RULES_MANIFEST.json records their SHA-256
make_v2c_rules.py                      v2b -> v2c (`--check` compares with the shipped file)
gen_rules_live.py                      the rules above -> rules/live/ (GUARD_LIVE_OUT=<dir> writes elsewhere)
tests/                                 promtool unit tests of the public shapes and the simple latch: a scrape-block
                                       scenario (tests_A_like.yml) and a partial refill (tests_partial_refill.yml)
```

The rule names keep the prefixes used in the study (`paperS`, `paperSOB2`); the paper's names map as: plain p99 =
`*_H3q_dest`, caller-side p99 = `*_H3q_src`, up-count gate = `*_H2_gate`, 5-minute hold = `*_kff5m`, simple latch =
`*_latch` (in the locked file), v2c = `*_latch_v2c` (live group) or `paperS_latch` (rules/v2c.sock-shop.rules.yml).

## Use on your own service

1. Replace the selectors: the histogram (`istio_request_duration_milliseconds_bucket{destination_workload=...,
   reporter="destination"}`), the pod regular expression of the service, the scrape job of the pods
   (`up{job="istio-pods-by-annotation",...}`) and the inventory (`kube_pod_status_ready{namespace=...,pod=~...}`).
   `gen_rules_live.py` shows the exact substitutions used for the second application and for a different bucket
   layout (13 vs 20 buckets).
2. Keep all rules of one alert in one rule group, so that the guard and the alert are evaluated at the same instant.
3. Route `*_unknown` to a person, not to a pager rule that auto-resolves.
4. For restarts of Prometheus during a held incident, the paper's tested setting is: store each guard decision as a
   recorded series, run Prometheus with `--rules.alert.resend-delay=3m --rules.alert.for-grace-period=1m`, and never
   restart two monitor replicas together (Table 3; `replay/restart_drills/`).

The guard's premises (Section 5.1): the inventory lists exactly the expected pods and never shrinks silently, every
slot was seen before the loss, scrape scheduling and timestamps are stable, a restart inside the window shows as a
counter decrease, loss only removes counts, and a departing pod does not restart in its last window. Outside them the
guard can fail (Figure 6, rows marked †). v2c does not apply to push pipelines, which have no `up` series.

## Checks

```
python -B guard/make_v2c_rules.py --check                   # v2c rules re-derived from v2b: identical
GUARD_LIVE_OUT=outputs/live python -B guard/gen_rules_live.py   # compare with guard/rules/live/ (identical)
cd guard/tests && promtool test rules tests_A_like.yml tests_partial_refill.yml       # SUCCESS (promtool 3.13.2 or 3.15.0)
promtool check rules guard/rules/*.yml guard/rules/live/*.yml
```
