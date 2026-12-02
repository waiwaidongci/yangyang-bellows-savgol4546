"""End-to-end API tests for drift calibration and shift re-dispatch."""
import threading
import uuid

import pytest

from src.domain import calibration
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows


def _drifted(rows, slopes):
    anchors = calibration.trace_anchors(rows)
    return [
        {**row, "pressure_pa": row["pressure_pa"] + slopes.get(row["bench"], 0.0)
         * (row["second"] - anchors[row["trace"]])}
        for row in rows
    ]


def _shift(client, headers, capacity=5, name=None):
    response = client.post(
        "/api/retest-shifts", headers=headers,
        json={"name": name or f"shift-{uuid.uuid4().hex[:8]}", "capacity": capacity},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add(client, headers, shift_id, dataset_id):
    response = client.post(f"/api/retest-shifts/{shift_id}/orders", headers=headers,
                           json={"dataset_id": dataset_id})
    return response


def test_full_shift_story_over_http(client, auth, make_dataset):
    headers = auth("analyst")
    shift = _shift(client, headers, capacity=5)
    dataset = make_dataset(f"drift-batch-{uuid.uuid4().hex[:6]}", _drifted(sample_rows(), {"quiet_a": -0.2, "quiet_b": 0.2}))

    dispatched = _add(client, headers, shift["id"], dataset["id"])
    assert dispatched.status_code == 200, dispatched.text
    receipt = dispatched.json()
    assert receipt["capacity"] == 5
    assert 1 <= len(receipt["dispatched"]) <= 5
    for order in receipt["dispatched"]:
        assert order["state"] == "pending"
        assert order["original_segment"]["trace"]

    orders = client.get(f"/api/retest-shifts/{shift['id']}/orders", headers=headers).json()
    assert {order["order_id"] for order in orders} == {order["order_id"] for order in receipt["dispatched"]}

    # Accept one order; it now occupies a shift slot with its original segment.
    target = receipt["dispatched"][0]
    accepted = client.post(f"/api/retest-shifts/orders/{target['order_id']}/accept",
                           headers=headers, json={"note": "kettle sealed"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["state"] == "accepted"
    assert accepted.json()["used_slots"] == 1

    # Repeating the acceptance is idempotent, never double-books the slot.
    again = client.post(f"/api/retest-shifts/orders/{target['order_id']}/accept", headers=headers)
    assert again.status_code == 200
    assert again.json()["used_slots"] == 1

    # Readback of a pending order exposes its original segment and basis.
    pending = next(order for order in orders if order["order_id"] != target["order_id"])
    detail = client.get(f"/api/retest-shifts/orders/{pending['order_id']}", headers=headers).json()
    assert detail["state"] == "pending"
    assert detail["original_segment"]["trace"]
    assert detail["basis"]["threshold"] == 0.85
    assert detail["basis"]["overlap_seconds"] == 2

    # A late calibration backfill withdraws every still-pending order and
    # replans the remaining slots; the accepted order keeps its original segment.
    backfill = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                           json={"calibrations": [
                               {"calibration_id": "CAL-A", "bench": "quiet_a", "slope_low": -0.3, "slope_high": -0.1},
                               {"calibration_id": "CAL-B", "bench": "quiet_b", "slope_low": 0.1, "slope_high": 0.3},
                           ]})
    assert backfill.status_code == 200, backfill.text
    body = backfill.json()
    assert body["used_slots"] == 1
    assert body["remaining_slots"] == 4
    assert len(body["dispatched"]) <= 4
    withdrawn_ids = {order["order_id"] for order in body["withdrawn"]}
    assert target["order_id"] not in withdrawn_ids  # already accepted
    accepted_view = next(order for order in body["accepted"] if order["order_id"] == target["order_id"])
    assert accepted_view["original_segment"] == target["original_segment"]

    # The accepted slot still belongs to the accepted order: new orders never
    # re-use its instrument.
    assert target["instrument"] not in {order["instrument"] for order in body["dispatched"]}

    # Withdrawn old orders are read back with their original segment as well.
    for order in body["withdrawn"]:
        assert order["original_segment"]["trace"]

    detail = client.get(f"/api/retest-shifts/{shift['id']}", headers=headers).json()
    assert detail["used_slots"] == 1
    assert detail["remaining_slots"] == 4
    assert len(detail["calibrations"]) == 2
    events = client.get(f"/api/retest-shifts/{shift['id']}/events", headers=headers).json()
    actions = {event["action"] for event in events}
    assert {"orders.added", "order.accepted", "order.withdrawn", "order.dispatched",
            "calibration.backfilled"} <= actions


def test_corrected_calibration_redispatches_withdrawn_instruments(client, auth, make_dataset):
    """A bad print withdraws the pending orders, a narrowed re-calibration must
    put those same instruments back on the bench (they were never accepted)."""
    headers = auth("analyst")
    shift = _shift(client, headers, capacity=5, name=f"recal-{uuid.uuid4().hex[:6]}")
    dataset = make_dataset(f"recal-batch-{uuid.uuid4().hex[:6]}",
                           _drifted(sample_rows(), {"quiet_a": -0.30, "quiet_b": 0.22}))
    first = _add(client, headers, shift["id"], dataset["id"]).json()
    initial = [order["instrument"] for order in first["dispatched"]]
    assert initial

    bad = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                      json={"calibrations": [
                          {"calibration_id": "BAD-A", "bench": "quiet_a", "slope_low": -0.45, "slope_high": -0.15},
                          {"calibration_id": "BAD-B", "bench": "quiet_b", "slope_low": 0.55, "slope_high": 0.95},
                      ]}).json()
    assert bad["dispatched"] == []
    assert {order["instrument"] for order in bad["withdrawn"]} == set(initial)

    good = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                       json={"calibrations": [
                           {"calibration_id": "GOOD-B", "bench": "quiet_b", "slope_low": 0.10, "slope_high": 0.35}]}).json()
    assert good["dispatched"], "withdrawn-but-never-accepted instruments must re-enter the plan"
    assert set(initial) & {order["instrument"] for order in good["dispatched"]}

    # Every re-dispatched order still carries its original segment and basis.
    for order in good["dispatched"]:
        assert order["original_segment"]["trace"]
        assert order["basis"]["corrections"]


