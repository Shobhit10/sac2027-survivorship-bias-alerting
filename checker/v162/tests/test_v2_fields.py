"""Formal model v2 accounting fields (added to v0 outputs without changing classifications)."""
import run_checker as RC


def test_manifestation_aliases():
    assert RC.manifestation("L3a") == "M-persist"
    assert RC.manifestation("L3b") == "M-vanish"
    assert RC.manifestation("L3a+L3b") == "M-persist+M-vanish"
    assert RC.manifestation("L3a", ["H3", "H3-fallback"]) == "M-persist+M-fallback"
    assert RC.manifestation(None) is None


def test_v2_fields():
    row = {"l3_subtype": "L3b", "classes": ["H3"], "level": "L3",
           "recording_rules_expanded": [{"name": "a:b:c", "scope": "unresolved"}]}
    RC.add_v2_fields(row, {"labels": {"severity": "page", "value": "{{ $value }}"}})
    assert row["manifestation"] == "M-vanish"
    assert row["name_inferred_recording"] is True
    assert row["value_templated_labels"] is True
    row2 = {"l3_subtype": None, "classes": [], "level": "L2-only", "recording_rules_expanded": []}
    RC.add_v2_fields(row2, {"labels": {"summary": "x"}, "annotations": {"d": "{{ .Value }}"}})
    assert row2["value_templated_labels"] is False and row2["name_inferred_recording"] is False
