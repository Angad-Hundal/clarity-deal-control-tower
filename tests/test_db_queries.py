"""Database adapters fail safe when extracted rules are absent or incomplete."""

from __future__ import annotations

import json
from datetime import date

from agent.config import settings
from db.connection import get_conn, init_db
from db.queries import load_deal_context


def _deal(conn):
    with conn:
        conn.execute("INSERT INTO issuers(issuer_id,name) VALUES ('I-X','Example Issuer')")
        conn.execute(
            "INSERT INTO deals(deal_id,issuer_id,buyer_name,buyer_type,seller_name,seller_type,share_class,shares,price_per_share,agreed_at,stage,stage_entered_at,stn_sent_at) VALUES ('D-X','I-X','Buyer Name','individual','Seller Name','individual','Common',100,10,'2026-11-01','ROFR_PENDING','2026-11-01','2026-11-01')"
        )


def _placeholder_rules():
    empty = {"value": None, "quote": None, "doc_id": None, "confidence": "low"}
    return {
        field: [] if field in {"blackout_windows", "conflicts_detected"} else ("Review required" if field == "precedence_notes" else empty)
        for field in (
            "rofr_exists", "rofr_period_days", "rofr_period_unit", "notice_deemed_received",
            "roll_forward_if_non_business_day", "deemed_waiver_on_expiry", "assignment_allowed",
            "assignment_extra_days", "closing_window_days", "closing_window_unit",
            "board_consent_required", "legal_opinion_required", "transfer_fee_usd",
            "exempt_transfers", "blackout_windows", "notice_address_email", "conflicts_detected",
            "precedence_notes",
        )
    }


def test_missing_rules_return_unknown_deadline_without_answer_key_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "missing.db"))
    init_db(reset=True)
    conn = get_conn()
    try:
        _deal(conn)
        ctx = load_deal_context(conn, "D-X", date(2026, 12, 1), rules_source="db")
        assert ctx.rofr_deadline is None
        assert ctx.rules.rules_status == "NEEDS_REVIEW"
    finally:
        conn.close()


def test_null_placeholder_rules_are_reviewable_and_do_not_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "placeholder.db"))
    init_db(reset=True)
    conn = get_conn()
    try:
        _deal(conn)
        with conn:
            conn.execute(
                "INSERT INTO issuer_rules(rules_id,issuer_id,version,rules_json,status,extracted_at) VALUES ('I-X-v1','I-X',1,?,'NEEDS_REVIEW','2026-11-29T00:00:00Z')",
                (json.dumps(_placeholder_rules()),),
            )
        ctx = load_deal_context(conn, "D-X", date(2026, 12, 1), rules_source="db")
        assert ctx.rofr_deadline is None
        assert ctx.closing_deadline is None
        assert ctx.rules.rules_status == "NEEDS_REVIEW"
    finally:
        conn.close()
