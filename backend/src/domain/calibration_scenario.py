"""Deterministic canonical incident for main-probe drift correction.

The fixture is a self-contained shift story built from the project's own
``sample_rows`` observed curves:

* The real probe has a linear drift on each bench (``QUIET_A_DRIFT`` /
  ``QUIET_B_DRIFT``); observed rows are the clean curve plus that drift, so the
  first second of every trace is unbiased.
* An on-time batch is dispatched under no calibration (the pre-calibration
  basis) and one order is already accepted (it keeps its original segment).
* A late calibration record states a range that is true for bench A but far
  too large for bench B, so every correction overshoots the gate on B's curves.
* A second late record tightens the range to the true slope, so the re-plan
  passes and dispatches the most severe instruments.

All numbers come from the fixed-seed fixture; the answer is produced by the
generic :mod:`src.domain.calibration` engine, never hard-coded.
"""
from __future__ import annotations

from typing import Any

from src.domain import calibration
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows

SCENARIO_SEED = 20891
SHIFT_NAME = "bellows-drift-shift-20261202"
CAPACITY = 5
PARAMS = Parameters()

QUIET_A_DRIFT = -0.30   # Pa/s, main probe drifts down on bench quiet_a
QUIET_B_DRIFT = 0.22    # Pa/s, drifts up on bench quiet_b

# Late calibration ranges.  The first one is deliberately wrong for quiet_b.
BAD_RECORDS = [
    {"calibration_id": "CAL-LATE-A1", "bench": "quiet_a", "slope_low": -0.45, "slope_high": -0.15},
    {"calibration_id": "CAL-LATE-B1", "bench": "quiet_b", "slope_low": 0.55, "slope_high": 0.95},
]
# The corrected late record supersedes CAL-LATE-B1 (same bench) and narrows the
# interval onto the true slope; the invalid record is abandoned, not intersected.
GOOD_RECORDS = [
    {"calibration_id": "CAL-LATE-B2", "bench": "quiet_b", "slope_low": 0.10, "slope_high": 0.35},
]


def observed_rows():
    anchors = calibration.trace_anchors(sample_rows())
    drifts = {"quiet_a": QUIET_A_DRIFT, "quiet_b": QUIET_B_DRIFT}
    return [
        {**row, "pressure_pa": round(
            row["pressure_pa"] + drifts[row["bench"]] * (row["second"] - anchors[row["trace"]]), 6)}
        for row in sample_rows()
    ]


def build_scenario() -> dict[str, Any]:
    rows = observed_rows()
    baseline = calibration.baseline_segments(rows, PARAMS)

    # The on-time batch dispatches every instrument with an original segment.
    on_time = calibration.plan(rows, PARAMS, baseline, CAPACITY, 0, ranges={})
    accepted_order = on_time["new_orders"][0]
    # The accepted instrument holds a slot with its original segment and is
    # never re-dispatched; only the remaining pending instruments are replanned.
    pending = {name: segment for name, segment in baseline.items()
               if name != accepted_order["instrument"]}

    bad_ranges = calibration.slope_ranges(BAD_RECORDS)
    blocked = calibration.plan(rows, PARAMS, pending, CAPACITY, 1, ranges=bad_ranges)

    # A corrected record replaces the abandoned one for the same bench.
    good_ranges = calibration.slope_ranges([BAD_RECORDS[0]] + GOOD_RECORDS)
    resumed = calibration.plan(rows, PARAMS, pending, CAPACITY, 1, ranges=good_ranges)

    return {
        "meta": {
            "case": SHIFT_NAME,
            "seed": SCENARIO_SEED,
            "capacity": CAPACITY,
            "threshold": calibration.THRESHOLD,
            "overlap_seconds": calibration.OVERLAP_SECONDS,
            "drift": {"quiet_a": QUIET_A_DRIFT, "quiet_b": QUIET_B_DRIFT},
            "timeline": [
                {"at": "2026-12-02T08:30+08:00", "event": "analyst 导入自有批次，按无标定基线派出复测单"},
                {"at": "2026-12-02T08:40+08:00", "event": "一名复测员接单（订单保留原区段，占用当班名额）"},
                {"at": "2026-12-02T09:10+08:00", "event": "晚到标定记录 CAL-LATE-A1/B1 补录：B 台架区间过宽，未接旧单撤回"},
                {"at": "2026-12-02T09:20+08:00", "event": "补录 CAL-LATE-B2 收窄 B 台架区间，按剩余名额重排"},
            ],
        },
        "dataset_rows": rows,
        "on_time": on_time,
        "accepted_order": accepted_order,
        "bad_records": BAD_RECORDS,
        "good_records": GOOD_RECORDS,
        "bad_plan": blocked,
        "good_plan": resumed,
    }
