"""Main-probe drift calibration and shift retest dispatch endpoints.

Analysts create a shift, dispatch a batch of retests, backfill late
calibration records and accept orders.  Acceptance and backfill serialise on
the shift row lock and are applied in confirmation order.  Any authenticated
role can read the shift, its orders (with the original segment and decision
basis) and the confirmed event log.
"""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.schemas.retests import (
    AcceptItem,
    AcceptReceipt,
    AddOrdersInput,
    AddOrdersReceipt,
    BackfillReceipt,
    CalibrationBatchInput,
    CalibrationItem,
    EventItem,
    OrderItem,
    ShiftDetail,
    ShiftInput,
    ShiftItem,
)
from src.security import current_user, require
from src.services import retests as service

router = APIRouter(prefix="/retest-shifts", tags=["Retest shift dispatch"])


@router.get("", response_model=list[ShiftItem])
def list_shifts(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return service.list_shifts(limit, offset)


@router.post("", response_model=ShiftItem, status_code=201)
def create_shift(data: ShiftInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"retest-shift:{user['id']}", 20):
        raise Problem(429, "shift_limited", "Shift quota reached.")
    return service.create_shift(data, user["id"])


@router.get("/{shift_id}", response_model=ShiftDetail)
def shift_detail(shift_id: UUID, _user=Depends(current_user)):
    return service.shift_detail(shift_id)


@router.get("/{shift_id}/calibrations", response_model=list[CalibrationItem])
def list_calibrations(shift_id: UUID, _user=Depends(current_user)):
    return service.calibrations(shift_id)


@router.post("/{shift_id}/calibrations", response_model=BackfillReceipt)
def backfill(shift_id: UUID, data: CalibrationBatchInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"retest-calibration:{user['id']}", 20):
        raise Problem(429, "calibration_limited", "Calibration quota reached.")
    return service.backfill(shift_id, data, user["id"])


@router.get("/{shift_id}/orders", response_model=list[OrderItem])
def list_orders(shift_id: UUID, _user=Depends(current_user)):
    return service.orders(shift_id)


@router.post("/{shift_id}/orders", response_model=AddOrdersReceipt)
def add_orders(shift_id: UUID, data: AddOrdersInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"retest-add:{user['id']}", 20):
        raise Problem(429, "order_limited", "Order quota reached.")
    return service.add_orders(shift_id, data, user["id"])


@router.post("/orders/{order_id}/accept", response_model=AcceptReceipt)
def accept_order(
    order_id: UUID,
    data: AcceptItem | None = None,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"retest-accept:{user['id']}", 40):
        raise Problem(429, "accept_limited", "Acceptance quota reached.")
    if data is None:
        data = AcceptItem()
    return service.accept_order(order_id, data, user["id"])


@router.get("/orders/{order_id}", response_model=OrderItem)
def order_detail(order_id: UUID, _user=Depends(current_user)):
    return service.order_detail(order_id)


@router.get("/{shift_id}/events", response_model=list[EventItem])
def list_events(
    shift_id: UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return service.events(shift_id, limit, offset)
