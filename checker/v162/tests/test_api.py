"""The stable entry point silencecheck.api (API.md)."""
import concurrent.futures as cf
import json
import sys
from pathlib import Path

from silencecheck import Analyzer, RecordingIndex, classify, classify_rule
from silencecheck.analyzer import CHECKER_FIXES
from silencecheck.api import API_VERSION, identity_config, manifestation
from silencecheck.contract import def_config, exp_config, selectors

import pytest

HERE = Path(__file__).resolve().parent.parent


def test_classify_basic_result_keys():
    r = classify("sum(rate(errors_total[5m])) / sum(rate(requests_total[5m])) > 0.05")
    assert API_VERSION == 1
    assert r["level"] == "L3" and r["classes"] == ["H3"]
    assert r["manifestations"] == ["M-persist", "M-vanish"] and r["manifestation"] == "M-persist+M-vanish"
    for k in ("l3_subtype", "gate_ops", "direction_path", "unsupported_features", "best_effort_level",
              "checker_version", "expr"):
        assert k in r


def test_classify_recording_rules_in_all_input_forms():
    expr = "sum by (job) (job:x:rate5m) > 10"
    d = "rate(x_total[5m])"
    want = classify(f"sum by (job) ({d}) > 10")["level"]
    assert want == "L3"
    for rec in ([{"record": "job:x:rate5m", "expr": d}], [("job:x:rate5m", d)], {"job:x:rate5m": d},
                RecordingIndex([{"record": "job:x:rate5m", "expr": d, "source_key": "s", "file_path": "f"}])):
        kw = {"source_key": "s", "file_path": "f"} if isinstance(rec, RecordingIndex) else {}
        assert classify(expr, rec, **kw)["level"] == want, rec
    assert classify(expr)["level"] == "unsupported"          # D62: definition unknown


def test_classify_identity_config_forms():
    expr = "sum by (container) (rate(errors_total[5m])) > 5"
    assert classify(expr)["level"] == "L3"                                    # container non-pinning (D51)
    assert classify(expr, identity={"nonpinning": []})["level"] == "L2-only"
    assert classify(expr, identity=["instance", "pod"])["level"] == "L3"      # container not an identity label
    assert identity_config("instance, pod")[0] == ("instance", "pod")


def test_classify_labels_and_failures_do_not_raise():
    assert classify("x > 1", labels={"v": "{{ $value }}"})["level"] == "unsupported"
    r = classify("sum(x) >")
    assert r["level"] == "unsupported" and "parse_failure" in r["unsupported_features"]


def _contract_analyzer(rule, idx, contract):
    """B1 (release v1.6.1): the Analyzer that run_checker.py runs for `rule` under the explicit identity contract.
    "def": the v1.0-v1.5 default configuration (run_checker.py since v1.4, D84); "exp": the per-rule configuration of
    contract (iii) with the F1 ownership rule (run_checker.py --contract exp; selectors from a "def" pass)."""
    d = def_config()
    an = Analyzer(d["identity"], idx, nonpinning=d["nonpinning"], instance_relabelled=d["instance_relabelled"],
                  fixes=CHECKER_FIXES)
    if contract == "def":
        return an
    an.last = None
    an.analyze_rule(rule)
    cfg, _fams = exp_config(selectors(an))
    return Analyzer(cfg["identity"], idx, nonpinning=cfg["nonpinning"], instance_relabelled=cfg["instance_relabelled"],
                    fixes=CHECKER_FIXES, composite=cfg["composite"] or None)


@pytest.mark.parametrize("contract", ["def", "exp"])
def test_classify_matches_run_checker_on_pilot_sample(contract):
    """Same result as the Analyzer that run_checker.py uses (first 200 pilot rules), under each identity contract
    explicitly (B1, release v1.6.1; before: the environment's contract against the "def" Analyzer)."""
    corpus = HERE.parent.parent / "corpus" / "pilot"
    rules = [json.loads(x) for x in open(corpus / "rules.jsonl", encoding="utf-8") if x.strip()][:200]
    recs = [json.loads(x) for x in open(corpus / "recording_rules.jsonl", encoding="utf-8") if x.strip()]
    idx = RecordingIndex(recs)
    an = Analyzer(index=idx, fixes=CHECKER_FIXES)    # run_checker.py since v1.4 (D84); shared across rules
    for rule in rules:
        a = (an if contract == "def" else _contract_analyzer(rule, idx, contract)).analyze_rule(rule)
        b = classify_rule(rule, idx, contract=contract)
        for k in ("level", "l3_subtype", "classes", "gate_ops", "unsupported_features", "direction_path"):
            assert a[k] == b[k], (contract, rule["alert_name"], k)


def test_classify_is_thread_safe():
    exprs = ["sum(x) > 1", "x > 1", "count(up == 0) / count(up) > 0.5", "min(x) > 1", "absent(x)"] * 8
    seq = [classify(e)["level"] for e in exprs]
    with cf.ThreadPoolExecutor(8) as ex:
        par = list(ex.map(lambda e: classify(e)["level"], exprs))
    assert seq == par


def test_manifestation_is_shared_with_run_checker():
    sys.path.insert(0, str(HERE))
    import run_checker
    assert run_checker.manifestation is manifestation
    assert manifestation("L3a", ["H3", "H3-fallback"]) == "M-persist+M-fallback"
    assert manifestation(None, []) is None


def test_warn_pairs_are_per_hazard_path():
    r = classify("sum(rate(errors_total[5m])) / sum(rate(requests_total[5m])) > 0.05")
    assert r["warn_pairs"] == [["H3", "M-persist"], ["H3", "M-vanish"]]
    r = classify("sum by (job) (rate(x_total[5m])) > 1 and on(job) (min by (job) (up) > 0)")
    assert set(map(tuple, r["warn_pairs"])) <= {(c, m) for c in ("H2", "H3") for m in r["manifestations"]}
    assert ["H2", "M-persist"] in r["warn_pairs"]
    assert ["H3", "M-fallback"] in classify("(sum(rate(a_total[5m])) or vector(0)) > 1")["warn_pairs"]
    assert classify("x > 1")["warn_pairs"] == []
