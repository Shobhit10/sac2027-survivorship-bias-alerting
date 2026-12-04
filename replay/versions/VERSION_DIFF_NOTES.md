# Prometheus 3.13.2 (live engine) vs 3.15.0 (promtool / RQ5): do the rule-engine differences matter for RQ4?

Review item M6. Written 12 Oct 2026, offline. Sources: `src/v3.13.2_rules_*.go` and `src/v3.15.0_rules_*.go` (the
`rules/` package of each release tag), diff `prometheus_rules_diff_3.13.2_vs_3.15.0.txt`, promtool 3.13.2 fetched and
SHA-256-verified by `get_prometheus_3_13_2.py` (`get_prometheus_3_13_2.log`; revision `bb5dff00`, the cluster's
build).

## Verdict

**No difference in the alert lifecycle matters for this experiment.** The code that decides when an alert is pending,
firing, kept firing or resolved, and how `ALERTS` / `ALERTS_FOR_STATE` are written, is byte-identical. The changed
code adds tracing spans, swaps an error-type helper with an equivalent one, moves a logger default and deletes two
more per-group metrics when a group is removed. None of these changes the samples a rule produces, the evaluation
order or timing, or the state transitions.

## Function-level comparison (every top-level function of each file)

| File | Functions | Changed | Notes |
|---|---|---|---|
| `alerting.go` | 36 | **none** (file SHA-256 identical) | `(*AlertingRule).Eval` (pending → firing via `for`, `keep_firing_for` via `KeepFiringSince`, resolution and `resolvedRetention`), `forStateSample`, `sendAlerts`, the `ALERTS` series |
| `recording.go` | 20 | **none** (file SHA-256 identical) | recording-rule evaluation and output |
| `group.go` | 40 | `(*Group).Eval`, `NewGroupMetrics` | `RestoreForState` (the manager restore of `for` state after a restart, with `for-grace-period` / `for-outage-tolerance`), `cleanupStaleSeries`, `EvalTimestamp`, `CopyState` are **identical** |
| `manager.go` | 24 | `DefaultEvalIterationFunc`, `NewManager`, `(*Manager).Update` | see below |

## What changed, and why it does not matter here

1. **`(*Group).Eval` (group.go).** Additions only: span attributes (group, name, query offset, index, number of
   series), spans around the appender creation, the result appends and the commit. The error check for cancelled
   queries changes from `errors.As(err, &eqc)` to `errors.AsType[promql.ErrQueryCanceled](err)`, which tests the same
   error type in the same chain. After the commit, the error path is the same (`SetHealth(HealthBad)`,
   `SetLastError`). The order of rule evaluation, the stale-series bookkeeping (`seriesInPreviousEval`) and the
   sequential evaluation of a group without concurrent-evaluation flags are unchanged. The latch reads its own
   `ALERTS` series and the earlier recording rules of the same group, so sequential order is what matters, and it is
   unchanged.
2. **`NewGroupMetrics` (group.go).** A formatting change of one metric definition.
3. **`DefaultEvalIterationFunc` (manager.go).** A tracing span starting at the scheduled evaluation time and a
   "scheduleDelay" span. It still calls `g.Eval(ctx, evalTimestamp)` with the same timestamp, and the same metrics.
4. **`NewManager` (manager.go).** The nil-logger default is set before the components are built. The Prometheus
   server always passes a logger, so this only matters for library users.
5. **`(*Manager).Update` (manager.go).** When a group is removed, two more per-group metrics
   (`GroupLastRuleDurationSum`, `GroupLastRestoreDuration`) are deleted. On 3.13.2 these two series of the removed group
   may linger after the restore deletes `paper-s-rq4`. This is cosmetic; the restore checks the rules API, not these
   metrics.

## Outside the `rules/` package

The PromQL engine (`histogram_quantile`, `rate`, `count_over_time`, staleness), scraping (staleness markers when a
target disappears), Kubernetes service discovery and the TSDB are not in this diff. They are covered in two ways:
- **Offline, on the live version:** every rule file and unit test passes on **promtool 3.13.2** as well as 3.15.0
  (`../locked/PROMTOOL_RESULTS.txt`): the A-like scenario, the partial-refill scenario and the negative control on
  the v1.0 rules. promtool runs the same PromQL engine and rule-group evaluation as the server of its version.
- **Live, on the live version:** the pilot ran on 3.13.2 and showed the scrape-failure and discovery-removal
  mechanisms, staleness, sequential group evaluation and the `ALERTS` self-reference behaving as designed
  (`../../pilot/PILOT_REPORT.md` §5).

## Consequences for the protocol

- The main run uses the live engine 3.13.2. The driver records the build info at run start and STOPs (S10) unless it
  is 3.13.2 / `bb5dff00`; the pre-flight is NO-GO otherwise (G9). An engine upgrade before the run would need this
  comparison to be redone.
- The paper states both versions: RQ4 live = 3.13.2; promtool tests = 3.13.2 and 3.15.0; RQ5 live = 3.15.0. On the
  evidence above, the RQ4 and RQ5 alert-lifecycle results are comparable.
