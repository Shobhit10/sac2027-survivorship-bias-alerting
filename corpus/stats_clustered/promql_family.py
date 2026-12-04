"""Expression families for alert rules: a token-level PromQL normaliser (no full parser).

Levels (each a SHA-1 of the canonical token string):

* F0 -- the corpus' own `expr_family_key` = sha1(normalize_ws(expr)): whitespace/comments only (reference).
* F1 -- primary family (task definition): numeric constants -> `N` (incl. a unary sign, `Inf`, `NaN`, hex),
  durations (`5m`, `1h30m`, range/subquery/offset) -> `D`, every string literal (label-matcher values; also the
  string arguments of `label_replace`/`label_join`/`count_values`) -> `S`, Go/Helm templates `{{...}}` -> `T`,
  comments dropped, whitespace canonicalised (tokens joined by one space). Kept: metric names, label names in
  matchers and in grouping/matching lists, matcher operators, functions, aggregation operators, binary/set
  operators, `bool`, modifiers. Canonicalisation: PromQL keywords/aggregators lower-cased; matchers inside one
  selector sorted; label lists of `by/without/on/ignoring/group_left/group_right` sorted and de-duplicated;
  empty `{}` after a metric name dropped; trailing `sum(x) by (l)` moved to the prefix form `sum by (l) (x)`;
  redundant parentheses around the whole expression dropped.
* F2 -- coarse sensitivity: F1 and, in addition, label matchers removed entirely (selector -> metric name), so
  rules that differ only in which labels they filter on also share a family.
"""
from __future__ import annotations

import hashlib
import re

TOKEN_RE = re.compile(r"""
    (?P<ws>\s+)
  | (?P<comment>\#[^\n]*)
  | (?P<tmpl>\{\{.*?\}\})
  | (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`)
  | (?P<dur>(?:\d+(?:\.\d+)?(?:ms|[smhdwy]))+(?![A-Za-z0-9_:]))
  | (?P<num>0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?(?![A-Za-z0-9_:]))
  | (?P<ident>[A-Za-z_:][A-Za-z0-9_:]*)
  | (?P<op>==|!=|=~|!~|>=|<=|[-+*/%^<>=,(){}\[\]@])
  | (?P<other>.)
""", re.X | re.S)

AGGREGATORS = {"sum", "min", "max", "avg", "group", "stddev", "stdvar", "count", "count_values", "bottomk", "topk",
               "quantile", "limitk", "limit_ratio"}
GROUPING = {"by", "without", "on", "ignoring", "group_left", "group_right"}
KEYWORDS = AGGREGATORS | GROUPING | {"and", "or", "unless", "bool", "offset", "atan2"}
BINOPS = {"+", "-", "*", "/", "%", "^", "==", "!=", ">", "<", ">=", "<=", "and", "or", "unless", "atan2"}


def _lex(expr):
    out = []
    for m in TOKEN_RE.finditer(expr):
        kind = m.lastgroup
        v = m.group()
        if kind in ("ws", "comment"):
            continue
        if kind == "tmpl":
            out.append(("tmpl", "T"))
        elif kind == "str":
            out.append(("str", "S"))
        elif kind == "dur":
            out.append(("dur", "D"))
        elif kind == "num":
            out.append(("num", "N"))
        elif kind == "ident":
            lv = v.lower()
            if lv in ("inf", "nan"):
                out.append(("num", "N"))
            elif lv in KEYWORDS:
                out.append(("kw", lv))
            else:
                out.append(("ident", v))
        else:
            out.append((kind, v))
    # fold a unary sign into the following numeric constant
    folded = []
    for i, t in enumerate(out):
        if t[1] in ("-", "+") and i + 1 < len(out) and out[i + 1][0] == "num":
            prev = folded[-1] if folded else None
            if prev is None or prev[1] in BINOPS or prev[1] in ("(", ",", "[", "{", "bool", "offset", "@"):
                continue
        folded.append(t)
    return folded


