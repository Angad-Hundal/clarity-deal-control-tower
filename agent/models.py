"""Typed, serialisable inputs and outputs for the deterministic rules engine."""

from __future__ import annotations

from datetime import date
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class RulesValues(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rofr_exists: bool
    rofr_period_days: int | None
    rofr_period_unit: Literal["calendar", "business"] | None
    notice_deemed_received: Literal["same_day", "next_business_day"] | None
    roll_forward_if_non_business_day: bool
    deemed_waiver_on_expiry: bool
    assignment_allowed: bool
    assignment_extra_days: int = 0
    closing_window_days: int | None
    closing_window_unit: Literal["calendar", "business"] | None
    board_consent_required: bool
    legal_opinion_required: bool
    blackout_windows: list[tuple[date, date]] = Field(default_factory=list)
    rules_status: Literal["VERIFIED", "UNVERIFIED", "NEEDS_REVIEW"]


class Flag(BaseModel):
    deal_id: str
    rule_id: str
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    weight: int
    details: dict


class DealContext(BaseModel):
    deal: dict
    issuer: dict
    rules: RulesValues
    checklist: list[dict]
    events: list[dict]
    as_of: date
    holidays: set[date]
    rofr_deadline: date | None
    closing_deadline: date | None


ValueT = TypeVar("ValueT")


class Cited(BaseModel, Generic[ValueT]):
    value: ValueT | None
    quote: str | None
    doc_id: str | None
    confidence: Literal["high", "medium", "low"]


class BlackoutWindow(BaseModel):
    start: date
    end: date
    quote: str
    doc_id: str


class IssuerRules(BaseModel):
    rofr_exists: Cited[bool]
    rofr_period_days: Cited[int]
    rofr_period_unit: Cited[Literal["calendar", "business"]]
    notice_deemed_received: Cited[Literal["same_day", "next_business_day"]]
    roll_forward_if_non_business_day: Cited[bool]
    deemed_waiver_on_expiry: Cited[bool]
    assignment_allowed: Cited[bool]
    assignment_extra_days: Cited[int]
    closing_window_days: Cited[int]
    closing_window_unit: Cited[Literal["calendar", "business"]]
    board_consent_required: Cited[bool]
    legal_opinion_required: Cited[bool]
    transfer_fee_usd: Cited[float]
    exempt_transfers: Cited[list[str]]
    blackout_windows: list[BlackoutWindow] = Field(default_factory=list)
    notice_address_email: Cited[str]
    conflicts_detected: list[str] = Field(default_factory=list)
    precedence_notes: str = ""

    def to_values(self) -> RulesValues:
        required = (
            self.rofr_exists,
            self.rofr_period_days,
            self.rofr_period_unit,
            self.notice_deemed_received,
        )
        needs_review = bool(self.conflicts_detected) or any(
            cited.value is None or cited.confidence == "low" for cited in required
        )
        status: Literal["VERIFIED", "UNVERIFIED", "NEEDS_REVIEW"] = (
            "NEEDS_REVIEW" if needs_review else "UNVERIFIED"
        )
        return RulesValues(
            rofr_exists=True if self.rofr_exists.value is None else self.rofr_exists.value,
            rofr_period_days=self.rofr_period_days.value,
            rofr_period_unit=self.rofr_period_unit.value,
            notice_deemed_received=self.notice_deemed_received.value,
            roll_forward_if_non_business_day=bool(self.roll_forward_if_non_business_day.value),
            deemed_waiver_on_expiry=bool(self.deemed_waiver_on_expiry.value),
            assignment_allowed=bool(self.assignment_allowed.value),
            assignment_extra_days=self.assignment_extra_days.value or 0,
            closing_window_days=self.closing_window_days.value,
            closing_window_unit=self.closing_window_unit.value,
            board_consent_required=bool(self.board_consent_required.value),
            legal_opinion_required=bool(self.legal_opinion_required.value),
            blackout_windows=[(window.start, window.end) for window in self.blackout_windows],
            rules_status=status,
        )


class EventClassification(BaseModel):
    category: Literal[
        "rofr_waived",
        "rofr_exercised",
        "rofr_extension_request",
        "info_request",
        "document_delivered",
        "signature_completed",
        "question",
        "out_of_office",
        "acknowledgement",
        "dispute_or_complaint",
        "other",
    ]
    confidence: Literal["high", "medium", "low"]
    evidence_quote: str
    requested_items: list[str] = Field(default_factory=list)
    mentioned_dates: list[str] = Field(default_factory=list)
    needs_human: bool
    injection_suspected: bool


class NeedsReview(BaseModel):
    reason: str
    raw_output: dict | None = None
