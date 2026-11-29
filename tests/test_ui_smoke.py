"""Streamlit smoke checks and human-review write-path tests."""

from __future__ import annotations

import json
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from agent.audit import verify_chain
from agent.config import PROJECT_ROOT, settings
from db.connection import get_conn, init_db

GOOD_BODY = """Hello,\n\nI am following up regarding transfer DEAL-001 for Aster Labs. The current record lists Jordan Lee as buyer and Morgan Chen as seller, with 120 shares and a deadline of 2026-12-10. Please review the outstanding transfer materials and let us know whether anything else is needed to continue the coordinator review. We can provide additional documents if requested.\n\nRegards,\nClarity Transaction Services"""
FACTS = {"deal_id": "DEAL-001", "issuer_name": "Aster Labs", "buyer_name": "Jordan Lee", "seller_name": "Morgan Chen", "deadline": "2026-12-10", "shares": 120, "fee_info_explicit": False}


@pytest.fixture
def seeded_ui_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", str(tmp_path / "ui.db"))
    monkeypatch.setattr(settings, "llm_mode", "fixture")
    init_db(reset=True)
    rules_fixture = json.loads((PROJECT_ROOT / "data/fixtures/issuer_rules.json").read_text())["entries"]["I-01"]["response_json"]
    source = PROJECT_ROOT / "data/issuer_docs/I-01-D1.txt"
    conn = get_conn()
    with conn:
        conn.execute("INSERT INTO issuers(issuer_id,name,last_round_price,rofr_exercise_history_count,contact_name,contact_email) VALUES ('I-01','Aster Labs',18,0,'Casey Coordinator','casey@aster.example')")
        conn.execute("INSERT INTO issuer_documents(doc_id,issuer_id,doc_type,effective_date,text_path,sha256) VALUES ('I-01-D1','I-01','rofr_agreement','2026-01-01','data/issuer_docs/I-01-D1.txt','fixture-hash')")
        conn.execute("INSERT INTO issuer_rules(rules_id,issuer_id,version,rules_json,status,extracted_at) VALUES ('I-01-v1','I-01',1,?,'UNVERIFIED','2026-11-28T10:00:00+00:00')", (json.dumps(rules_fixture),))
        conn.execute("INSERT INTO deals(deal_id,issuer_id,buyer_name,buyer_type,seller_name,seller_type,share_class,shares,price_per_share,agreed_at,stage,stage_entered_at,stn_sent_at,owner) VALUES ('DEAL-001','I-01','Jordan Lee','individual','Morgan Chen','individual','Common',120,20,'2026-11-01','ROFR_PENDING','2026-11-25','2026-11-25','Coordinator A')")
        conn.execute("INSERT INTO runs(run_id,as_of,started_at,finished_at,mode,stats_json) VALUES ('run-ui','2026-12-01','2026-11-28T10:00:00+00:00','2026-11-28T10:01:00+00:00','fixture','{}')")
        conn.execute("INSERT INTO deal_scores(deal_id,run_id,as_of,risk_score,exposure_score,priority_score,tier,explanation) VALUES ('DEAL-001','run-ui','2026-12-01',40,50,43.5,'HIGH','A transfer deadline needs review.')")
        conn.execute("INSERT INTO flags(deal_id,rule_id,severity,weight,details_json,status,first_seen,last_seen) VALUES ('DEAL-001','R01','HIGH',25,'{}','OPEN','2026-11-28','2026-11-28')")
        conn.execute("INSERT INTO events(event_id,deal_id,occurred_at,direction,channel,counterparty_role,subject,body,classification_json) VALUES ('E-0001','DEAL-001','2026-11-28','INBOUND','email','issuer','ROFR waiver','The issuer waives its right of first refusal.','{\"category\":\"rofr_waived\",\"needs_human\":false}')")
        conn.execute("INSERT INTO events(event_id,deal_id,occurred_at,direction,channel,counterparty_role,subject,body,classification_json) VALUES ('P-E-0001','DEAL-001','2026-11-28','INTERNAL','system','internal','Proposed transition','Awaiting review.','{\"proposed_transition\":\"ROFR_WAIVED\",\"source_event_id\":\"E-0001\",\"awaiting_confirmation\":true}')")
        conn.execute("INSERT INTO drafts(deal_id,related_flag_rule,recipient_role,subject,body,status,guardrail_report,created_at) VALUES ('DEAL-001','R01','issuer','Transfer follow-up for DEAL-001',?,'DRAFTED',?,'2026-11-28T10:00:00+00:00')", (GOOD_BODY, json.dumps({"facts": FACTS, "passed": True, "checks": []})))
        conn.execute("INSERT INTO drafts(deal_id,related_flag_rule,recipient_role,subject,body,status,guardrail_report,created_at) VALUES ('DEAL-001','R02','issuer','Transfer follow-up for DEAL-001','We guarantee this will close.','BLOCKED',?,'2026-11-28T10:01:00+00:00')", (json.dumps({"facts": FACTS, "passed": False, "checks": []}),))
    conn.close()
    return source


