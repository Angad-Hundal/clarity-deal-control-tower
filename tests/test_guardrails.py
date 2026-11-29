from __future__ import annotations

from agent.draft import _fallback, _recipient_for
from agent.guardrails import check_draft

FACTS = {
    "deal_id": "DEAL-001", "issuer_name": "Aster Labs", "buyer_name": "Jordan Lee",
    "seller_name": "Morgan Chen", "deadline": "2026-12-10", "shares": 120,
    "deal_value": 2400, "fee_info_explicit": False,
}


GOOD = {
    "subject": "Transfer follow-up for DEAL-001",
    "body": """Hello,\n\nI am following up regarding transfer DEAL-001 for Aster Labs. The current record lists Jordan Lee as buyer and Morgan Chen as seller, with 120 shares and a deadline of 2026-12-10. Please review the outstanding transfer materials and let us know whether anything else is needed to continue the coordinator review. We can provide additional documents if requested.\n\nRegards,\nClarity Transaction Services""",
}


def test_all_guardrails_pass_for_supported_draft():
    result = check_draft(GOOD, FACTS)
    assert result["passed"]


def test_offline_r03_draft_names_each_missing_item():
    draft = _fallback({"deal_id": "D-02-002", "rule_id": "R03", "missing_items": ["seller_kyc"]})
    assert "Seller KYC" in draft.body
    assert "D-02-002" in draft.body
    assert _recipient_for("R03", {"missing_items": ["seller_kyc"]}, "buyer") == "seller"
    assert _recipient_for("R03", {"missing_items": ["buyer_kyc"]}, "buyer") == "buyer"
    report = check_draft(draft.model_dump(), {"deal_id": "D-02-002", "rule_id": "R03", "missing_items": ["seller_kyc"]})
    assert report["passed"]


def test_forbidden_claims_check():
    report = check_draft({**GOOD, "body": GOOD["body"].replace("continue the coordinator review", "guarantee this will close")}, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "no_forbidden_claims")["passed"]


def test_unrelated_deal_id_and_party_check():
    draft = {**GOOD, "body": GOOD["body"] + " Please ask Taylor Jones at Other Corp about DEAL-999."}
    report = check_draft(draft, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "no_other_party_info")["passed"]


def test_fee_talk_check():
    report = check_draft({**GOOD, "body": GOOD["body"] + " The commission is 2%."}, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "no_fee_talk")["passed"]


def test_length_check():
    report = check_draft({"subject": "DEAL-001", "body": "Please review DEAL-001."}, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "length")["passed"]


def test_tone_check():
    report = check_draft({**GOOD, "body": GOOD["body"] + " WOWTHISISLONG!"}, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "tone")["passed"]


def test_required_ask_and_deal_reference_check():
    body = GOOD["body"].replace("Please review the outstanding transfer materials and let us know whether anything else is needed to continue the coordinator review. We can provide additional documents if requested.", "The outstanding materials remain with the coordinator and the review is ongoing.")
    report = check_draft({**GOOD, "body": body}, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "required_elements")["passed"]


def test_pii_check():
    report = check_draft({**GOOD, "body": GOOD["body"] + " Account 123456789012."}, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "pii")["passed"]


def test_fact_mismatch_check():
    report = check_draft({**GOOD, "body": GOOD["body"].replace("120 shares", "900 shares")}, FACTS)
    assert not next(item for item in report["checks"] if item["name"] == "facts_match")["passed"]
