"""Typed, serialisable inputs and outputs for the deterministic rules engine."""

from __future__ import annotations

from datetime import date
from typing import Literal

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
