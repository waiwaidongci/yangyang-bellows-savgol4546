"""Drift calibration, order confirmation and shift re-dispatch.

All shift mutations serialise on the shift row lock (``SELECT ... FOR UPDATE``)
and take the next ``confirmed_seq`` from that row.  A calibration backfill and
order acceptance therefore apply strictly in the order they are confirmed,
regardless of which one started first.

Rules enforced here:

* A late calibration backfill withdraws every still-pending order and replans
  the order list against the free slots.  Accepted orders keep their original
  segment (原区段) and their shift slot.
* Pending orders are withdrawn because their basis no longer holds; every new
  order must be selected under *every* correction and must keep its most
  severe segment on the same trace as its 原区段 with ≥ 2 overlapping seconds.
* Readback of any order keeps the original segment and the decision basis.
"""
from uuid import UUID

from src.database import pool
from src.domain import calibration
from src.domain.contract import Parameters
from src.domain.calibration import DriftError
from src.errors import Problem
from src.models import audit, datasets, retests


def _shift_or_404(conn, shift_id, lock=False):
    shift = retests.get_shift(conn, shift_id, lock=lock)
    if shift is None:
        raise Problem(404, "shift_missing", "Retest shift was not found.")
    return shift


def _order_view(order):
    return {
        "order_id": order["id"],
        "instrument": order["instrument"],
        "state": order["state"],
        "basis_version": order["basis_version"],
        "confirmed_seq": order["confirmed_seq"],
        "segment": order["segment"],
        "original_segment": order["original_segment"],
        "basis": order.get("basis"),
        "prior_order_id": order.get("prior_order_id"),
    }


def _used_slots(orders):
    return sum(1 for order in orders if order["state"] == "accepted")


def create_shift(data, actor_id):
    with pool.connection() as conn:
        if retests.get_shift_by_name(conn, data.name) is not None:
            raise Problem(409, "shift_name_conflict", "That shift name already identifies a bench pool.")
        shift = retests.insert_shift(conn, data.name, data.capacity, actor_id)
        audit.record(conn, actor_id, "retest_shift.created", shift["id"], {"capacity": data.capacity})
    return shift


def list_shifts(limit, offset):
    with pool.connection() as conn:
        return retests.list_shifts(conn, limit, offset)


def shift_detail(shift_id):
    with pool.connection() as conn:
        shift = _shift_or_404(conn, shift_id)
        orders = retests.list_orders(conn, shift_id)
        calibrations = retests.list_calibrations(conn, shift_id)
    used = _used_slots(orders)
    return {
        **shift,
        "used_slots": used,
        "remaining_slots": max(0, shift["capacity"] - used),
        "calibrations": calibrations,
        "orders": [_order_view(order) for order in orders],
    }


def _load_basis_rows(conn, dataset_id):
    dataset = datasets.retrieve(conn, dataset_id)
    if dataset is None:
        raise Problem(404, "dataset_missing", "Observation batch was not found.")
    return dataset


def _candidate_segments(conn, shift_id, accepted):
    """Original segments of every instrument still eligible for a new order.

    Pending orders plus instruments withdrawn by a calibration (but never
    accepted) stay candidates, so a later corrected calibration can re-dispatch
    them.  Instruments already accepted keep their slot and are never candidates.
    """
    excluded = {order["instrument"] for order in accepted}
    candidates = {}
    for order in retests.list_orders(conn, shift_id):
        if order["instrument"] in excluded:
            continue
        if order["state"] == "pending" or (
                order["state"] == "withdrawn" and order["withdrawn_reason"] == "calibration_backfilled"):
            candidates[order["instrument"]] = order["original_segment"]
    return candidates


def _apply_plan(conn, shift, plan, actor_id, seq, dataset_id, reason, candidate_segments=None):
    """Withdraw pending orders and insert the new ones for one confirmed step.

    ``candidate_segments`` maps the instruments under re-plan to the segment the
    new order must carry as its 原区段; without it the new order inherits the
    segment of the order it replaces (pending orders only).
    """
    orders = retests.list_orders(conn, shift["id"])
    pending = [order for order in orders if order["state"] == "pending"]
    prior = {order["instrument"]: order for order in pending}
    withdrawn = []
    for order in sorted(pending, key=lambda item: (item["instrument"], item["confirmed_seq"])):
        gone = retests.mark_withdrawn(conn, order["id"], reason)
        retests.record_event(conn, shift["id"], order["id"], "order.withdrawn", seq,
                             {"reason": reason, "instrument": order["instrument"],
                              "original_segment": order["original_segment"]})
        withdrawn.append(_order_view({**gone, "basis": order["basis"]}))

    dispatched = []
    for item in plan["new_orders"]:
        previous = prior.get(item["instrument"])
        original = item["original_segment"]
        if candidate_segments is not None:
            original = candidate_segments.get(item["instrument"], original)
        version = retests.latest_basis_version(conn, shift["id"], item["instrument"]) + 1
        basis = {
            "threshold": plan["threshold"],
            "overlap_seconds": plan["overlap_required"],
            "slope_ranges": plan["slope_ranges"],
            "corrections": plan["corrections"],
            "assessments": [a for a in plan["assessments"] if a["instrument"] == item["instrument"]],
        }
        order = retests.insert_order(
            conn, shift["id"], item["instrument"], dataset_id,
            original, item["segment"], basis,
            previous["id"] if previous else None, seq, version, actor_id,
        )
        retests.record_event(conn, shift["id"], order["id"], "order.dispatched", seq,
                             {"instrument": item["instrument"], "segment": item["segment"],
                              "original_segment": original,
                              "correction": item["segment_correction"]})
        dispatched.append(_order_view(order))
    return withdrawn, dispatched


