"""Required-document calculation and stage-aware overdue checks."""

from __future__ import annotations

from datetime import date

from agent.config import REQUIRED_ITEMS, STAGE_INDEX
from agent.models import RulesValues


def required_items(deal: dict, rules: RulesValues) -> list[dict]:
    result = []
    for configured in REQUIRED_ITEMS:
        condition = configured["applies_when"]
        applies = {
            "always": True,
            "buyer_not_institutional": deal.get("buyer_type") not in {"institutional", "fund"},
            "board_consent_required": rules.board_consent_required,
            "seller_individual_community_property": deal.get("seller_type") == "individual" and deal.get("seller_jurisdiction") in {"CA", "AZ", "ID", "LA", "NV", "NM", "TX", "WA", "WI"},
            "legal_opinion_required": rules.legal_opinion_required,
        }.get(condition, False)
        if applies:
            result.append(dict(configured))
    return result


def missing_items(deal: dict, checklist: list[dict], rules: RulesValues, as_of: date) -> list[str]:
    """Return only items still missing after the deal has reached their due stage."""
    stage = deal.get("stage")
    if stage not in STAGE_INDEX:
        raise ValueError(f"unknown deal stage: {stage!r}")
    present = {row["item_key"]: row for row in checklist}
    gaps = []
    current_index = STAGE_INDEX[stage]
    for requirement in required_items(deal, rules):
        if current_index < STAGE_INDEX[requirement["needed_by_stage"]]:
            continue
        row = present.get(requirement["key"])
        received_at = row.get("received_at") if row else None
        received_in_time = received_at is None or date.fromisoformat(str(received_at)[:10]) <= as_of
        if row is None or row.get("status") != "RECEIVED" or not received_in_time:
            gaps.append(requirement["key"])
    return gaps
