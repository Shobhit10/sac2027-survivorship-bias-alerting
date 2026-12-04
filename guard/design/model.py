"""Python re-implementation of the two PromQL pieces the v2b/v2c condition depends on, transcribed from
github.com/prometheus/prometheus v0.315.0 (Prometheus 3.15.0):
  extrapolated_rate  = promql/functions.go extrapolatedRate, float path, isCounter, no start timestamps,
                       no anchored/smoothed modifier (lines 452-627)
  bucket_quantile    = promql/quantile.go BucketQuantile (lines 105-168; coalesce + monotonic envelope)
Used ONLY to calibrate burst sizes on the complete world D* (sweep.py) and to cross-check Lemma 1' (lemma1_check.py);
every reported outcome comes from promtool 3.15.0 or the 3.15.0 engine library (oracle.exe).
"""
import math

SMALL_DELTA = 1e-12


def extrapolated_rate(samples, t_ms, range_ms, is_rate=True):
    """samples: [(t_ms, value)] sorted; reads the left-open window (t - range, t]. Returns None if < 2 samples."""
    w = [(t, v) for t, v in samples if t_ms - range_ms < t <= t_ms and not (isinstance(v, float) and math.isnan(v))]
    if len(w) < 2:
        return None
    range_start, range_end = t_ms - range_ms, t_ms
    first_t, first_v = w[0]
    last_t, last_v = w[-1]
    result = last_v - first_v
    for (_, pv), (_, cv) in zip(w, w[1:]):
        if cv < pv:
            result += pv
    n1 = len(w) - 1
    d_start = (first_t - range_start) / 1000
    d_end = (range_end - last_t) / 1000
    sampled = (last_t - first_t) / 1000
    avg = sampled / n1
    thr = avg * 1.1
    if d_start >= thr:
        d_start = avg / 2
    d_zero = d_start
    if result > 0 and first_v >= 0:
        d_zero = sampled * (first_v / result)
    if d_zero < d_start:
        d_start = d_zero
    if d_end >= thr:
        d_end = avg / 2
    factor = (sampled + d_start + d_end) / sampled if sampled != 0 else 1.0
    if is_rate:
        factor /= range_ms / 1000
    return result * factor


def clamp_binds(samples, t_ms, range_ms):
    """True iff the zero-point clamp changes durationToStart (exact test, needs sample timestamps)."""
    w = [(t, v) for t, v in samples if t_ms - range_ms < t <= t_ms]
    if len(w) < 2:
        return False
    first_t, first_v = w[0]
    result = w[-1][1] - first_v + sum(pv for (_, pv), (_, cv) in zip(w, w[1:]) if cv < pv)
    sampled = (w[-1][0] - first_t) / 1000
    avg = sampled / (len(w) - 1)
    d_start = (first_t - (t_ms - range_ms)) / 1000
    if d_start >= 1.1 * avg:
        d_start = avg / 2
    return result > 0 and first_v >= 0 and sampled * (first_v / result) < d_start


def x_ok(samples, t_ms, range_ms, k=1.1000001):
    """The v2c obligation X on one series: Delta == 0 or min * (n - 1) >= k * (max - min) over (t - range, t]."""
    w = [v for t, v in samples if t_ms - range_ms < t <= t_ms]
    if not w:
        return True
    lo, hi, n = min(w), max(w), len(w)
    return not (lo * (n - 1) < k * (hi - lo))


def bucket_quantile(q, buckets):
    """buckets: [(upper_bound, count)]; Prometheus BucketQuantile for classic buckets."""
    b = sorted(buckets, key=lambda x: x[0])
    if not b or not math.isinf(b[-1][0]):
        return math.nan
    co = []
    for ub, c in b:
        if co and co[-1][0] == ub:
            co[-1][1] += c
        else:
            co.append([ub, c])
    prev = co[0][1]
    for i in range(1, len(co)):
        cur = co[i][1]
        if cur == prev:
            continue
        if abs(prev - cur) <= SMALL_DELTA * max(abs(prev), abs(cur)):
            co[i][1] = prev
            continue
        if cur < prev:
            co[i][1] = prev
            continue
        prev = cur
    if len(co) < 2:
        return math.nan
    obs = co[-1][1]
    if obs == 0:
        return math.nan
    rank = q * obs
    idx = next((i for i in range(len(co) - 1) if co[i][1] >= rank), len(co) - 1)
    if idx == len(co) - 1:
        return co[-2][0]
    if idx == 0 and co[0][0] <= 0:
        return co[0][0]
    start, end, count = 0.0, co[idx][0], co[idx][1]
    if idx > 0:
        start = co[idx - 1][0]
        count -= co[idx - 1][1]
        rank -= co[idx - 1][1]
    return start + (end - start) * (rank / count)


def p99_of(series_by_le, t_ms, range_ms=120000):
    """series_by_le: {le_float: [list of sample lists]} -> histogram_quantile(0.99, sum by (le)(rate(...)))."""
    agg = []
    for le, lst in series_by_le.items():
        rs = [extrapolated_rate(s, t_ms, range_ms) for s in lst]
        rs = [r for r in rs if r is not None]
        if rs:
            agg.append((le, sum(rs)))
    return bucket_quantile(0.99, agg) if agg else math.nan