def _group_tokens(toks, coarse):
    """Collapse selectors `{...}` and grouping label lists into single canonical tokens."""
    res = []
    i, n = 0, len(toks)
    while i < n:
        kind, v = toks[i]
        if v == "{":
            j, depth = i + 1, 1
            while j < n and depth:
                if toks[j][1] == "{":
                    depth += 1
                elif toks[j][1] == "}":
                    depth -= 1
                j += 1
            inner = toks[i + 1:j - 1]
            items, cur = [], []
            for t in inner:
                if t[1] == ",":
                    if cur:
                        items.append("".join(x[1] for x in cur))
                    cur = []
                else:
                    cur.append(t)
            if cur:
                items.append("".join(x[1] for x in cur))
            after_metric = bool(res) and res[-1][0] == "ident"
            if coarse:
                items = [x for x in items if x.startswith("__name__")]
            items = sorted(set(items))
            if items or not after_metric:
                sel = "{" + ",".join(items) + "}"
                if after_metric:
                    res[-1] = ("ident", res[-1][1] + sel)
                else:
                    res.append(("sel", sel))
            i = j
            continue
        if kind == "kw" and v in GROUPING and i + 1 < n and toks[i + 1][1] == "(":
            j = i + 2
            labels = []
            while j < n and toks[j][1] != ")":
                if toks[j][1] != ",":
                    labels.append(toks[j][1])
                j += 1
            res.append(("grp", v + "(" + ",".join(sorted(set(labels))) + ")"))
            i = j + 1
            continue
        res.append((kind, v))
        i += 1
    return res


def _match(toks, i):
    depth = 0
    for j in range(i, len(toks)):
        if toks[j][1] == "(":
            depth += 1
        elif toks[j][1] == ")":
            depth -= 1
            if depth == 0:
                return j
    return None


def _reorder_aggregations(toks):
    """`agg (body) by(l)` -> `agg by(l) (body)` (prefix form); repeated until no change."""
    changed = True
    while changed:
        changed = False
        for i, (kind, v) in enumerate(toks):
            if kind == "kw" and v in AGGREGATORS and i + 1 < len(toks) and toks[i + 1][1] == "(":
                j = _match(toks, i + 1)
                if j is not None and j + 1 < len(toks) and toks[j + 1][0] == "grp" and \
                        toks[j + 1][1].split("(")[0] in ("by", "without"):
                    toks = toks[:i + 1] + [toks[j + 1]] + toks[i + 1:j + 1] + toks[j + 2:]
                    changed = True
                    break
    return toks


def _strip_outer(toks):
    while len(toks) >= 2 and toks[0][1] == "(" and _match(toks, 0) == len(toks) - 1:
        toks = toks[1:-1]
    return toks


def canonical(expr: str, level: str = "F1") -> str:
    toks = _lex(expr or "")
    toks = _group_tokens(toks, coarse=(level == "F2"))
    toks = _reorder_aggregations(toks)
    toks = _strip_outer(toks)
    return " ".join(v for _, v in toks)


def family_key(expr: str, level: str = "F1") -> str:
    return hashlib.sha1(canonical(expr, level).encode("utf-8")).hexdigest()


if __name__ == "__main__":
    tests = [
        ('increase(kube_pod_container_status_restarts_total{namespace=~"a|b"}[15m]) > 3',
         'increase(kube_pod_container_status_restarts_total{namespace=~"zzz"}[1h]) > 10'),
        ('sum(rate(x_total{job="a", code=~"5.."}[5m])) by (job) / sum(rate(x_total[5m])) by (job) > 0.05',
         'sum by(job)(rate(x_total{code=~"4..",job="b"}[1m]))/sum by (job) (rate(x_total[1m]))>0.1'),
        ('(up{job="node"} == 0)', 'up{job="other"}==0'),
        ('node_load1 > -1', 'node_load1 > 2e3'),
        ('up{} == 0', 'up == 0'),
        ('histogram_quantile(0.99, sum by (le) (rate(h_bucket[5m]))) > 1', 'histogram_quantile(0.5, sum by(le)(rate(h_bucket[10m]))) > 2'),
    ]
    for a, b in tests:
        ca, cb = canonical(a), canonical(b)
        print(ca == cb, "|", ca, "|", cb)
    print(canonical('up{job="a",instance="b"} == 0', "F2"), "|", canonical("up == 0", "F2"))
    print(canonical('a and on (instance) b'), "|", canonical('a and on() b'))
