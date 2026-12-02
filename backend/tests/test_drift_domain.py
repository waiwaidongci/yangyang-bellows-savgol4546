"""Tests for the drift calibration and re-dispatch domain engine (no database)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.domain import calibration
from src.domain.calibration import (
    DriftError,
    candidate_corrections,
    correct_rows,
    overlap_seconds,
    slope_ranges,
    trace_anchors,
)
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows


PARAMS = Parameters()


def drifted(rows, slopes, anchor=0):
    """Apply a true linear drift starting at the trace's first second."""
    anchors = trace_anchors(rows)
    out = []
    for row in rows:
        slope = slopes.get(row["bench"], 0.0)
        out.append({**row, "pressure_pa": row["pressure_pa"] + slope * (row["second"] - anchors[row["trace"]])})
    return out


def originals(rows):
    return calibration.baseline_segments(rows, PARAMS)


# --- calibration ranges -----------------------------------------------------

def test_slope_ranges_keep_the_latest_record_per_bench():
    ranges = slope_ranges([
        {"bench": "quiet_a", "slope_low": -0.6, "slope_high": 0.2},
        {"bench": "quiet_a", "slope_low": -0.3, "slope_high": 0.5},
        {"bench": "quiet_b", "slope_low": 0.1, "slope_high": 0.4},
    ])
    # The later quiet_a record supersedes the earlier print.
    assert ranges == {"quiet_a": (-0.3, 0.5), "quiet_b": (0.1, 0.4)}
    corrected = slope_ranges([
        {"bench": "b", "slope_low": -0.9, "slope_high": -0.5},
        {"bench": "b", "slope_low": -0.2, "slope_high": 0.3},
    ])
    assert corrected == {"b": (-0.2, 0.3)}


def test_slope_ranges_reject_bad_records():
    with pytest.raises(DriftError):
        slope_ranges([{"bench": "b", "slope_low": 0.5, "slope_high": 0.1}])
    with pytest.raises(DriftError):
        slope_ranges([{"bench": "b", "slope_low": -6.0, "slope_high": 6.0}])


def test_candidate_corrections_cover_every_range_endpoint():
    ranges = {"quiet_a": (-0.4, -0.1), "quiet_b": (0.2, 0.5)}
    candidates = candidate_corrections(ranges, ["quiet_a", "quiet_b"])
    assert len(candidates) == 4
    assert [c["label"] for c in candidates] == [
        "quiet_a:low,quiet_b:low", "quiet_a:low,quiet_b:high",
        "quiet_a:high,quiet_b:low", "quiet_a:high,quiet_b:high",
    ]
    slopes = {(c["slopes"]["quiet_a"], c["slopes"]["quiet_b"]) for c in candidates}
    assert slopes == {(-0.4, 0.2), (-0.4, 0.5), (-0.1, 0.2), (-0.1, 0.5)}


def test_candidate_corrections_collapse_a_degenerate_range():
    candidates = candidate_corrections({"quiet_a": (0.0, 0.0)}, ["quiet_a"])
    assert len(candidates) == 1
    assert candidates[0]["slopes"] == {"quiet_a": 0.0}


def test_candidate_corrections_keep_uncalibrated_benches_flat():
    candidates = candidate_corrections({"quiet_a": (-0.2, 0.2)}, ["quiet_a", "quiet_c"])
    assert len(candidates) == 2
    for candidate in candidates:
        assert candidate["slopes"]["quiet_c"] == 0.0


# --- correction -------------------------------------------------------------

def test_correction_anchors_each_trace_at_its_first_second():
    rows = [{"id": f"r{s}", "bench": "b", "instrument": "i", "trace": "t", "second": s,
             "pressure_pa": 500.0, "reference_pa": 500.0} for s in (4, 5, 6)]
    corrected = correct_rows(rows, {"b": -1.0})
    assert [row["pressure_pa"] for row in corrected] == [500.0, 501.0, 502.0]


def test_correction_rejects_negative_pressure():
    rows = [
        {"id": f"r{s}", "bench": "b", "instrument": "i", "trace": "t", "second": s,
         "pressure_pa": 101.0, "reference_pa": 101.0} for s in (0, 30)
    ]
    with pytest.raises(DriftError):
        correct_rows(rows, {"b": 5.0})


# --- overlap ----------------------------------------------------------------