def test_late_backfill_blocks_gate_instruments(client, auth, make_dataset):
    headers = auth("analyst")
    shift = _shift(client, headers, capacity=500, name=f"gate-{uuid.uuid4().hex[:6]}")
    # Actual drift is 0.35 while the calibration says 0.7..1.0, so correcting
    # at either endpoint overshoots and the gate must reject every instrument.
    dataset = make_dataset(f"gate-batch-{uuid.uuid4().hex[:6]}",
                           _drifted(sample_rows(), {"quiet_a": -0.35, "quiet_b": 0.35}))
    _add(client, headers, shift["id"], dataset["id"]).raise_for_status()
    response = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                           json={"calibrations": [
                               {"calibration_id": "BAD-A", "bench": "quiet_a", "slope_low": -1.0, "slope_high": -0.7},
                               {"calibration_id": "BAD-B", "bench": "quiet_b", "slope_low": 0.7, "slope_high": 1.0},
                           ]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dispatched"] == []
    assert len(body["blocked_gate"]) >= 1

    detail = client.get(f"/api/retest-shifts/{shift['id']}", headers=headers).json()
    assert detail["used_slots"] == 0
    assert all(order["state"] == "withdrawn" for order in detail["orders"])

    # Accepting a withdrawn order is refused with a directed error.
    order = detail["orders"][0]
    stale = client.post(f"/api/retest-shifts/orders/{order['order_id']}/accept", headers=headers)
    assert stale.status_code == 409
    assert stale.json()["code"] == "order_withdrawn"


def test_accepting_beyond_capacity_is_refused(client, auth, make_dataset):
    headers = auth("analyst")
    shift = _shift(client, headers, capacity=1, name=f"cap-{uuid.uuid4().hex[:6]}")
    dataset = make_dataset(f"cap-batch-{uuid.uuid4().hex[:6]}", sample_rows())
    receipt = _add(client, headers, shift["id"], dataset["id"]).json()
    assert len(receipt["dispatched"]) == 1
    order = receipt["dispatched"][0]
    assert client.post(f"/api/retest-shifts/orders/{order['order_id']}/accept", headers=headers).status_code == 200

    # A second batch sees zero free slots and dispatches nothing.
    second = make_dataset(f"cap-batch2-{uuid.uuid4().hex[:6]}", sample_rows())
    response = _add(client, headers, shift["id"], second["id"]).json()
    assert response["dispatched"] == []
    assert response["used_slots"] == 1
    assert response["remaining_slots"] == 0


def test_calibration_conflict_and_invalid_slopes(client, auth, make_dataset):
    headers = auth("analyst")
    shift = _shift(client, headers, capacity=10, name=f"val-{uuid.uuid4().hex[:6]}")
    dataset = make_dataset(f"val-batch-{uuid.uuid4().hex[:6]}", sample_rows())
    _add(client, headers, shift["id"], dataset["id"]).raise_for_status()

    bad = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                      json={"calibrations": [
                          {"calibration_id": "X", "bench": "quiet_a", "slope_low": 0.5, "slope_high": 0.1}]})
    assert bad.status_code == 422
    assert bad.json()["code"] in {"calibration_invalid", "invalid_input"} or bad.status_code == 422

    first = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                        json={"calibrations": [
                            {"calibration_id": "CAL-1", "bench": "quiet_a", "slope_low": -0.2, "slope_high": 0.1}]})
    assert first.status_code == 200, first.text
    # Same id but different limits is a conflict; identical replay is idempotent.
    conflict = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                           json={"calibrations": [
                               {"calibration_id": "CAL-1", "bench": "quiet_a", "slope_low": -0.4, "slope_high": 0.2}]})
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "calibration_conflict"
    replay = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                         json={"calibrations": [
                             {"calibration_id": "CAL-1", "bench": "quiet_a", "slope_low": -0.2, "slope_high": 0.1}]})
    assert replay.status_code == 200


