"""Load the canonical drift incident into PostgreSQL through the services.

Idempotent by shift name: a freshly seeded shift records the on-time batch,
accepts the first order and replays the late calibration backfill and the
narrowed backfill.  Re-running against an existing shift is a no-op.

Run from ``backend/``::

    python -m scripts.seed_drift_shift
"""
from __future__ import annotations

import json

from src.database import pool
from src.domain.calibration_scenario import SHIFT_NAME, build_scenario
from src.errors import Problem
from src.models import datasets, retests, users
from src.schemas.datasets import DatasetInput
from src.schemas.retests import (
    AcceptItem,
    AddOrdersInput,
    CalibrationBatchInput,
    CalibrationInput,
    ShiftInput,
)
from src.services import retests as service
from src.services.datasets import ingest


def _analyst(conn):
    user = users.by_username(conn, "analyst")
    if user is None:
        raise RuntimeError("Run scripts.seed_demo first to create the analyst account.")
    return user


def seed_drift_shift() -> dict:
    scenario = build_scenario()
    with pool.connection() as conn:
        actor = _analyst(conn)
        existing = retests.get_shift_by_name(conn, SHIFT_NAME)
    if existing is not None:
        return {"shift_id": str(existing["id"]), "skipped": True}

    dataset_name = f"{SHIFT_NAME}-batch"
    dataset = ingest(DatasetInput(name=dataset_name, rows=scenario["dataset_rows"]), actor["id"])

    shift = service.create_shift(
        ShiftInput(name=SHIFT_NAME, capacity=scenario["meta"]["capacity"]), actor["id"],
    )
    on_time = service.add_orders(shift["id"], AddOrdersInput(dataset_id=dataset["id"]), actor["id"])
    accepted = service.accept_order(on_time["dispatched"][0]["order_id"], AcceptItem(note="early accept"), actor["id"])

    bad = service.backfill(
        shift["id"], CalibrationBatchInput(calibrations=[CalibrationInput(**raw) for raw in scenario["bad_records"]]),
        actor["id"],
    )
    good = service.backfill(
        shift["id"], CalibrationBatchInput(calibrations=[CalibrationInput(**raw) for raw in scenario["good_records"]]),
        actor["id"],
    )
    return {
        "shift_id": str(shift["id"]),
        "dataset_id": str(dataset["id"]),
        "accepted": accepted["instrument"],
        "after_bad_dispatched": [order["instrument"] for order in bad["dispatched"]],
        "after_good_dispatched": [order["instrument"] for order in good["dispatched"]],
        "remaining_slots": good["remaining_slots"],
    }


if __name__ == "__main__":
    pool.open(wait=True)
    try:
        print(json.dumps(seed_drift_shift(), ensure_ascii=False, indent=2, default=str))
    finally:
        pool.close()
