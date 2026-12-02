"""Main-probe drift correction and shift re-dispatch for bellows retests.

A late calibration record states the range of the linear drift slope of the
main pressure probe on one bench (``slope_low`` .. ``slope_high`` in Pa/s).
The slope is shared by every curve measured on that bench within the same
shift, and each curve is pinned unbiased at its own first second:

    corrected(s) = pressure(s) - slope * (s - first_second_of_trace)

The smoothing (Savitzky-Golay local quadratic) and the release gate
(``reference_rmse_ratio <= 0.85``) are unchanged.  A calibration only states a
*range*, so every correction implied by that range (one slope per calibrated
bench at either end of its range) is treated as a real possibility:

* **every correction must clear the original release gate** on the batch;
* the most severe segment of **every correction** for the instrument must stay
  on its original curve, overlapping the original segment for at least two
  consecutive seconds;
* within the remaining shift slots the instrument must be **selected under
  every correction** (its severity ranks inside the top slots for each).

Only instruments satisfying all three receive a new order.  The dispatched
segment is the most severe segment of the governing correction (largest
measured drop), and the readback keeps every correction's ratio, segment and
overlap as the decision basis.
"""
from __future__ import annotations

import itertools

from src.domain import algorithm, handoff
from src.domain.decision import RULE

THRESHOLD = float(RULE["threshold"])      # 0.85, the original release gate
OVERLAP_SECONDS = 2                        # required consecutive overlapping seconds
DRIFT_LIMIT = 5.0                          # |Pa/s| accepted from a calibration record


class DriftError(ValueError):
    """Calibration records or observation rows cannot be reconciled."""


# ---------------------------------------------------------------------------
# Calibration ranges and correction candidates
# ---------------------------------------------------------------------------

def slope_ranges(records):
    """Collapse calibration records into one ``{bench: (low, high)}`` range.

    A record states the interval the true slope must lie in, and records are
    applied in confirmation order: a later record for the same bench supersedes
    the earlier one (a re-calibration replaces a bad print, it does not shrink
    it).  Benches without a record keep slope zero.
    """
    ranges = {}
    for record in records:
        bench = str(record["bench"])
        low = float(record["slope_low"])
        high = float(record["slope_high"])
        if low > high:
            raise DriftError(f"Calibration for bench {bench} has slope_low > slope_high.")
        if not (-DRIFT_LIMIT <= low <= DRIFT_LIMIT) or not (-DRIFT_LIMIT <= high <= DRIFT_LIMIT):
            raise DriftError(f"Calibration for bench {bench} is outside +/-{DRIFT_LIMIT} Pa/s.")
        ranges[bench] = (low, high)
    return ranges


def candidate_corrections(ranges, benches):
    """Every correction implied by the slope ranges over ``benches``.

    Both endpoints of each calibrated bench's range are candidates; an
    uncalibrated bench keeps slope zero.  Candidates are enumerated
    deterministically and deduplicated (a degenerate range yields one).
    """
    choices = []
    for bench in sorted(benches):
        if bench not in ranges:
            choices.append([(bench, 0.0, "flat")])
            continue
        low, high = ranges[bench]
        if high == low:
            choices.append([(bench, low, "fixed")])
        else:
            choices.append([(bench, low, "low"), (bench, high, "high")])
    candidates = []
    seen = set()
    for combination in itertools.product(*choices):
        slopes = tuple(sorted((bench, float(slope)) for bench, slope, _ in combination))
        if slopes in seen:
            continue
        seen.add(slopes)
        label = ",".join(f"{bench}:{tag}" for bench, _slope, tag in combination)
        candidates.append({"label": label, "slopes": dict(slopes)})
    candidates.sort(key=lambda item: (tuple(item["slopes"].items()), item["label"]))
    return candidates


def trace_anchors(rows):
    """First recorded second of every trace: the unbiased anchor."""
    anchors = {}
    for row in rows:
        trace = row["trace"]
        second = int(row["second"])
        anchors[trace] = second if trace not in anchors else min(anchors[trace], second)
    return anchors


def correct_rows(rows, slopes):
    """Remove the bench's linear drift, anchored at each trace's first second."""
    anchors = trace_anchors(rows)
    corrected = []
    for row in rows:
        slope = float(slopes.get(row["bench"], 0.0))
        value = float(row["pressure_pa"]) - slope * (int(row["second"]) - anchors[row["trace"]])
        corrected.append({**row, "pressure_pa": round(value, 6)})
    if any(row["pressure_pa"] < 0 for row in corrected):
        raise DriftError("Correcting the drift drove a reading negative; check the calibrated range.")
    return corrected

