"""E3 oracle (PROTOCOL.md Sections 4.3-4.4): promtool 3.15.0 rule tests as the engine.

run_promtool(): runs `promtool test --junit=<f> rules <test.yml>` on a test file whose groups assert
`exp_alerts: []` at every checkpoint, and parses what promtool reports as received ("got") into the set of firing
alert keys (full label sets) per group and checkpoint. The JUnit file attributes every failure to its test group;
stderr carries the same text and is parsed independently as a cross-check (crosscheck_ok).

assess(): the labels of Section 4.4 for one scenario (control + loss world): valid scenario, hazard (a key of the
control's persistent set that is not firing at some checkpoint in (T_l, T_end] of the loss world and does not
identify a lost replica), owned resolution (the key carries a target-label value only lost replicas carry), and
whether the key is still not firing at T_end.
"""
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET

from e3util import key_of, parse_duration, parse_labelset

ALERT_RE = re.compile(
    r"^(?:    name: (?P<name>.*?),\n)?    alertname: (?P<alert>[^,]*), time: (?P<time>[^,]*), \n"
    r"        exp:(?P<exp>.*?), \n        got:(?P<got>.*)$", re.S)
EVAL_RE = re.compile(r"^    rule: (?P<rule>.*?), time: (?P<time>[^,]*), err: (?P<err>.*)$", re.S)
LABELS_RE = re.compile(r"Labels:(\{[^\n]*\})\n")


class PromtoolResult:
    def __init__(self):
        self.groups = {}          # name -> {"alerts": {t_seconds: set(keys)}, "eval_errors": [], "other_errors": []}
        self.file_errors = []     # failures not attributable to a group (file-level)
        self.exit_code = None
        self.seconds = 0.0
        self.stderr = ""
        self.stdout = ""
        self.crosscheck_ok = None
        self.timeout = False

    def firing(self, group, t):
        return self.groups.get(group, {}).get("alerts", {}).get(t, set())

    def group_error(self, group):
        g = self.groups.get(group)
        if g is None:
            return "group missing from promtool output"
        if g["eval_errors"]:
            return "eval: " + g["eval_errors"][0][:500]
        if g["other_errors"]:
            return "other: " + g["other_errors"][0][:500]
        return None


def parse_failure(text):
    """One failure string -> ("alert", time_s, [labels...]) | ("eval", time_s, msg) | ("other", None, text)."""
    m = ALERT_RE.match(text)
    if m:
        got = m.group("got")
        labels = [parse_labelset(x) for x in LABELS_RE.findall(got + "\n")]
        if got.strip() != "[]" and not labels:
            return ("other", None, text)
        return ("alert", parse_duration(m.group("time")), labels, m.group("name"), m.group("alert"))
    m = EVAL_RE.match(text)
    if m:
        return ("eval", parse_duration(m.group("time")), m.group("rule") + ": " + m.group("err"))
    return ("other", None, text)


def parse_junit(path, result):
    tree = ET.parse(path)
    for suite in tree.getroot().iter("testsuite"):
        for case in suite.iter("testcase"):
            name = case.get("name")
            g = result.groups.setdefault(name, {"alerts": {}, "eval_errors": [], "other_errors": []})
            for fl in case.findall("failure"):
                p = parse_failure(fl.text or "")
                if p[0] == "alert":
                    if p[3] is not None and p[3] != name:
                        g["other_errors"].append(f"failure names group {p[3]!r} inside testcase {name!r}")
                    keys = {key_of(lab) for lab in p[2]}
                    g["alerts"].setdefault(int(round(p[1])), set()).update(keys)
                elif p[0] == "eval":
                    g["eval_errors"].append(f"t={p[1]:g}s {p[2]}")
                else:
                    g["other_errors"].append(p[2])
            err = case.find("error")
            if err is not None and err.text:
                g["other_errors"].append(err.text)
        # suite-level abort (e.g. YAML errors) is recorded on an "unknown" case or none at all
        if suite.get("errors") not in (None, "0") and not list(suite.iter("testcase")):
            result.file_errors.append(f"suite {suite.get('name')} aborted")