def test_overlap_requires_same_trace_and_two_seconds():
    base = {"trace": "trace-01", "start_s": 2, "end_s": 7}
    assert overlap_seconds(base, {"trace": "trace-01", "start_s": 3, "end_s": 8}) == 5
    assert overlap_seconds(base, {"trace": "trace-01", "start_s": 6, "end_s": 9}) == 2
    assert overlap_seconds(base, {"trace": "trace-01", "start_s": 7, "end_s": 9}) == 1
    assert overlap_seconds(base, {"trace": "trace-02", "start_s": 2, "end_s": 7}) == 0
    assert overlap_seconds(base, None) == 0


# --- gate -------------------------------------------------------------------

def test_every_correction_must_clear_the_gate():
    rows = sample_rows()
    # Actual drift is 0.35 Pa/s while the stated range is far below it, so the
    # endpoint corrections overshoot and at least one must break the gate.
    observed = drifted(rows, {"quiet_a": -0.35, "quiet_b": 0.35})
    result = calibration.plan(
        observed, PARAMS, originals(observed), capacity=50,
        ranges={"quiet_a": (-1.0, -0.7), "quiet_b": (0.7, 1.0)},
    )
    assert result["gate_ok"] is False
    assert result["new_orders"] == []
    assert len(result["blocked_gate"]) == 9


def test_oversized_bias_blocks_every_instrument():
    rows = sample_rows()
    observed = drifted(rows, {"quiet_a": -0.2, "quiet_b": 0.2})
    result = calibration.plan(
        observed, PARAMS, originals(observed), capacity=50,
        ranges={"quiet_a": (-1.0, -0.9), "quiet_b": (0.9, 1.0)},
    )
    assert result["gate_ok"] is False
    assert all(not item["eligible"] for item in result["assessments"])


# --- dispatch ---------------------------------------------------------------

def test_reasonable_range_dispatches_most_severe_instruments():
    rows = sample_rows()
    observed = drifted(rows, {"quiet_a": -0.2, "quiet_b": 0.2})
    result = calibration.plan(
        observed, PARAMS, originals(observed), capacity=5,
        ranges={"quiet_a": (-0.2, 0.2), "quiet_b": (-0.2, 0.2)},
    )
    assert result["gate_ok"] is True
    assert "ACC-02" in result["blocked_overlap"]
    assert 4 <= len(result["new_orders"]) <= 5
    severities = [order["severity_pa"] for order in result["new_orders"]]
    assert severities == sorted(severities, reverse=True)
    for order in result["new_orders"]:
        assert order["segment"]["start_s"] <= order["segment"]["end_s"]


def test_plan_never_dispatches_more_than_free_slots():
    rows = sample_rows()
    result = calibration.plan(rows, PARAMS, originals(rows), capacity=5, accepted_count=3)
    assert result["slots"] == 2
    assert len(result["new_orders"]) == 2
    full = calibration.plan(rows, PARAMS, originals(rows), capacity=2, accepted_count=2)
    assert full["new_orders"] == []
    assert full["slots"] == 0


def test_plan_rejects_instruments_without_an_original_segment():
    rows = sample_rows()
    originals = originals_by = calibration.baseline_segments(rows, PARAMS)
    partial = {name: segment for name, segment in originals_by.items() if name == "ACC-05"}
    result = calibration.plan(rows, PARAMS, partial, capacity=10)
    assert [order["instrument"] for order in result["new_orders"]] == ["ACC-05"]


def test_uncalibrated_plan_matches_original_segments():
    rows = sample_rows()
    result = calibration.plan(rows, PARAMS, originals(rows), capacity=9)
    assert result["gate_ok"] is True
    assert len(result["new_orders"]) == 9
    for order in result["new_orders"]:
        assert order["segment"]["trace"] == order["original_segment"]["trace"]


def test_selection_is_required_under_every_correction():
    rows = sample_rows()
    observed = drifted(rows, {"quiet_a": -0.2, "quiet_b": 0.2})
    result = calibration.plan(
        observed, PARAMS, originals(observed), capacity=3,
        ranges={"quiet_a": (-0.3, 0.3), "quiet_b": (-0.3, 0.3)},
    )
    selected = {order["instrument"] for order in result["new_orders"]}
    for correction_label, chosen in result["selections"].items():
        assert selected <= set(chosen)


def test_plan_negative_capacity_is_rejected():
    with pytest.raises(DriftError):
        calibration.plan(sample_rows(), PARAMS, {}, capacity=-1)
