"""End-to-end run on the frozen pilot corpus (skipped if the corpus is not present)."""
import json
from pathlib import Path

import pytest

from silencecheck import Analyzer, RecordingIndex

PILOT = Path(__file__).resolve().parents[3] / "corpus" / "pilot"


def _read(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()]


@pytest.fixture(scope="module")
def results():
    if not (PILOT / "rules.jsonl").exists():
        pytest.skip("pilot corpus not present")
    an = Analyzer(index=RecordingIndex(_read(PILOT / "recording_rules.jsonl")))
    return {r["rule_id"]: an.analyze_rule(r) for r in _read(PILOT / "rules.jsonl")}


def test_all_pilot_rules_classified(results):
    assert len(results) == 1301
    assert all(r["level"] in ("L3", "L2-only", "deletion-safe", "absence-firing", "unsupported")
               for r in results.values())
    assert not any(set(r["unsupported_features"]) & {"parse_failure", "checker_error"}
                   for r in results.values())


def test_kube_prometheus_target_down_from_corpus(results):
    td = [r for r in results.values() if r["alert_name"] == "TargetDown" and r["source"] == "kube-prometheus"]
    assert len(td) == 1
    assert td[0]["level"] == "L3" and td[0]["classes"] == ["H3"]
    assert "L3b" in td[0]["l3_subtype"]


def test_corpus_recording_rule_reference_is_expanded(results):
    gr = [r for r in results.values() if r["alert_name"] == "GrafanaRequestsFailing"][0]
    assert gr["level"] == "L3"
    assert gr["recording_rules_expanded"] and gr["recording_rules_expanded"][0]["scope"] == "same_file"


def test_l3_subtype_only_on_L3(results):
    for r in results.values():
        assert (r["l3_subtype"] is not None) == (r["level"] == "L3")
