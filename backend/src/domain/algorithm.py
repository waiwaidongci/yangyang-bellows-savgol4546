"""Smooth acoustic-instrument bellows decay with fitted local quadratics."""
from collections import defaultdict

import numpy as np
from scipy.signal import savgol_filter


LEAK_RATE = 4.0
POLYNOMIAL_ORDER = 2


def evaluate(rows, params):
    by_trace = defaultdict(list)
    for row in rows:
        by_trace[row["trace"]].append(row)
    window = 2 * params.half_window + 1
    records, raw_errors, smoothed_errors = [], [], []
    for trace, observations in sorted(by_trace.items()):
        observations.sort(key=lambda row: row["second"])
        seconds = [row["second"] for row in observations]
        if len(seconds) < window:
            raise ValueError(f"Trace {trace} has fewer readings than the smoothing window.")
        if any(right - left != 1 for left, right in zip(seconds, seconds[1:])):
            raise ValueError(f"Trace {trace} must have a unique reading per consecutive second.")
        if len({(row["bench"], row["instrument"]) for row in observations}) != 1:
            raise ValueError(f"Trace {trace} mixes instruments or benches.")
        readings = np.array([row["pressure_pa"] for row in observations])
        reference = np.array([row["reference_pa"] for row in observations])
        smoothed = savgol_filter(readings, window, POLYNOMIAL_ORDER, mode="interp")
        drop_rate = -savgol_filter(readings, window, POLYNOMIAL_ORDER, deriv=1, delta=1.0, mode="interp")
        raw_errors.extend((readings - reference) ** 2)
        smoothed_errors.extend((smoothed - reference) ** 2)
        for index, (row, pressure, rate) in enumerate(zip(observations, smoothed, drop_rate)):
            centered = params.half_window <= index < len(observations) - params.half_window
            records.append({
                "id": row["id"], "instrument": row["instrument"], "trace": trace, "bench": row["bench"],
                "second": row["second"], "smoothed_pressure_pa": round(float(pressure), 6),
                "pressure_drop_pa_per_second": round(float(rate), 6), "centered_window": centered,
                "review": bool(centered and rate >= LEAK_RATE),
            })
    before = float(np.sqrt(np.mean(raw_errors)))
    after = float(np.sqrt(np.mean(smoothed_errors)))
    if before < 0.01:
        raise ValueError("Reference residual must exceed 0.01 Pa RMS to validate attenuation.")
    return {
        "metrics": {"reference_rmse_ratio": round(after / before, 8),
                    "raw_reference_rmse_pa": round(before, 6), "smoothed_reference_rmse_pa": round(after, 6)},
        "diagnostics": {"sample_period_seconds": 1, "trace_count": len(by_trace), "window": window,
                        "polynomial_order": POLYNOMIAL_ORDER, "minimum_leak_rate_pa_per_second": LEAK_RATE},
        "records": records,
    }