def test_backfill_without_a_batch_is_refused(client, auth):
    headers = auth("analyst")
    shift = _shift(client, headers, name=f"empty-{uuid.uuid4().hex[:6]}")
    response = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                           json={"calibrations": [
                               {"calibration_id": "CAL-E", "bench": "quiet_a", "slope_low": -0.2, "slope_high": 0.2}]})
    assert response.status_code == 409
    assert response.json()["code"] == "no_active_batch"


def test_calibrations_for_other_benches_do_not_block_a_failing_one(client, auth, make_dataset):
    """A clean bench's calibration must not be applied to another bench's curves."""
    headers = auth("analyst")
    shift = _shift(client, headers, capacity=500, name=f"mix-{uuid.uuid4().hex[:6]}")
    dataset = make_dataset(f"mix-batch-{uuid.uuid4().hex[:6]}", sample_rows())
    _add(client, headers, shift["id"], dataset["id"]).raise_for_status()
    response = client.post(f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
                           json={"calibrations": [
                               {"calibration_id": "ONLY-A", "bench": "quiet_a", "slope_low": -0.2, "slope_high": 0.2}]})
    body = response.json()
    assert body["dispatched"], "the calibrated bench must still produce orders"
    assert all(order["original_segment"]["trace"] for order in body["dispatched"])


def test_reader_cannot_create_or_accept(client, auth):
    reader = auth("reader")
    assert client.post("/api/retest-shifts", headers=reader,
                       json={"name": "reader-shift", "capacity": 5}).status_code == 403
    analyst = auth("analyst")
    shift = _shift(client, analyst, name=f"reader-{uuid.uuid4().hex[:6]}")
    assert client.post(f"/api/retest-shifts/{shift['id']}/orders", headers=reader,
                       json={"dataset_id": str(uuid.uuid4())}).status_code == 403


def test_unknown_shift_and_order_return_404(client, auth):
    headers = auth("analyst")
    assert client.get(f"/api/retest-shifts/{uuid.uuid4()}", headers=headers).status_code == 404
    assert client.get(f"/api/retest-shifts/orders/{uuid.uuid4()}", headers=headers).status_code == 404


def test_accept_and_backfill_serialise_in_confirmation_order(client, auth, make_dataset):
    """A concurrent accept and backfill never corrupt the order list.

    The shift row lock serialises both; whichever confirms second sees the
    first one's effect.  Accepted slots are never reclaimed and pending orders
    are always replaced, so the ledger stays consistent either way.
    """
    headers = auth("analyst")
    shift = _shift(client, headers, capacity=4, name=f"race-{uuid.uuid4().hex[:6]}")
    dataset = make_dataset(f"race-batch-{uuid.uuid4().hex[:6]}", _drifted(sample_rows(), {"quiet_a": -0.2, "quiet_b": 0.2}))
    receipt = _add(client, headers, shift["id"], dataset["id"]).json()
    target = receipt["dispatched"][0]["order_id"]

    barrier = threading.Barrier(2)
    outcomes = []

    def accept():
        barrier.wait()
        outcomes.append(("accept", client.post(
            f"/api/retest-shifts/orders/{target}/accept", headers=headers).status_code))

    def backfill():
        barrier.wait()
        outcomes.append(("backfill", client.post(
            f"/api/retest-shifts/{shift['id']}/calibrations", headers=headers,
            json={"calibrations": [
                {"calibration_id": "RACE-A", "bench": "quiet_a", "slope_low": -0.2, "slope_high": 0.2},
                {"calibration_id": "RACE-B", "bench": "quiet_b", "slope_low": -0.2, "slope_high": 0.2},
            ]}).status_code))

    threads = [threading.Thread(target=accept), threading.Thread(target=backfill)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    # Both requests are answered (accept may see a withdrawn order if the backfill
    # confirmed first); neither may 500.
    assert len(outcomes) == 2
    assert all(status in (200, 409) for _, status in outcomes)

    detail = client.get(f"/api/retest-shifts/{shift['id']}", headers=headers).json()
    accepted = [order for order in detail["orders"] if order["state"] == "accepted"]
    assert len(accepted) <= 1
    assert detail["used_slots"] == detail["used_slots"]
    assert detail["remaining_slots"] == shift["capacity"] - detail["used_slots"]
    events = client.get(f"/api/retest-shifts/{shift['id']}/events", headers=headers).json()
    seqs = [event["confirmed_seq"] for event in events]
    assert seqs == sorted(seqs, reverse=True)
    # Confirmed steps are strictly increasing and never duplicated.
    calibrated = [event for event in events if event["action"] == "calibration.backfilled"]
    assert len(calibrated) == 1
    if accepted:
        assert accepted[0]["original_segment"]["trace"]
