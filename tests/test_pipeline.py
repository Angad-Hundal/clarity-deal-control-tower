from __future__ import annotations

from datetime import date

from agent import pipeline
from agent.models import DealContext, Flag, RulesValues
from db.connection import get_conn, init_db


def _context(deal_id: str, as_of: date) -> DealContext:
    return DealContext(
        deal={"deal_id": deal_id, "issuer_id": "I-01", "buyer_name": "Jordan Lee", "buyer_type": "individual", "seller_name": "Morgan Chen", "seller_type": "individual", "share_class": "Common", "shares": 120, "price_per_share": 20.0, "deal_value": 2400.0, "stage": "ROFR_PENDING", "stage_entered_at": "2026-11-25", "stn_sent_at": "2026-11-25", "waiver_at": None, "owner": "Coordinator"},
        issuer={"issuer_id": "I-01", "name": "Aster Labs", "last_round_price": 18.0, "rofr_exercise_history_count": 0},
        rules=RulesValues(rofr_exists=True, rofr_period_days=30, rofr_period_unit="calendar", notice_deemed_received="same_day", roll_forward_if_non_business_day=True, deemed_waiver_on_expiry=False, assignment_allowed=False, assignment_extra_days=0, closing_window_days=30, closing_window_unit="calendar", board_consent_required=False, legal_opinion_required=False, rules_status="VERIFIED"),
        checklist=[], events=[], as_of=as_of, holidays=set(), rofr_deadline=date(2026, 12, 5), closing_deadline=None,
    )


def test_pipeline_is_idempotent_resolves_flags_and_isolates_deal_errors(tmp_path, monkeypatch):
    from agent.config import settings

    monkeypatch.setattr(settings, "db_path", str(tmp_path / "pipeline.db"))
    monkeypatch.setattr(settings, "llm_mode", "fixture")
    init_db(reset=True)
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO issuers(issuer_id,name) VALUES ('I-01','Aster Labs')")
        for deal_id in ("D-0001", "D-0002"):
            conn.execute("INSERT INTO deals(deal_id,issuer_id,buyer_name,buyer_type,seller_name,seller_type,share_class,shares,price_per_share,agreed_at,stage,stage_entered_at,stn_sent_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (deal_id,"I-01","Jordan Lee","individual","Morgan Chen","individual","Common",120,20.0,"2026-11-01","ROFR_PENDING","2026-11-25","2026-11-25"))
    conn.close()

    monkeypatch.setattr(pipeline, "_extract_stale_rules", lambda *_args: None)
    monkeypatch.setattr(pipeline, "_classify_pending", lambda *_args: None)
    monkeypatch.setattr(pipeline, "load_deal_context", lambda _conn, deal_id, as_of, rules_source="db": _context(deal_id, as_of))
    monkeypatch.setattr(pipeline, "evaluate_deal", lambda ctx: [Flag(deal_id=ctx.deal["deal_id"], rule_id="R01", severity="CRITICAL", weight=40, details={"days_remaining": 4, "deadline": "2026-12-05"})] if ctx.as_of <= date(2026, 12, 1) and ctx.deal["deal_id"] == "D-0001" else [])

    first = pipeline.run_pipeline(date(2026, 12, 1), "fixture")
    second = pipeline.run_pipeline(date(2026, 12, 1), "fixture")
    assert first["flags_raised"] == 1
    assert first["drafts_created"] == 1
    assert second["flags_raised"] == 0
    assert second["drafts_created"] == 0
    later = pipeline.run_pipeline(date(2026, 12, 6), "fixture")
    assert later["flags_resolved"] == 1
    assert len(later["deal_errors"]) == 0

    conn = get_conn()
    try:
        assert conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 1
        assert conn.execute("SELECT status FROM flags WHERE deal_id='D-0001' AND rule_id='R01'").fetchone()[0] == "RESOLVED"
        assert conn.execute("SELECT COUNT(*) FROM runs WHERE finished_at IS NOT NULL").fetchone()[0] == 3
    finally:
        conn.close()


def test_one_deal_failure_does_not_abort_others(tmp_path, monkeypatch):
    from agent.config import settings

    monkeypatch.setattr(settings, "db_path", str(tmp_path / "errors.db"))
    monkeypatch.setattr(settings, "llm_mode", "fixture")
    init_db(reset=True)
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO issuers(issuer_id,name) VALUES ('I-01','Aster Labs')")
        for deal_id in ("D-0001", "D-0002"):
            conn.execute("INSERT INTO deals(deal_id,issuer_id,buyer_name,buyer_type,seller_name,seller_type,share_class,shares,price_per_share,agreed_at,stage,stage_entered_at,stn_sent_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (deal_id,"I-01","Jordan Lee","individual","Morgan Chen","individual","Common",120,20.0,"2026-11-01","ROFR_PENDING","2026-11-25","2026-11-25"))
    conn.close()
    monkeypatch.setattr(pipeline, "_extract_stale_rules", lambda *_args: None)
    monkeypatch.setattr(pipeline, "_classify_pending", lambda *_args: None)

    def load(_conn, deal_id, as_of, rules_source="db"):
        if deal_id == "D-0002":
            raise ValueError("synthetic deal failure")
        return _context(deal_id, as_of)

    monkeypatch.setattr(pipeline, "load_deal_context", load)
    monkeypatch.setattr(pipeline, "evaluate_deal", lambda _ctx: [])
    stats = pipeline.run_pipeline(date(2026, 12, 1), "fixture")
    assert stats["deals_scanned"] == 1
    assert stats["deal_errors"][0]["deal_id"] == "D-0002"


def test_pipeline_scans_terminal_rofr_exercise_for_r12(tmp_path, monkeypatch):
    from agent.config import settings
    from agent.risk import evaluate_deal

    monkeypatch.setattr(settings, "db_path", str(tmp_path / "exercise.db"))
    monkeypatch.setattr(settings, "llm_mode", "fixture")
    init_db(reset=True)
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO issuers(issuer_id,name) VALUES ('I-01','Aster Labs')")
        conn.execute("INSERT INTO deals(deal_id,issuer_id,buyer_name,buyer_type,seller_name,seller_type,share_class,shares,price_per_share,agreed_at,stage,stage_entered_at) VALUES ('D-EX','I-01','Jordan Lee','individual','Morgan Chen','individual','Common',120,20.0,'2026-11-01','ROFR_EXERCISED','2026-11-30')")
    conn.close()
    monkeypatch.setattr(pipeline, "_extract_stale_rules", lambda *_args: None)
    monkeypatch.setattr(pipeline, "_classify_pending", lambda *_args: None)

    def load_exercise(_conn, deal_id, as_of, rules_source="db"):
        ctx = _context(deal_id, as_of)
        ctx.deal["stage"] = "ROFR_EXERCISED"
        ctx.events.append({"event_id": "E-EX", "occurred_at": "2026-11-30", "classification": {"category": "rofr_exercised", "confirmed": True}})
        return ctx

    monkeypatch.setattr(pipeline, "load_deal_context", load_exercise)
    monkeypatch.setattr(pipeline, "evaluate_deal", evaluate_deal)
    stats = pipeline.run_pipeline(date(2026, 12, 1), "fixture")
    assert stats["deals_scanned"] == 1
    conn = get_conn()
    try:
        assert conn.execute("SELECT severity FROM flags WHERE deal_id='D-EX' AND rule_id='R12'").fetchone()[0] == "CRITICAL"
    finally:
        conn.close()
