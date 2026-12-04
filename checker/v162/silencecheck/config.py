"""Static configuration: identity labels, levels, classes and function tables."""
from __future__ import annotations

# Spec section 1: entity identity labels (configurable from the CLI).
DEFAULT_IDENTITY_LABELS = (
    "instance", "pod", "node", "kubernetes_node", "nodename", "host", "hostname",
    "container", "endpoint", "target", "job_instance", "pod_name",
)

# v1.2, condition C1b (DECISIONS D51): identity labels that are carried by series but do NOT pin a series
# to one target. `container` and `endpoint` name a role or port inside a target (and are often reused as
# application labels, e.g. an HTTP route), so equal values occur on many targets. Grouping or matching
# only on them pools. Configurable from the CLI (--nonpinning-labels).
DEFAULT_NONPINNING_LABELS = ("container", "endpoint")
# With relabelled `instance` values (e.g. a host name shared by several jobs), `instance` pins only together
# with `job` (--instance-relabelled). Off by default: the default Prometheus `instance` is host:port.
DEFAULT_INSTANCE_RELABELLED = False
# v1.6: the identity contract used when the caller gives no explicit identity configuration (api.classify*,
# run_checker.py). "exp" = the exporter-validated per-rule contract (iii) (contract.py); "def" = the 12-label
# default above (v1.0-v1.5). The environment variable SILENCECHECK_CONTRACT overrides it (e.g. "def").
import os as _os  # noqa: E402
DEFAULT_CONTRACT = _os.environ.get("SILENCECHECK_CONTRACT", "exp")
# v1.6.1 (F2, checker/v161/PREREG_V161.md): the reserved label of the hidden-target-key stress configuration S_H. It
# stands for whatever distinguishes targets that share the declared target key (metrics_path, a federation source,
# a port label); no rule names it.
HIDDEN_KEY_LABEL = "__silencecheck_hidden_target_key__"

# v1.2, gap U (DECISIONS D52): series that the scraper synthesises for every target. Under a scrape failure
# they keep reporting: `up` and the sample/series counts drop to 0, the duration moves either way.
# v1.4 (D104, discharge GAP-S2): the extra scrape metrics of Prometheus 3.15 (`extra_scrape_metrics`):
# scrape_body_size_bytes drops to 0; scrape_timeout_seconds and scrape_sample_limit keep their configured value
# (listed with the either-way series: an over-approximation of "unchanged").
SCRAPER_DOWN = frozenset({"up", "scrape_samples_scraped", "scrape_samples_post_metric_relabeling",
                          "scrape_series_added", "scrape_body_size_bytes"})
SCRAPER_BOTH = frozenset({"scrape_duration_seconds", "scrape_timeout_seconds", "scrape_sample_limit"})
SCRAPER_SYNTHETIC = SCRAPER_DOWN | SCRAPER_BOTH

LEVELS = ("L3", "L2-only", "deletion-safe", "absence-firing", "unsupported")
CLASSES = ("H3", "H2", "H3-fallback")
L3_SUBTYPES = ("L3a", "L3b")

CMP_OPS = {"==", "!=", ">", "<", ">=", "<="}
SET_OPS = {"and", "or", "unless"}
ARITH_OPS = {"+", "-", "*", "/", "%", "^", "atan2"}
FLIP_CMP = {">": "<", "<": ">", ">=": "<=", "<=": ">=", "==": "==", "!=": "!="}

# Aggregations outside the v0 fragment (spec section 2, "unsupported"); limitk/limit_ratio are
# experimental selection aggregations of the same kind as topk.
UNSUPPORTED_AGGS = {"topk", "bottomk", "count_values", "quantile", "limitk", "limit_ratio"}
SUPPORTED_AGGS = {"sum", "count", "max", "min", "avg", "stddev", "stdvar", "group"}
UNSUPPORTED_FNS = {"label_replace", "label_join", "quantile_over_time", "info"}

# Range functions (argument is a range vector).
RANGE_COUNTER_FNS = {"rate", "irate", "increase"}
RANGE_INHERIT_FNS = {"max_over_time", "min_over_time", "avg_over_time", "last_over_time",
                     "sum_over_time", "first_over_time", "quantile_over_time"}
RANGE_PRESENCE_FNS = {"count_over_time", "present_over_time"}
RANGE_OTHER_FNS = {"delta", "idelta", "deriv", "predict_linear", "changes", "resets",
                   "stddev_over_time", "stdvar_over_time", "mad_over_time",
                   "double_exponential_smoothing", "holt_winters",
                   "ts_of_max_over_time", "ts_of_min_over_time", "ts_of_last_over_time",
                   "ts_of_first_over_time"}
ABSENCE_FNS = {"absent", "absent_over_time"}
RANGE_FNS = (RANGE_COUNTER_FNS | RANGE_INHERIT_FNS | RANGE_PRESENCE_FNS | RANGE_OTHER_FNS
             | {"absent_over_time"})
# Functions whose values may be negative (domain assumption "values >= 0" may fail).
NEGATIVE_DOMAIN_FNS = {"delta", "idelta", "deriv", "predict_linear", "double_exponential_smoothing",
                       "holt_winters"}
# v1.2, condition C3 (DECISIONS D64): element functions that can turn non-negative values negative.
SIGN_CHANGING_FNS = {"ln", "log2", "log10", "sin", "cos", "tan"}

# Element-wise instant-vector functions that keep labels and are monotone non-decreasing.
MONOTONE_FNS = {"clamp_min", "clamp_max", "clamp", "round", "floor", "ceil", "sqrt", "exp", "ln",
                "log2", "log10", "sgn", "sort", "sort_desc", "sort_by_label", "sort_by_label_desc"}
# Element-wise, label-keeping, non-monotone (spec: abs -> {up, down}).
NONMONOTONE_FNS = {"abs", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh",
                   "asinh", "acosh", "atanh", "deg", "rad"}
TIME_OF_FNS = {"day_of_month", "day_of_week", "day_of_year", "days_in_month", "hour", "minute",
               "month", "year"}
CONST_FNS = {"time", "pi"}
HISTOGRAM_FNS = {"histogram_quantile", "histogram_fraction"}
NATIVE_HIST_FNS = {"histogram_avg", "histogram_count", "histogram_sum", "histogram_stddev",
                   "histogram_stdvar"}

KNOWN_FNS = (RANGE_FNS | ABSENCE_FNS | MONOTONE_FNS | NONMONOTONE_FNS | TIME_OF_FNS | CONST_FNS
             | HISTOGRAM_FNS | NATIVE_HIST_FNS | {"vector", "scalar", "timestamp", "label_replace",
                                                   "label_join", "info"})

# Metric-family suffixes stripped to detect ratios over "the same selector family".
FAMILY_SUFFIXES = ("_bucket", "_count", "_sum", "_total")
