"""Small shared helpers of the E3 harness (written for E3; nothing is imported from other studies).

- Prometheus duration strings (rule files and promtool's model.Duration output)
- Go-quoted label-set strings as printed by promtool ("Labels:{a=\"b\", ...}")
- a minimal YAML writer (block style, every scalar double-quoted JSON-style, which is valid YAML)
- number formatting for promtool input_series value strings (no exponents)
"""
import json
import math
import re

# ---------------------------------------------------------------------------------------------
# Durations
_DUR_UNITS = {"y": 365 * 86400, "w": 7 * 86400, "d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001}
_DUR_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|y|w|d|h|m|s)")


def parse_duration(s):
    """Prometheus/model.Duration string ("1h30m", "5m", "0s", "90s", "1d") -> seconds (float).
    Plain numbers are taken as seconds. None/"" -> 0."""
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).strip()
    if s == "":
        return 0.0
    try:
        return float(s)
    except ValueError:
        pass
    pos, total = 0, 0.0
    for m in _DUR_RE.finditer(s):
        if m.start() != pos:
            raise ValueError(f"bad duration {s!r}")
        total += float(m.group(1)) * _DUR_UNITS[m.group(2)]
        pos = m.end()
    if pos != len(s) or pos == 0:
        raise ValueError(f"bad duration {s!r}")
    return total


def fmt_duration(sec):
    """Seconds -> duration string accepted by rule files and promtool ("570s", "1500ms")."""
    if abs(sec - round(sec)) < 1e-9:
        return f"{int(round(sec))}s"
    return f"{int(round(sec * 1000))}ms"


# ---------------------------------------------------------------------------------------------
# Go-quoted strings and label sets (promtool prints labels.Labels.String())
_SIMPLE_ESC = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
               "\\": "\\", "'": "'", '"': '"'}


def go_unquote(s, i):
    """Parse a Go double-quoted string starting at s[i] == '"'. Returns (value, next_index)."""
    assert s[i] == '"', s[i:i + 20]
    i += 1
    out = []
    raw = bytearray()  # \x and octal escapes are bytes (UTF-8 sequences)

    def flush():
        if raw:
            out.append(raw.decode("utf-8", errors="replace"))
            raw.clear()

    while True:
        c = s[i]
        if c == '"':
            flush()
            return "".join(out), i + 1
        if c != "\\":
            flush()
            out.append(c)
            i += 1
            continue
        e = s[i + 1]
        if e in _SIMPLE_ESC:
            flush()
            out.append(_SIMPLE_ESC[e])
            i += 2
        elif e == "x":
            raw.append(int(s[i + 2:i + 4], 16))
            i += 4
        elif e in "01234567":
            raw.append(int(s[i + 1:i + 4], 8))
            i += 4
        elif e == "u":
            flush()
            out.append(chr(int(s[i + 2:i + 6], 16)))
            i += 6
        elif e == "U":
            flush()
            out.append(chr(int(s[i + 2:i + 10], 16)))
            i += 10
        else:
            raise ValueError(f"bad escape at {i}: {s[i:i + 10]!r}")


_NAME_RE = re.compile(r"[a-zA-Z_:][a-zA-Z0-9_:]*")


def parse_labelset(s):
    """'{a="b", c="d"}' -> {'a': 'b', 'c': 'd'} (names may be Go-quoted for UTF-8 names)."""
    s = s.strip()
    if not (s.startswith("{") and s.endswith("}")):
        raise ValueError(f"not a label set: {s[:60]!r}")
    out = {}
    i = 1
    n = len(s)
    while i < n - 1:
        while s[i] in " ,":
            i += 1
        if s[i] == "}":
            break
        if s[i] == '"':
            name, i = go_unquote(s, i)
        else:
            m = _NAME_RE.match(s, i)
            if not m:
                raise ValueError(f"bad label name at {i}: {s[i:i + 30]!r}")
            name, i = m.group(0), m.end()
        if s[i] != "=":
            raise ValueError(f"expected '=' at {i}: {s[i:i + 30]!r}")
        val, i = go_unquote(s, i + 1)
        out[name] = val
    return out


def key_of(labels):
    """Hashable alert key: sorted tuple of (name, value)."""
    return tuple(sorted(labels.items()))


# ---------------------------------------------------------------------------------------------
# PromQL label-set strings for input_series
def promql_quote(v):
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def series_string(labels):
    """{'__name__': 'x', 'a': 'b'} -> 'x{a="b"}' (labels sorted)."""
    name = labels.get("__name__", "")
    rest = sorted((k, v) for k, v in labels.items() if k != "__name__")
    inner = ", ".join(f"{k}={promql_quote(v)}" for k, v in rest)
    if name and _NAME_RE.fullmatch(name):
        return f"{name}{{{inner}}}"
    parts = [f"__name__={promql_quote(name)}"] + ([inner] if inner else [])
    return "{" + ", ".join(parts) + "}"


# ---------------------------------------------------------------------------------------------
# Numbers in input_series value strings: promtool's series lexer does not accept exponents.
def fmt_num(x):
    if isinstance(x, int) or (math.isfinite(x) and x == int(x) and abs(x) < 1e15):
        return str(int(x))
    r = repr(float(x))
    if "e" in r or "E" in r:
        r = format(float(x), ".20f").rstrip("0").rstrip(".")
        if r in ("", "-0"):
            r = "0"
    return r


# ---------------------------------------------------------------------------------------------
# Minimal YAML writer (dict/list/str/int/float/bool/None); strings are always JSON-quoted.
def _scalar(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return json.dumps(v)
    return json.dumps(str(v), ensure_ascii=False)


def to_yaml(obj, indent=0):
    pad = "  " * indent
    lines = []
    if isinstance(obj, dict):
        if not obj:
            return pad + "{}"
        for k, v in obj.items():
            kq = _scalar(str(k)) if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k)) else str(k)
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{kq}:")
                lines.append(to_yaml(v, indent + 1))
            elif isinstance(v, dict):
                lines.append(f"{pad}{kq}: {{}}")
            elif isinstance(v, list):
                lines.append(f"{pad}{kq}: []")
            else:
                lines.append(f"{pad}{kq}: {_scalar(v)}")
        return "\n".join(lines)
    if isinstance(obj, list):
        if not obj:
            return pad + "[]"
        for item in obj:
            if isinstance(item, (dict, list)) and item:
                sub = to_yaml(item, indent + 1).split("\n")
                first = sub[0][len("  " * (indent + 1)):]
                lines.append(f"{pad}- {first}")
                lines.extend(sub[1:])
            else:
                lines.append(f"{pad}- {_scalar(item) if not isinstance(item, (dict, list)) else ('{}' if isinstance(item, dict) else '[]')}")
        return "\n".join(lines)
    return pad + _scalar(obj)