# ---------------------------------------------------------------------------
# Segments and overlap
# ---------------------------------------------------------------------------

def segments(records):
    """Consecutive suspicious segments, as :mod:`handoff` defines them."""
    return list(handoff.segments(records))


def worst_segment(records):
    """Most severe segment by measured total drop, ties broken deterministically."""
    found = segments(records)
    if not found:
        return None
    return sorted(found, key=lambda row: (-row["observed_drop_pa"], row["trace"], row["start_s"]))[0]


def worst_by_instrument(records):
    """Map instrument to its most severe suspicious segment."""
    worst = {}
    for segment in segments(records):
        instrument = segment["instrument"]
        current = worst.get(instrument)
        if current is None or (-segment["observed_drop_pa"], segment["trace"], segment["start_s"]) < (
                -current["observed_drop_pa"], current["trace"], current["start_s"]):
            worst[instrument] = segment
    return worst


def overlap_seconds(left, right):
    """Consecutive seconds shared by two segments on the same trace, else 0."""
    if left is None or right is None or left.get("trace") != right.get("trace"):
        return 0
    start = max(int(left["start_s"]), int(right["start_s"]))
    end = min(int(left["end_s"]), int(right["end_s"]))
    return max(0, end - start + 1)


def segment_view(segment):
    if segment is None:
        return None
    return {
        "trace": segment["trace"],
        "instrument": segment["instrument"],
        "bench": segment["bench"],
        "start_s": segment["start_s"],
        "end_s": segment["end_s"],
        "peak_drop_pa_per_second": segment["peak_drop_pa_per_second"],
        "observed_drop_pa": segment["observed_drop_pa"],
    }


def correction_view(correction, instrument, original_segment, overlap_required=OVERLAP_SECONDS):
    """One correction as seen by one instrument: gate, segment and overlap."""
    segment = correction["by_instrument"].get(instrument)
    overlap = overlap_seconds(segment, original_segment)
    return {
        "labels": correction["labels"],
        "slopes": {bench: round(slope, 6) for bench, slope in correction["slopes"].items()},
        "reference_rmse_ratio": correction["reference_rmse_ratio"],
        "raw_reference_rmse_pa": correction["raw_reference_rmse_pa"],
        "smoothed_reference_rmse_pa": correction["smoothed_reference_rmse_pa"],
        "gate_passed": correction["gate_passed"],
        "worst_segment": segment_view(segment),
        "overlap_seconds": overlap,
        "overlap_ok": bool(segment is not None and overlap >= overlap_required),
    }


# ---------------------------------------------------------------------------
# Batch-level evaluation under every correction
# ---------------------------------------------------------------------------

def evaluate_corrections(rows, params, ranges, threshold=THRESHOLD):
    """Run the original smoothing/gate once per correction candidate.

    Returns the candidate list with the batch gate verdict and the most severe
    segment per instrument for every candidate.
    """
    if not rows:
        raise DriftError("A batch needs at least one observation row.")
    benches = sorted({row["bench"] for row in rows})
    candidates = candidate_corrections(ranges, benches)
    evaluated = []
    for candidate in candidates:
        corrected = correct_rows(rows, candidate["slopes"])
        report = algorithm.evaluate(corrected, params)
        ratio = float(report["metrics"]["reference_rmse_ratio"])
        evaluated.append({
            "label": candidate["label"],
            "labels": [candidate["label"]],
            "slopes": dict(candidate["slopes"]),
            "reference_rmse_ratio": round(ratio, 8),
            "raw_reference_rmse_pa": report["metrics"]["raw_reference_rmse_pa"],
            "smoothed_reference_rmse_pa": report["metrics"]["smoothed_reference_rmse_pa"],
            "gate_passed": bool(ratio <= threshold),
            "by_instrument": worst_by_instrument(report["records"]),
        })
    return sorted(evaluated, key=lambda item: item["label"])


def baseline_segments(rows, params):
    """Uncorrected most severe segment per instrument (the 原区段 of a new batch)."""
    report = algorithm.evaluate(rows, params)
    return worst_by_instrument(report["records"])


# ---------------------------------------------------------------------------
# Shift re-plan
# ---------------------------------------------------------------------------

