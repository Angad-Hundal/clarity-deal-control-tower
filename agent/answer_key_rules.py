"""Round 3 oracle adapter: expected rule values and event labels from JSON."""

from __future__ import annotations

import json
from functools import cache, lru_cache

from agent.config import PROJECT_ROOT
from agent.models import RulesValues

ANSWER_KEY = PROJECT_ROOT / "data" / "answer_key"


@cache
def _expected_rules() -> dict[str, dict]:
    path = ANSWER_KEY / "expected_rules" / "all.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (ANSWER_KEY / "expected_rules").glob("I-*.json")}


@lru_cache(maxsize=1)
def _expected_classifications() -> dict[str, dict]:
    return json.loads((ANSWER_KEY / "expected_classifications.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _expected_flags() -> dict[str, dict]:
    return json.loads((ANSWER_KEY / "expected_flags.json").read_text(encoding="utf-8"))


def load_rules(issuer_id: str) -> RulesValues:
    try:
        raw = dict(_expected_rules()[issuer_id])
    except KeyError as exc:
        raise KeyError(f"No oracle rules for issuer {issuer_id}") from exc
    raw["rules_status"] = "NEEDS_REVIEW" if issuer_id == "I-09" or raw.get("conflicts_detected") else "VERIFIED"
    return RulesValues.model_validate(raw)


def load_classification(event_id: str) -> str | None:
    expected = _expected_classifications().get(event_id)
    if expected:
        return expected["expected_category"]
    # Scenario events are represented in the expected flag oracle rather than the email corpus.
    deal_id = event_id.rsplit("-EV-", 1)[0] if "-EV-" in event_id else ""
    planted = _expected_flags().get(deal_id, {}).get("expected_flags", [])
    if "R12" in planted:
        return "rofr_exercised"
    if "R06" in planted:
        return "info_request"
    return None
