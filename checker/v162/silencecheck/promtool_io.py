"""Low-level helpers for v1: promtool series notation, failure-output parsing, regex sampling."""
from __future__ import annotations

import math
import os
import re
import subprocess

try:  # Python >= 3.11
    import re._parser as sre_parse  # type: ignore
    import re._constants as sre_c  # type: ignore
except ImportError:  # pragma: no cover
    import sre_parse  # type: ignore
    import sre_constants as sre_c  # type: ignore

PROMTOOL = os.environ.get(
    "SILENCECHECK_PROMTOOL",
    r"promtool")


# ------------------------------------------------------------------------------- numbers / series --
def fnum(v):
    """Shortest exact text for a float (round-trips; integers without '.0')."""
    v = float(v)
    if math.isnan(v):
        return "NaN"
    if math.isinf(v):
        return "+Inf" if v > 0 else "-Inf"
    if v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    return repr(v)


def compress(values):
    """Encode a per-minute list (floats, 'stale', None=missing) in promtool series notation.

    `a+bxn` expands to n+1 values a, a+b, ..., a+n*b; `axn` to n+1 copies; `_xn` to n+1 gaps."""
    out = []
    i, n = 0, len(values)
    while i < n:
        v = values[i]
        if v == "stale":
            out.append("stale")
            i += 1
            continue
        if v is None:
            j = i
            while j + 1 < n and values[j + 1] is None:
                j += 1
            out.append("_" if j == i else f"_x{j - i}")
            i = j + 1
            continue
        j = i
        step = None
        while j + 1 < n and isinstance(values[j + 1], (int, float)) and values[j + 1] != "stale":
            d = values[j + 1] - values[j]
            if step is None:
                step = d
            elif abs(d - step) > 1e-9 * max(1.0, abs(step), abs(values[j + 1])):
                break
            j += 1
        if j == i:
            out.append(fnum(v))
        else:
            step = (values[j] - v) / (j - i)
            if abs(step) < 1e-12 * max(1.0, abs(v)):
                out.append(f"{fnum(v)}x{j - i}")
            else:
                sign = "+" if step >= 0 else "-"
                out.append(f"{fnum(v)}{sign}{fnum(abs(step))}x{j - i}")
        i = j + 1
    return " ".join(out)


def expand(notation):
    """Inverse of compress() (used by tests): returns the per-minute list."""
    out = []
    for tok in notation.split():
        if tok == "stale":
            out.append("stale")
            continue
        if tok.startswith("_"):
            k = int(tok[2:]) + 1 if tok.startswith("_x") else 1
            out += [None] * k
            continue
        m = re.fullmatch(r"(-?[0-9.eE+-]+?|[+-]?Inf|NaN)(?:([+-])([0-9.eE+-]+))?x(\d+)", tok)
        if m:
            a = float(m.group(1))
            b = float(m.group(3) or 0) * (-1 if m.group(2) == "-" else 1)
            k = int(m.group(4))
            out += [a + i * b for i in range(k + 1)]
        else:
            out.append(float(tok))
    return out


# ------------------------------------------------------------------------------- durations ---------
_DUR = re.compile(r"(\d+(?:\.\d+)?)(ms|y|w|d|h|m|s)")
_UNIT_S = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}


def duration_s(text):
    """Prometheus/Go duration ('1h5m', '90s', '1h0m0s', '5m') -> seconds; None if invalid."""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    if s in ("0", "0s"):
        return 0.0
    pos, total = 0, 0.0
    for m in _DUR.finditer(s):
        if m.start() != pos:
            return None
        total += float(m.group(1)) * _UNIT_S[m.group(2)]
        pos = m.end()
    return total if pos == len(s) else None


def duration_min(text):
    s = duration_s(text)
    return None if s is None else s / 60.0


# ------------------------------------------------------------------------------- promtool output ---
_LABELS = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def parse_labels(text):
    return {k: bytes(v, "utf-8").decode("unicode_escape") if "\\" in v else v
            for k, v in _LABELS.findall(text)}


_SAMPLE = re.compile(r"(\{[^{}]*\}) (\S+?)(?:,|$)")