def plan(rows, params, original_segments, capacity, accepted_count=0,
         ranges=None, threshold=THRESHOLD, overlap_required=OVERLAP_SECONDS):
    """Assess pending instruments under every correction and fill shift slots.

    ``original_segments`` maps the instruments under re-plan to the segment the
    order must still be re-tested at (its 原区段); ``accepted_count`` orders
    already occupy shift slots.  ``ranges`` defaults to no calibration at all
    (one uncalibrated correction).
    """
    if capacity < 0:
        raise DriftError("Shift capacity cannot be negative.")
    if accepted_count < 0:
        raise DriftError("Accepted order count cannot be negative.")
    ranges = ranges or {}
    slots = max(0, capacity - accepted_count)

    corrections = evaluate_corrections(rows, params, ranges, threshold)
    gate_ok = all(correction["gate_passed"] for correction in corrections)

    assessments = {}
    for instrument, original in sorted(original_segments.items()):
        per_correction = [correction_view(correction, instrument, original, overlap_required)
                          for correction in corrections]
        gate_set = all(item["gate_passed"] for item in per_correction)
        overlap_set = all(item["overlap_ok"] for item in per_correction)
        severities = [item["worst_segment"]["observed_drop_pa"]
                      for item in per_correction if item["worst_segment"] is not None]
        assessments[instrument] = {
            "instrument": instrument,
            "benches": sorted({row["bench"] for row in rows if row["instrument"] == instrument}),
            "candidate_count": len(per_correction),
            "candidates": per_correction,
            "original_segment": segment_view(original),
            "gate_set_ok": bool(gate_set),
            "overlap_set_ok": bool(overlap_set),
            "eligible": bool(gate_set and overlap_set),
            "severity_pa": round(float(min(severities)), 6) if severities else 0.0,
            "max_severity_pa": round(float(max(severities)), 6) if severities else 0.0,
            "blocked": None if gate_set and overlap_set else (
                "missing_segment" if not severities else
                "gate_not_met" if not gate_set else "no_overlap"),
        }

    # Selection under each correction: rank eligible instruments by severity
    # under that correction and keep the top ``slots``.
    selections = {}
    for correction in corrections:
        label = correction["label"]
        ranked = []
        for instrument, item in assessments.items():
            if not item["eligible"]:
                continue
            view = next(view for view in item["candidates"] if label in view["labels"])
            segment = view["worst_segment"]
            ranked.append((-(segment["observed_drop_pa"] if segment else 0.0), instrument, view))
        ranked.sort()
        selections[label] = [instrument for _, instrument, _ in ranked[:slots]]

    selected = [instrument for instrument in assessments
                if assessments[instrument]["eligible"]
                and all(instrument in selections[correction["label"]] for correction in corrections)]
    selected.sort(key=lambda name: (-assessments[name]["max_severity_pa"], name))
    excluded = [instrument for instrument in assessments
                if assessments[instrument]["eligible"] and instrument not in selected]

    orders = []
    for instrument in selected:
        item = assessments[instrument]
        governing = sorted(
            (view for view in item["candidates"] if view["worst_segment"] is not None),
            key=lambda view: (-view["worst_segment"]["observed_drop_pa"], view["labels"][0]),
        )[0]
        orders.append({
            "instrument": instrument,
            "segment": governing["worst_segment"],
            "segment_correction": governing["labels"][0],
            "severity_pa": item["max_severity_pa"],
            "original_segment": item["original_segment"],
            "corrections": [dict(view) for view in item["candidates"]],
        })

    return {
        "capacity": capacity,
        "accepted_count": accepted_count,
        "slots": slots,
        "threshold": threshold,
        "overlap_required": overlap_required,
        "slope_ranges": {bench: list(span) for bench, span in sorted(ranges.items())},
        "corrections": [
            {"labels": correction["labels"],
             "slopes": {bench: round(slope, 6) for bench, slope in correction["slopes"].items()},
             "reference_rmse_ratio": correction["reference_rmse_ratio"],
             "gate_passed": correction["gate_passed"]}
            for correction in corrections
        ],
        "gate_ok": gate_ok,
        "assessments": [assessments[name] for name in sorted(assessments)],
        "selections": selections,
        "new_orders": orders,
        "blocked_gate": [name for name, item in sorted(assessments.items()) if not item["gate_set_ok"]],
        "blocked_overlap": [name for name, item in sorted(assessments.items())
                            if item["gate_set_ok"] and not item["overlap_set_ok"]],
        "blocked_selection": excluded,
        "missing_segment": [name for name, item in sorted(assessments.items())
                            if item["blocked"] == "missing_segment"],
        "deferred": excluded,
    }
