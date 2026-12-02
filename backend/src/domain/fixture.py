"""Eighteen quiet-bench traces with paired secondary reference readings."""
from random import Random


def sample_rows():
    rng = Random(20891)
    rows = []
    for trace in range(18):
        bench = ("quiet_a", "quiet_b")[trace % 2]
        initial = rng.uniform(550, 775)
        extra_decay = rng.uniform(4.6, 8.5) if trace % 3 != 1 else 0.0
        direction = rng.choice((-1, 1))
        for second in range(10):
            clean = initial - (0.95 + extra_decay) * second - 0.06 * second ** 2
            rows.append({
                "id": f"pressure-{trace + 1:02d}-{second:02d}", "bench": bench,
                "instrument": f"ACC-{trace // 2 + 1:02d}", "trace": f"trace-{trace + 1:02d}", "second": second,
                "pressure_pa": round(clean + 1.9 * direction * (-1) ** second + rng.gauss(0, 0.36), 3),
                "reference_pa": round(clean + rng.gauss(0, 0.09), 3),
            })
    return rows