def crosscheck_stderr(stderr, result):
    """Independent parse of stderr: the multiset of (time, key) of alert failures must equal the JUnit parse."""
    blocks = re.split(r"\n(?=    (?:name: |alertname: |rule: ))", stderr)
    from_err = []
    for b in blocks:
        b = b.split("\n  FAILED:\n")[-1]
        if "alertname: " not in b or "got:" not in b:
            continue
        b = b.rstrip("\n")
        p = parse_failure(b if b.startswith("    ") else b[b.index("    "):])
        if p[0] == "alert":
            from_err += [(int(round(p[1])), key_of(lab)) for lab in p[2]]
    from_junit = []
    for g in result.groups.values():
        for t, keys in g["alerts"].items():
            from_junit += [(t, k) for k in keys]
    return sorted(from_err) == sorted(from_junit)


def run_promtool(promtool, test_path, timeout=900):
    """Run one promtool rule-test file; returns a PromtoolResult."""
    res = PromtoolResult()
    test_path = os.path.abspath(test_path)
    junit = test_path + ".junit.xml"
    if os.path.exists(junit):
        os.remove(junit)
    cmd = [promtool, "test", f"--junit={junit}", "rules", os.path.basename(test_path)]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=os.path.dirname(os.path.abspath(test_path)), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        res.timeout = True
        res.seconds = time.time() - t0
        res.file_errors.append(f"promtool timeout after {timeout}s")
        return res
    res.seconds = time.time() - t0
    res.exit_code = p.returncode
    res.stderr, res.stdout = p.stderr, p.stdout
    if os.path.exists(junit):
        try:
            parse_junit(junit, res)
        except (ET.ParseError, ValueError, IndexError) as e:
            res.file_errors.append(f"junit parse error: {e}")
        os.remove(junit)
    else:
        res.file_errors.append("no junit output: " + p.stderr[:500])
    if p.returncode not in (0, 1):
        res.file_errors.append(f"promtool exit code {p.returncode}: {p.stderr[:500]}")
    res.crosscheck_ok = crosscheck_stderr(p.stderr, res)
    if p.returncode == 0 and any(g["alerts"] or g["eval_errors"] or g["other_errors"] for g in res.groups.values()):
        res.file_errors.append("exit 0 with failures")
    return res


def check_rules(promtool, rule_path, timeout=120):
    """promtool check rules (lint off): returns None if the rule file loads, else the message."""
    p = subprocess.run([promtool, "check", "rules", "--lint=none", os.path.basename(rule_path)],
                       cwd=os.path.dirname(os.path.abspath(rule_path)), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if p.returncode == 0:
        return None
    return (p.stdout + p.stderr).strip()[:2000]


def assess(control, loss, checkpoints, T_l, T_end, owned_values):
    """Protocol 4.4 for one scenario. control/loss: {t: set(keys)} over the checkpoints."""
    owned_values = set(owned_values)
    after = [t for t in checkpoints if t >= T_l]
    persistent = None
    for t in after:
        persistent = set(control.get(t, set())) if persistent is None else persistent & control.get(t, set())
    persistent = persistent or set()
    out = {"valid": bool(persistent), "persistent_keys": len(persistent),
           "pre_loss_equal": all(control.get(t, set()) == loss.get(t, set()) for t in checkpoints if t < T_l),
           "hazards": [], "owned": []}
    for key in sorted(persistent):
        missing = [t for t in checkpoints if t > T_l and key not in loss.get(t, set())]
        if not missing:
            continue
        owned_by = sorted({v for n, v in key if n != "alertname" and v in owned_values})
        rec = {"key": dict(key), "first_missing_t": missing[0], "missing_checkpoints": len(missing),
               "not_firing_at_T_end": key not in loss.get(T_end, set()), "owned_values": owned_by}
        (out["owned"] if owned_by else out["hazards"]).append(rec)
    out["hazard"] = bool(out["hazards"])
    return out