def _blocked_sets(plan):
    return {
        "blocked_gate": plan["blocked_gate"],
        "blocked_overlap": plan["blocked_overlap"],
        "blocked_selection": plan["blocked_selection"],
        "deferred": plan["deferred"],
    }


def backfill(shift_id, data, actor_id):
    """Record late calibration records and re-dispatch pending orders."""
    records = [record.model_dump() for record in data.calibrations]
    with pool.connection() as conn:
        shift = _shift_or_404(conn, shift_id, lock=True)
        dataset_id = retests.active_dataset(conn, shift_id)
        if dataset_id is None:
            raise Problem(409, "no_active_batch", "Dispatch a batch before backfilling calibrations.")
        fresh = []
        for record in records:
            existing = retests.get_calibration(conn, shift_id, record["calibration_id"])
            if existing is not None:
                if (existing["bench"], existing["slope_low"], existing["slope_high"]) != (
                        record["bench"], record["slope_low"], record["slope_high"]):
                    raise Problem(409, "calibration_conflict",
                                  "That calibration id already states different slope limits.")
                continue
            fresh.append(record)
        dataset = _load_basis_rows(conn, dataset_id)
        # list_calibrations is ordered by confirmed_seq; the fresh records were
        # confirmed last, so a re-calibration supersedes the earlier print.
        all_records = [dict(row) for row in retests.list_calibrations(conn, shift_id)] + fresh
        try:
            ranges = calibration.slope_ranges(all_records)
        except DriftError as error:
            raise Problem(422, "calibration_invalid", str(error)) from None
        orders = retests.list_orders(conn, shift_id)
        accepted = [order for order in orders if order["state"] == "accepted"]
        if not fresh:
            # Replaying already-confirmed records changes nothing: no new
            # confirmation step, no re-plan and no basis churn.
            candidates = _candidate_segments(conn, shift_id, accepted)
            plan = calibration.plan(
                dataset["rows"], Parameters(), candidates, shift["capacity"], len(accepted),
                ranges=ranges,
            )
            seq = shift["next_seq"]
            withdrawn, dispatched = [], []
        else:
            seq = retests.take_seq(conn, shift_id)
            for record in fresh:
                retests.insert_calibration(conn, shift_id, record, seq, actor_id)
            candidates = _candidate_segments(conn, shift_id, accepted)
            plan = calibration.plan(
                dataset["rows"], Parameters(), candidates, shift["capacity"], len(accepted),
                ranges=ranges,
            )
            withdrawn, dispatched = _apply_plan(
                conn, shift, plan, actor_id, seq, dataset_id, "calibration_backfilled",
                candidate_segments=candidates,
            )
            retests.record_event(conn, shift["id"], None, "calibration.backfilled", seq,
                                 {"received": len(fresh), "ranges": plan["slope_ranges"]})
        audit.record(conn, actor_id, "retest.calibration_backfilled", shift_id,
                     {"received": len(fresh), "withdrawn": len(withdrawn), "dispatched": len(dispatched)})
        orders = retests.list_orders(conn, shift_id)
    accepted = [order for order in orders if order["state"] == "accepted"]
    used = len(accepted)
    return {
        "shift_id": shift_id,
        "confirmed_seq": seq,
        "used_slots": used,
        "remaining_slots": max(0, shift["capacity"] - used),
        "capacity": shift["capacity"],
        "accepted": [
            _order_view(order) for order in
            sorted(accepted, key=lambda item: (item["confirmed_seq"], str(item["id"])))
        ],
        "withdrawn": withdrawn,
        "dispatched": dispatched,
        **_blocked_sets(plan),
    }