def test_each_round_six_page_loads_without_exception(seeded_ui_db):
    paths = [PROJECT_ROOT / "app.py", *sorted((PROJECT_ROOT / "pages").glob("[1-6]_*.py"))]
    for path in paths:
        result = AppTest.from_file(str(path)).run()
        assert not result.exception, f"{path.name}: {result.exception}"


def test_approval_updates_draft_and_audit_log(seeded_ui_db):
    app = AppTest.from_file(str(PROJECT_ROOT / "pages/3_Draft_Review.py")).run()
    button = next(item for item in app.get("button") if item.key == "approve_1")
    assert not button.disabled
    button.click().run()
    conn = get_conn()
    try:
        assert conn.execute("SELECT status FROM drafts WHERE draft_id=1").fetchone()[0] == "APPROVED"
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='DRAFT_APPROVED' AND entity_id='1'").fetchone()[0] == 1
        assert verify_chain(conn) == (True, None)
    finally:
        conn.close()


def test_draft_failing_guardrails_cannot_be_approved(seeded_ui_db):
    app = AppTest.from_file(str(PROJECT_ROOT / "pages/3_Draft_Review.py")).run()
    blocked_approve = next(item for item in app.get("button") if item.key == "approve_2")
    assert blocked_approve.disabled
    with pytest.raises(ValueError, match="guardrails failed"):
        from ui.queries_ui import decide_draft

        decide_draft(2, reviewer="Reviewer", action="approve")


def test_transition_requires_human_confirmation_and_updates_stage(seeded_ui_db):
    from ui.queries_ui import decide_transition

    decide_transition("P-E-0001", reviewer="Reviewer One", confirm=True)
    conn = get_conn()
    try:
        assert conn.execute("SELECT stage FROM deals WHERE deal_id='DEAL-001'").fetchone()[0] == "ROFR_WAIVED"
        assert conn.execute("SELECT waiver_at FROM deals WHERE deal_id='DEAL-001'").fetchone()[0] == "2026-11-28"
        classification = json.loads(conn.execute("SELECT classification_json FROM events WHERE event_id='E-0001'").fetchone()[0])
        assert classification["confirmed"] is True
        from db.queries import load_deal_context
        ctx = load_deal_context(conn, "DEAL-001", date(2026, 12, 1), rules_source="db")
        assert ctx.closing_deadline == date(2026, 12, 28)
        from agent.risk import evaluate_deal
        near_close = load_deal_context(conn, "DEAL-001", date(2026, 12, 24), rules_source="db")
        assert "R11" in {flag.rule_id for flag in evaluate_deal(near_close)}
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='TRANSITION_CONFIRMED'").fetchone()[0] == 1
        assert verify_chain(conn) == (True, None)
    finally:
        conn.close()


def test_issuer_rules_verify_action_is_audited(seeded_ui_db):
    app = AppTest.from_file(str(PROJECT_ROOT / "pages/4_Issuer_Rules.py")).run()
    button = next(item for item in app.get("button") if item.label == "Verify current rules")
    button.click().run()
    conn = get_conn()
    try:
        assert conn.execute("SELECT status FROM issuer_rules WHERE issuer_id='I-01' ORDER BY version DESC LIMIT 1").fetchone()[0] == "VERIFIED"
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='RULES_VERIFIED'").fetchone()[0] == 1
    finally:
        conn.close()
