# pint 0.89.2 online configuration against a LOCAL, EMPTY Prometheus 3.15.0 (127.0.0.1 only; no cluster, no targets).
# Only the online checks whose verdict depends on the server configuration alone (not on stored series) are
# meaningful against an empty TSDB: alerts/absent (global scrape_interval), promql/rate (range vs scrape_interval),
# promql/range_query and promql/offset (retention), promql/features (flags), alerts/external_labels.
# The run selects them with --enabled; see scripts/run_pint_online_empty.ps1.
prometheus "local-empty" {
  uri     = "http://127.0.0.1:19190"
  timeout = "30s"
  include = [".*"]
}