def parse_failures(out):
    """Parse `promtool test rules` output.

    Returns (alerts, exprs, other):
      alerts: {(test_name, alertname, minute): [labels dict, ...]}  (firing instances in 'got')
      exprs:  {(expr_string, minute): [(labels_text, value_text), ...]} ('got' samples)
      other:  lines that are neither (load errors, warnings).
    Times are Go durations ('20m', '1h5m'); minutes are parsed generally (h/m/s)."""
    alerts, exprs, other = {}, {}, []
    lines = out.splitlines()
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        m = re.match(r"\s*name:\s*(.*?),\s*$", line)
        if m and i + 1 < n:
            m2 = re.match(r"\s*alertname:\s*(.*?),\s*time:\s*([^,\s]+),?\s*$", lines[i + 1])
            if m2:
                test, alert, minute = m.group(1), m2.group(1), _minute(m2.group(2))
                j = i + 2
                got_labels, in_got = [], False
                while j < n:
                    lj = lines[j]
                    if re.match(r"\s*name:\s*.*,\s*$", lj) or re.match(r'\s*expr:\s*"', lj):
                        break
                    if "got:[" in lj:
                        in_got = True
                    if in_got:
                        lm = re.search(r"Labels:(\{.*\})", lj)
                        if lm:
                            got_labels.append(parse_labels(lm.group(1)))
                    j += 1
                alerts[(test, alert, minute)] = got_labels
                i = j
                continue
        m = re.match(r'\s*expr:\s*"(.*)",\s*time:\s*([^,\s]+),?\s*$', line)
        if m:
            expr = m.group(1).encode("utf-8").decode("unicode_escape") if "\\" in m.group(1) else m.group(1)
            minute = _minute(m.group(2))
            got = []
            j = i + 1
            while j < n and not re.match(r'\s*(expr:\s*"|name:\s)', lines[j]):
                gm = re.match(r"\s*got:\s*(.*)$", lines[j])
                if gm:
                    body = gm.group(1).strip()
                    if body and body != "nil":
                        got = _SAMPLE.findall(body)
                j += 1
            exprs[(expr, minute)] = got
            i = j
            continue
        if line.strip() and not line.strip().startswith(("FAILED", "SUCCESS", "Unit Testing")):
            other.append(line.strip())
        i += 1
    return alerts, exprs, other


def _minute(text):
    s = duration_s(text)
    return None if s is None else int(round(s / 60.0))


def run_promtool(test_file, cwd, timeout=900):
    try:
        p = subprocess.run([PROMTOOL, "test", "rules", os.path.basename(test_file)], cwd=cwd,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "TIMEOUT"


# ------------------------------------------------------------------------------- regex sampling ----
_ANY = "0"


def _gen(parsed, prefer_nonempty=True):
    out = []
    for op, av in parsed:
        name = str(op)
        if name == "LITERAL":
            out.append(chr(av))
        elif name == "NOT_LITERAL":
            out.append("a" if chr(av) != "a" else "b")
        elif name == "ANY":
            out.append(_ANY)
        elif name == "IN":
            out.append(_in(av))
        elif name == "BRANCH":
            alts = av[1]
            pick = None
            for a in alts:
                s = _gen(a)
                if s is None:
                    continue
                if pick is None or (prefer_nonempty and pick == "" and s != ""):
                    pick = s
                if pick:
                    break
            if pick is None:
                return None
            out.append(pick)
        elif name == "SUBPATTERN":
            s = _gen(av[-1])
            if s is None:
                return None
            out.append(s)
        elif name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            lo, hi, item = av
            s = _gen(item)
            if s is None:
                return None
            out.append(s * max(lo, 0))
        elif name in ("AT", "ASSERT", "ASSERT_NOT"):
            continue
        elif name == "CATEGORY":
            out.append(_cat(av))
        elif name == "GROUPREF":
            continue
        else:
            return None
    return "".join(out)


def _cat(c):
    c = str(c)
    if "DIGIT" in c and "NOT" not in c:
        return "0"
    if "SPACE" in c and "NOT" not in c:
        return " "
    return "a"


def _in(items):
    neg = any(str(op) == "NEGATE" for op, _ in items)
    pos = [(str(op), av) for op, av in items if str(op) != "NEGATE"]
    if not neg:
        op, av = pos[0]
        if op == "LITERAL":
            return chr(av)
        if op == "RANGE":
            return chr(av[0])
        if op == "CATEGORY":
            return _cat(av)
        return "a"
    for ch in "aZ0_x-.":
        bad = False
        for op, av in pos:
            if op == "LITERAL" and chr(av) == ch:
                bad = True
            elif op == "RANGE" and av[0] <= ord(ch) <= av[1]:
                bad = True
            elif op == "CATEGORY" and re.fullmatch(_cat_re(av), ch):
                bad = True
        if not bad:
            return ch
    return "~"


def _cat_re(c):
    c = str(c)
    base = r"\d" if "DIGIT" in c else (r"\s" if "SPACE" in c else r"\w")
    return base.upper() if "NOT" in c else base


def full(pattern, value):
    try:
        return re.fullmatch(pattern, value, flags=re.S) is not None
    except re.error:
        return None


def sample_regex(pattern, avoid=()):
    """A value fully matching the (RE2-style, anchored) regex, preferring a non-empty one."""
    cands = []
    try:
        parsed = sre_parse.parse(pattern)
        g = _gen(parsed)
        if g is not None:
            cands.append(g)
        # retry with one repetition for optional parts if the minimal string is empty
        if g == "":
            g1 = _gen_min1(parsed)
            if g1:
                cands.insert(0, g1)
    except Exception:
        pass
    cands += ["x", "0", "500", "a", "true", "1"]
    for c in cands:
        if c is not None and c not in avoid and full(pattern, c):
            return c
    return None


def _gen_min1(parsed):
    out = []
    for op, av in parsed:
        if str(op) in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT"):
            lo, hi, item = av
            s = _gen(item)
            if s is None:
                return None
            out.append(s * max(lo, 1))
        else:
            s = _gen([(op, av)])
            if s is None:
                return None
            out.append(s)
    return "".join(out)


def nonmatching(pattern):
    for c in ("zz_other", "x9", "0", "Z", "-", "none"):
        r = full(pattern, c)
        if r is False:
            return c
    return None
