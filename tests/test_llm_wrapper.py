"""Cache, fixture, schema-retry, redaction, and rule conversion checks."""

from __future__ import annotations

import json
from types import SimpleNamespace

import anthropic
import pytest
from pydantic import BaseModel

from agent.config import PROJECT_ROOT, settings
from agent.extract import validate_extraction
from agent.llm import (
    FixtureMissing,
    _write_cache,
    cache_key_for,
    call_structured,
    redact,
)
from agent.models import Cited, IssuerRules, NeedsReview
from db.connection import init_db


class Payload(BaseModel):
    answer: int


@pytest.fixture
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "llm-cache.db"))
    init_db(reset=True)
    yield


def test_cache_hit_avoids_anthropic_api_call(isolated_cache, monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "live")
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    values = {"name": "payload", "system": "schema only", "user": "Fixture ID: cached-1", "model_cls": Payload, "prompt_version": "v1"}
    key, _ = cache_key_for(**values)
    _write_cache(key, {"answer": 42}, {"input_tokens": 10})
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: pytest.fail("API should not be called on cache hit"))
    result = call_structured(**values)
    assert result == Payload(answer=42)


def test_fixture_mode_raises_when_fixture_is_missing(isolated_cache, monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "fixture")
    with pytest.raises(FixtureMissing, match="no API call was made"):
        call_structured(name="missing_payload", system="system", user="Fixture ID: definitely-missing", model_cls=Payload, prompt_version="v1")


def test_invalid_structured_output_gets_one_validation_retry(isolated_cache, monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "live")
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        assert kwargs["temperature"] == 0
        assert kwargs["tool_choice"] == {"type": "tool", "name": "payload"}
        block = SimpleNamespace(type="tool_use", name="payload", input={"wrong": "schema"})
        return SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=3, output_tokens=2))

    fake = SimpleNamespace(messages=SimpleNamespace(create=create))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: fake)
    result = call_structured(name="payload", system="system", user="request", model_cls=Payload, prompt_version="v1")
    assert isinstance(result, NeedsReview)
    assert len(calls) == 2
    assert "validation_error" in calls[1]["messages"][0]["content"]


def test_redact_masks_email_phone_and_account_number():
    result = redact("Contact alex@example.test at (306) 555-1212; account 123456789012.")
    assert "alex@example.test" not in result
    assert "555-1212" not in result
    assert "123456789012" not in result
    assert "[REDACTED_EMAIL]" in result
    assert "[REDACTED_PHONE]" in result
    assert "[REDACTED_ACCOUNT]" in result


def test_issuer_rules_to_values_never_marks_extraction_verified():
    def cited(value, confidence="high"):
        return {"value": value, "quote": "source clause", "doc_id": "I-01-D1", "confidence": confidence}

    values = {
        "rofr_exists": cited(True), "rofr_period_days": cited(30), "rofr_period_unit": cited("calendar"),
        "notice_deemed_received": cited("same_day"), "roll_forward_if_non_business_day": cited(True),
        "deemed_waiver_on_expiry": cited(True), "assignment_allowed": cited(False), "assignment_extra_days": cited(0),
        "closing_window_days": cited(30), "closing_window_unit": cited("calendar"),
        "board_consent_required": cited(False), "legal_opinion_required": cited(False),
        "transfer_fee_usd": cited(None,"low"), "exempt_transfers": cited([]), "blackout_windows": [],
        "notice_address_email": cited(None,"low"), "conflicts_detected": [], "precedence_notes": "",
    }
    model = IssuerRules.model_validate(values)
    assert model.to_values().rules_status == "UNVERIFIED"
    values["rofr_period_days"] = cited(None,"low")
    assert IssuerRules.model_validate(values).to_values().rules_status == "NEEDS_REVIEW"


def test_extraction_rejects_bad_quotes_and_keeps_zero_day_closing_window():
    fixture = json.loads((PROJECT_ROOT / "data" / "fixtures" / "issuer_rules.json").read_text(encoding="utf-8"))["entries"]["I-01"]["response_json"]
    base = IssuerRules.model_validate(fixture)
    source_path = PROJECT_ROOT / "data" / "issuer_docs" / "I-01-D1.txt"
    documents = [{"doc_id": "I-01-D1", "text": source_path.read_text(encoding="utf-8")}]
    zero = base.model_copy(update={"closing_window_days": Cited(value=0, quote=base.closing_window_days.quote, doc_id="I-01-D1", confidence="high")})
    checked, _ = validate_extraction(zero, documents)
    assert checked.closing_window_days.value == 0
    assert "sanity_failed:closing_window_days" not in checked.conflicts_detected
    broken = base.model_copy(update={"rofr_period_days": Cited(value=30, quote="the Company has exactly 30 business days", doc_id="I-01-D1", confidence="high")})
    checked, status = validate_extraction(broken, documents)
    assert checked.rofr_period_days.value is None
    assert checked.rofr_period_days.confidence == "low"
    assert "citation_failed:rofr_period_days" in checked.conflicts_detected
    assert status == "NEEDS_REVIEW"
