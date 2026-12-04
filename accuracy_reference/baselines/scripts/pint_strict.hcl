# pint 0.89.2 "loss-oriented strict" configuration (offline; no prometheus blocks).
# Default checks plus the two configurable offline checks that a loss-aware operator could use as a policy:
#  - promql/aggregate: alert aggregations must keep the per-entity identity label `instance`
#    (a ban on pooling across scrape targets, the H3 survivorship mechanism);
#  - rule/for (keep_firing_for): every alert must set keep_firing_for >= 10m
#    (the Prometheus field documented against "false resolutions due to lack of data").
rule {
  match {
    kind = "alerting"
  }
  aggregate ".+" {
    keep     = ["instance"]
    severity = "warning"
    comment  = "loss policy: alert aggregations must keep the per-target identity label"
  }
  keep_firing_for {
    severity = "warning"
    min      = "10m"
    comment  = "loss policy: hold firing alerts through short telemetry gaps"
  }
}
