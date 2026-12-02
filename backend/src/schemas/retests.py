"""Request/response schemas for drift calibration and retest re-dispatch."""
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ShiftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    capacity: int = Field(ge=0, le=500)


class ShiftItem(BaseModel):
    id: UUID
    name: str
    capacity: int
    next_seq: int
    created_at: datetime


class CalibrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    calibration_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    bench: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    slope_low: float = Field(ge=-5.0, le=5.0)
    slope_high: float = Field(ge=-5.0, le=5.0)


class CalibrationBatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calibrations: list[CalibrationInput] = Field(min_length=1, max_length=200)


class CalibrationItem(BaseModel):
    calibration_id: str
    bench: str
    slope_low: float
    slope_high: float
    confirmed_seq: int
    created_at: datetime


class Segment(BaseModel):
    trace: str
    instrument: str
    bench: str
    start_s: int
    end_s: int
    peak_drop_pa_per_second: float
    observed_drop_pa: float


class CorrectionView(BaseModel):
    labels: list[str]
    slopes: dict[str, float]
    reference_rmse_ratio: float
    raw_reference_rmse_pa: float
    smoothed_reference_rmse_pa: float
    gate_passed: bool
    worst_segment: Segment | None
    overlap_seconds: int
    overlap_ok: bool


class AssessmentView(BaseModel):
    instrument: str
    benches: list[str]
    candidate_count: int
    candidates: list[CorrectionView]
    original_segment: Segment | None
    eligible: bool
    gate_set_ok: bool
    overlap_set_ok: bool
    severity_pa: float
    max_severity_pa: float
    blocked: str | None = None


class AddOrdersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: UUID


class BasisCorrection(BaseModel):
    labels: list[str]
    slopes: dict[str, float]
    reference_rmse_ratio: float
    gate_passed: bool


class Basis(BaseModel):
    threshold: float
    overlap_seconds: int
    slope_ranges: dict[str, list[float]]
    corrections: list[BasisCorrection]
    assessments: list[AssessmentView]


class OrderItem(BaseModel):
    order_id: UUID
    instrument: str
    state: str
    basis_version: int
    confirmed_seq: int
    segment: Segment | None = None
    original_segment: Segment
    basis: Basis | None = None
    prior_order_id: UUID | None = None
    events: list[Any] | None = None


class AcceptItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str | None = Field(None, max_length=600)


class AcceptReceipt(BaseModel):
    order_id: UUID
    instrument: str
    state: str
    confirmed_seq: int
    original_segment: Segment
    accepted_slot: int
    used_slots: int
    capacity: int


class AddOrdersReceipt(BaseModel):
    shift_id: UUID
    confirmed_seq: int
    used_slots: int
    remaining_slots: int
    capacity: int
    withdrawn: list[OrderItem]
    dispatched: list[OrderItem]
    blocked_gate: list[str]
    blocked_overlap: list[str]
    blocked_selection: list[str]
    deferred: list[str]


class BackfillReceipt(BaseModel):
    shift_id: UUID
    confirmed_seq: int
    used_slots: int
    remaining_slots: int
    capacity: int
    accepted: list[OrderItem]
    withdrawn: list[OrderItem]
    dispatched: list[OrderItem]
    blocked_gate: list[str]
    blocked_overlap: list[str]
    blocked_selection: list[str]
    deferred: list[str]


class ShiftDetail(ShiftItem):
    used_slots: int
    remaining_slots: int
    calibrations: list[CalibrationItem]
    orders: list[OrderItem]


class EventItem(BaseModel):
    id: int
    order_id: UUID | None
    action: str
    confirmed_seq: int
    details: dict[str, Any]
    created_at: datetime
