from __future__ import annotations

from evals.run_evals import _counts, _metric


def test_detection_counts_include_false_positives_and_misses():
    expected = {
        "D-1": {"expected_flags": ["R01"]},
        "D-2": {"expected_flags": ["R03"]},
    }
    actual = {"D-1": {"R01", "R13"}, "D-2": set()}
    result = _counts(expected, actual)
    assert result["true_positive"] == 1
    assert result["false_positive"] == 1
    assert result["false_negative"] == 1
    assert result["precision"] == 0.5
    assert result["recall"] == 0.5
    assert result["f1"] == 0.5
    assert len(result["mismatches"]) == 2


def test_metric_report_has_explicit_target_and_pass_state():
    assert _metric("accuracy", 0.92, "≥ 90%", True, unit="ratio") == {
        "metric": "accuracy", "value": 0.92, "target": "≥ 90%", "passed": True, "unit": "ratio"
    }
    assert _metric("estimate", 4.0, "reported", None)["passed"] is None
