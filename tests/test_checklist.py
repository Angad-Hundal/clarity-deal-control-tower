"""Stage-aware required-item calculations."""

from datetime import date

from agent.answer_key_rules import load_rules
from agent.checklist import missing_items, required_items


def test_requirements_include_conditional_items_only_when_applicable():
    deal={"buyer_type":"individual","seller_type":"individual","seller_jurisdiction":"TX"}
    rules=load_rules("I-02")
    keys={row["key"] for row in required_items(deal,rules)}
    assert "buyer_accreditation" in keys
    assert "board_consent" in keys
    assert "spousal_consent" in keys
    assert "legal_opinion" not in keys
    institutional={**deal,"buyer_type":"institutional"}
    assert "buyer_accreditation" not in {row["key"] for row in required_items(institutional,rules)}


def test_missing_only_reports_items_due_at_current_stage():
    deal={"buyer_type":"individual","seller_type":"individual","stage":"AGREED"}
    assert missing_items(deal,[],load_rules("I-02"),date(2026,12,1)) == []
    deal["stage"]="STN_SENT"
    gaps=missing_items(deal,[],load_rules("I-02"),date(2026,12,1))
    assert "buyer_kyc" in gaps and "buyer_accreditation" in gaps
    assert "buyer_tax_form" not in gaps and "board_consent" not in gaps


def test_received_and_not_applicable_rows_are_not_missing():
    deal={"buyer_type":"institutional","seller_type":"entity","stage":"SETTLED"}
    rows=[{"item_key":key,"status":"RECEIVED"} for key in ("buyer_kyc","seller_kyc","seller_holdings_verified","stn_signed_buyer","stn_signed_seller","buyer_tax_form","seller_tax_form","sta_signed_buyer","sta_signed_seller","sta_signed_issuer","buyer_wire_received","seller_wire_instructions")]
    assert missing_items(deal,rows,load_rules("I-01"),date(2026,12,1)) == []


def test_items_received_after_as_of_remain_missing_for_time_travel():
    deal={"buyer_type":"institutional","seller_type":"entity","stage":"STN_SENT"}
    rows=[{"item_key":"buyer_kyc","status":"RECEIVED","received_at":"2026-12-02"}]
    assert "buyer_kyc" in missing_items(deal,rows,load_rules("I-01"),date(2026,12,1))


def test_board_and_legal_opinion_requirements_follow_rules():
    deal={"buyer_type":"institutional","seller_type":"entity","stage":"STA_DRAFTED"}
    assert "board_consent" in missing_items(deal,[],load_rules("I-02"),date(2026,12,1))
    assert "legal_opinion" not in missing_items(deal,[],load_rules("I-02"),date(2026,12,1))
    assert "legal_opinion" in missing_items(deal,[],load_rules("I-03"),date(2026,12,1))
