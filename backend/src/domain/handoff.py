"""Combine consecutive decay observations into actionable workbench intervals."""
from collections import Counter
from itertools import groupby


def _segments(records):
    marked = sorted((row for row in records if row["review"]), key=lambda row: (row["trace"], row["second"]))
    for trace, points in groupby(marked, key=lambda row: row["trace"]):
        for _, region in groupby(enumerate(points), key=lambda pair: pair[1]["second"] - pair[0]):
            run = [row for _, row in region]
            if len(run) < 2:
                continue
            start, end = run[0], run[-1]
            yield {"id": f"{trace}:{start['second']}", "trace": trace,
                   "instrument": start["instrument"], "bench": start["bench"],
                   "start_s": start["second"], "end_s": end["second"],
                   "peak_drop_pa_per_second": max(row["pressure_drop_pa_per_second"] for row in run),
                   "observed_drop_pa": round(start["smoothed_pressure_pa"] - end["smoothed_pressure_pa"], 6)}


def segments(records):
    """Public entry point: consecutive suspicious segments."""
    return list(_segments(records))


def plan(records, capacity):
    segments = sorted(_segments(records), key=lambda row: (-row["observed_drop_pa"], row["trace"], row["start_s"]))
    first_by_instrument = {}
    for segment in segments:
        first_by_instrument.setdefault(segment["instrument"], segment)
    ranked = list(first_by_instrument.values())
    items = ranked[:capacity]
    return {"items": items, "capacity_unit": "one_bellows_bench_recheck",
            "segment_count": len(segments), "unique_instruments": len(ranked),
            "rechecks_by_bench": dict(Counter(item["bench"] for item in items)),
            "deferred_instruments": [item["instrument"] for item in ranked[capacity:]]}
