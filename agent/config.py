"""Environment settings and the frozen domain constants.

Later rounds read these names. They do not re-declare thresholds.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _parse_dotenv_value(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    comment_at = value.find(" #")
    if comment_at != -1:
        value = value[:comment_at].rstrip()
    return value


def _load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines from .env. Existing environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key:
            os.environ.setdefault(key, _parse_dotenv_value(value))


# API key and other secrets are read from .env (gitignored), not from source.
_load_dotenv(PROJECT_ROOT / ".env")


@dataclass
class Settings:
    anthropic_api_key: str
    claude_model: str
    llm_mode: str
    as_of_date: date
    default_fee_rate: float
    db_path: str
    random_seed: int

    @classmethod
    def from_env(cls) -> Settings:
        api_key = os.getenv("ANTHROPIC_API_KEY", "")
        requested_mode = os.getenv("LLM_MODE", "live" if api_key else "fixture")
        # Empty credentials always mean offline mode, including a copied .env
        # that still contains the old live default.
        llm_mode = "fixture" if not api_key and requested_mode == "live" else requested_mode
        return cls(
            anthropic_api_key=api_key,
            claude_model=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
            llm_mode=llm_mode,
            as_of_date=date.fromisoformat(os.getenv("AS_OF_DATE", "2026-12-01")),
            default_fee_rate=float(os.getenv("DEFAULT_FEE_RATE", "0.03")),
            db_path=os.getenv("DB_PATH", "./data/control_tower.db"),
            random_seed=int(os.getenv("RANDOM_SEED", "42")),
        )

    def __post_init__(self) -> None:
        if self.llm_mode not in {"live", "fixture"}:
            raise ValueError(
                f"LLM_MODE must be 'live' or 'fixture', got {self.llm_mode!r}"
            )
        if self.default_fee_rate < 0:
            raise ValueError("DEFAULT_FEE_RATE must be >= 0")


settings = Settings.from_env()


class InvalidTransition(Exception):
    """Raised when a deal moves to a stage that TRANSITIONS does not allow."""


# Main path, then the side terminals. Checklist code compares STAGE_INDEX:
# an item is overdue once the deal's index has reached its needed_by_stage.
STAGES: list[str] = [
    "AGREED",
    "STN_SENT",
    "ROFR_PENDING",
    "ROFR_WAIVED",
    "ROFR_EXPIRED_DEEMED_WAIVED",
    "STA_DRAFTED",
    "SIGNATURES_PENDING",
    "FUNDS_PENDING",
    "SETTLED",
    "ROFR_EXERCISED",
    "BLOCKED",
    "CANCELLED",
]

STAGE_INDEX: dict[str, int] = {stage: index for index, stage in enumerate(STAGES)}

# Any stage not listed as terminal can also move to CANCELLED.
TRANSITIONS: dict[str, set[str]] = {
    "AGREED": {"STN_SENT", "CANCELLED"},
    "STN_SENT": {"ROFR_PENDING", "CANCELLED"},
    "ROFR_PENDING": {
        "ROFR_WAIVED",
        "ROFR_EXPIRED_DEEMED_WAIVED",
        "ROFR_EXERCISED",
        "BLOCKED",
        "CANCELLED",
    },
    "ROFR_WAIVED": {"STA_DRAFTED", "CANCELLED"},
    "ROFR_EXPIRED_DEEMED_WAIVED": {"STA_DRAFTED", "CANCELLED"},
    "STA_DRAFTED": {"SIGNATURES_PENDING", "CANCELLED"},
    "SIGNATURES_PENDING": {"FUNDS_PENDING", "CANCELLED"},
    "FUNDS_PENDING": {"SETTLED", "CANCELLED"},
    "SETTLED": set(),
    "ROFR_EXERCISED": set(),
    "BLOCKED": set(),
    "CANCELLED": set(),
}

if set(TRANSITIONS) != set(STAGES):
    raise RuntimeError("TRANSITIONS must name every stage exactly once")

# Days in stage after which R05 fires. Terminal stages are omitted.
STAGE_STALL_DAYS: dict[str, int] = {
    "AGREED": 3,
    "STN_SENT": 3,
    "ROFR_PENDING": 20,
    "STA_DRAFTED": 5,
    "SIGNATURES_PENDING": 7,
    "FUNDS_PENDING": 5,
}

# US federal holidays. CA-BC can be added later without changing call sites.
HOLIDAY_COUNTRIES: list[str] = ["US"]

# applies_when tokens read by the checklist engine:
#   always | buyer_not_institutional | board_consent_required
#   seller_individual_community_property | legal_opinion_required
# needed_by_stage is the stage at which a still-missing item is overdue.
REQUIRED_ITEMS: list[dict] = [
    {"key": "buyer_kyc", "applies_when": "always", "needed_by_stage": "STN_SENT"},
    {"key": "seller_kyc", "applies_when": "always", "needed_by_stage": "STN_SENT"},
    {
        "key": "buyer_accreditation",
        "applies_when": "buyer_not_institutional",
        "needed_by_stage": "STN_SENT",
    },
    {
        "key": "buyer_tax_form",
        "applies_when": "always",
        "needed_by_stage": "SETTLED",
    },
    {
        "key": "seller_tax_form",
        "applies_when": "always",
        "needed_by_stage": "SETTLED",
    },
    {
        "key": "seller_holdings_verified",
        "applies_when": "always",
        "needed_by_stage": "STN_SENT",
    },
    {
        "key": "stn_signed_buyer",
        "applies_when": "always",
        "needed_by_stage": "STN_SENT",
    },
    {
        "key": "stn_signed_seller",
        "applies_when": "always",
        "needed_by_stage": "STN_SENT",
    },
    {
        "key": "board_consent",
        "applies_when": "board_consent_required",
        "needed_by_stage": "STA_DRAFTED",
    },
    {
        "key": "spousal_consent",
        "applies_when": "seller_individual_community_property",
        "needed_by_stage": "STA_DRAFTED",
    },
    {
        "key": "legal_opinion",
        "applies_when": "legal_opinion_required",
        "needed_by_stage": "STA_DRAFTED",
    },
    {
        "key": "sta_signed_buyer",
        "applies_when": "always",
        "needed_by_stage": "FUNDS_PENDING",
    },
    {
        "key": "sta_signed_seller",
        "applies_when": "always",
        "needed_by_stage": "FUNDS_PENDING",
    },
    {
        "key": "sta_signed_issuer",
        "applies_when": "always",
        "needed_by_stage": "FUNDS_PENDING",
    },
    {
        "key": "buyer_wire_received",
        "applies_when": "always",
        "needed_by_stage": "SETTLED",
    },
    {
        "key": "seller_wire_instructions",
        "applies_when": "always",
        "needed_by_stage": "SETTLED",
    },
]

# Day comparisons are inclusive (<=) except R06, which fires only after the
# stated number of business days (greater-than).
RISK_THRESHOLDS: dict = {
    "R01": {
        "bands": [
            {"max_days": 3, "severity": "CRITICAL", "weight": 40},
            {"max_days": 7, "severity": "HIGH", "weight": 25},
            {"max_days": 14, "severity": "MEDIUM", "weight": 10},
        ]
    },
    "R02": {"severity": "HIGH", "weight": 30},
    "R03": {
        "base_weight": 15,
        "per_item": 5,
        "weight_cap": 35,
        "near_deadline_days": 7,
        "near_deadline_bonus": 10,
        # Section 10.3 gives a weight formula and no single severity.
        # MEDIUM matches the base weight of other medium flags; the bonus
        # (a deadline inside a week) raises it to HIGH.
        "severity": "MEDIUM",
        "near_deadline_severity": "HIGH",
    },
    "R04": {
        "silent_days": 10,
        "silent_severity": "MEDIUM",
        "silent_weight": 20,
        "partial_days": 5,
        "partial_window_fraction": 0.5,
        "partial_severity": "MEDIUM",
        "partial_weight": 12,
    },
    "R05": {"severity": "MEDIUM", "weight": 15},
    "R06": {
        "category": "info_request",
        "unanswered_business_days": 2,
        "severity": "HIGH",
        "weight": 18,
    },
    "R07": {"severity": "HIGH", "weight": 25},
    "R08": {"lookahead_days": 7, "severity": "HIGH", "weight": 30},
    "R09": {
        "premium_medium": 0.15,
        "premium_high": 0.30,
        "history_count_min": 1,
        "medium_severity": "MEDIUM",
        "medium_weight": 15,
        "high_severity": "HIGH",
        "high_weight": 25,
    },
    "R10": {"outstanding_days": 5, "severity": "MEDIUM", "weight": 15},
    "R11": {
        "high_max_days": 5,
        "high_severity": "HIGH",
        "high_weight": 30,
        "medium_max_days": 10,
        "medium_severity": "MEDIUM",
        "medium_weight": 15,
    },
    "R12": {"severity": "CRITICAL", "weight": 35},
    "R13": {
        "severity": "LOW",
        "weight": 10,
        # Required deadline fields missing: same flag, severity overridden.
        "missing_required_severity": "HIGH",
    },
    "scoring": {
        "decay": [1.0, 0.8, 0.6, 0.4, 0.3, 0.2],
        "risk_weight": 0.65,
        "exposure_weight": 0.35,
        "tier_critical_min": 60.0,
        "tier_high_min": 40.0,
        "tier_medium_min": 20.0,
        "critical_flag_overrides_tier": True,
    },
}