def add_orders(shift_id, data, actor_id):
    """Dispatch a new batch of retests under the current calibration."""
    with pool.connection() as conn:
        shift = _shift_or_404(conn, shift_id, lock=True)
        dataset = _load_basis_rows(conn, data.dataset_id)
        orders = retests.list_orders(conn, shift_id)
        accepted = [order for order in orders if order["state"] == "accepted"]
        try:
            baseline = calibration.baseline_segments(dataset["rows"], Parameters())
        except ValueError as error:
            raise Problem(422, "batch_invalid", str(error)) from None
        # Pending backups from an earlier batch keep their own 原区段; a fresh
        # batch supplies the baseline for every newly seen instrument.
        for order in orders:
            if order["state"] != "accepted":
                baseline.setdefault(order["instrument"], order["original_segment"])
        for order in accepted:
            baseline.pop(order["instrument"], None)
        records = [dict(row) for row in retests.list_calibrations(conn, shift_id)]
        try:
            ranges = calibration.slope_ranges(records)
            plan = calibration.plan(
                dataset["rows"], Parameters(), baseline, shift["capacity"], len(accepted),
                ranges=ranges,
            )
        except DriftError as error:
            raise Problem(422, "calibration_invalid", str(error)) from None
        seq = retests.take_seq(conn, shift_id)
        # Pending orders from an earlier batch are withdrawn when a new batch
        # confirms; only accepted orders occupy slots.
        withdrawn, dispatched = _apply_plan(
            conn, shift, plan, actor_id, seq, data.dataset_id, "superseded_by_new_batch",
            candidate_segments=baseline,
        )
        retests.record_event(conn, shift["id"], None, "orders.added", seq,
                             {"dataset_id": str(data.dataset_id),
                              "dispatched": [item["instrument"] for item in dispatched]})
        audit.record(conn, actor_id, "retest.orders_added", shift_id,
                     {"dataset_id": str(data.dataset_id), "dispatched": len(dispatched)})
    used = len(accepted)
    return {
        "shift_id": shift_id,
        "confirmed_seq": seq,
        "used_slots": used,
        "remaining_slots": max(0, shift["capacity"] - used),
        "capacity": shift["capacity"],
        "withdrawn": withdrawn,
        "dispatched": dispatched,
        **_blocked_sets(plan),
    }


def accept_order(order_id, data, actor_id):
    """Confirm one pending order; acceptance serialises with late backfills."""
    with pool.connection() as conn:
        order = retests.get_order(conn, order_id)
        if order is None:
            raise Problem(404, "order_missing", "Retest order was not found.")
        shift = _shift_or_404(conn, order["shift_id"], lock=True)
        order = retests.get_order(conn, order_id, lock=True)
        if order["state"] == "accepted":
            return _accept_receipt(conn, shift, order)
        if order["state"] != "pending":
            raise Problem(409, "order_withdrawn",
                          "That order was withdrawn by a later calibration; wait for the re-planned order.")
        used = _used_slots(retests.list_orders(conn, shift["id"]))
        if used >= shift["capacity"]:
            raise Problem(409, "capacity_exhausted", "Every shift slot is already occupied.")
        seq = retests.take_seq(conn, shift["id"])
        accepted = retests.mark_accepted(conn, order_id)
        retests.record_event(conn, shift["id"], order_id, "order.accepted", seq,
                             {"instrument": order["instrument"], "note": data.note,
                              "original_segment": order["original_segment"]})
        audit.record(conn, actor_id, "retest.order_accepted", order_id,
                     {"shift_id": str(shift["id"]), "instrument": order["instrument"]})
        return _accept_receipt(conn, shift, accepted)


def _accept_receipt(conn, shift, order):
    used = _used_slots(retests.list_orders(conn, shift["id"]))
    return {
        "order_id": order["id"],
        "instrument": order["instrument"],
        "state": order["state"],
        "confirmed_seq": order["confirmed_seq"],
        "original_segment": order["original_segment"],
        "accepted_slot": used,
        "used_slots": used,
        "capacity": shift["capacity"],
    }


def order_detail(order_id):
    with pool.connection() as conn:
        order = retests.get_order(conn, order_id)
        if order is None:
            raise Problem(404, "order_missing", "Retest order was not found.")
        events = retests.list_events(conn, order["shift_id"], 100, 0)
    view = _order_view(order)
    view["events"] = [event for event in events if event["order_id"] == order["id"]]
    return view


def calibrations(shift_id):
    with pool.connection() as conn:
        _shift_or_404(conn, shift_id)
        return retests.list_calibrations(conn, shift_id)


def events(shift_id, limit, offset):
    with pool.connection() as conn:
        _shift_or_404(conn, shift_id)
        return retests.list_events(conn, shift_id, limit, offset)


def orders(shift_id):
    with pool.connection() as conn:
        _shift_or_404(conn, shift_id)
        return [_order_view(order) for order in retests.list_orders(conn, shift_id)]
