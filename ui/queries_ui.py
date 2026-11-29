"""Streamlit data queries and audited human-review mutations."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from agent.audit import append_audit, verify_chain
from agent.checklist import required_items
from agent.config import PROJECT_ROOT, TRANSITIONS
from agent.guardrails import check_draft
from agent.models import IssuerRules
from db.connection import get_conn, init_db
from db.queries import load_deal_context


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _actor(name: str) -> str:
    return f"user:{name.strip()}" if name.strip() else "user:reviewer"


def _reviewer_name(name: str) -> str:
    return name.strip() or "reviewer"


def get_run_history(limit: int = 10) -> list[dict]:
    init_db(reset=False)
    conn = get_conn()
    try:
        return [dict(row) for row in conn.execute("SELECT run_id,as_of,started_at,finished_at,mode,stats_json FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()]
    finally:
        conn.close()


def get_attention_rows(as_of: date) -> list[dict]:
    init_db(reset=False)
    conn = get_conn()
    try:
        latest = conn.execute("SELECT run_id FROM runs WHERE finished_at IS NOT NULL ORDER BY started_at DESC LIMIT 1").fetchone()
        run_id = latest["run_id"] if latest else None
        rows = conn.execute("SELECT d.deal_id,d.issuer_id,i.name AS issuer_name,d.buyer_name,d.seller_name,d.shares,d.price_per_share,d.deal_value,d.stage,d.owner FROM deals d JOIN issuers i USING(issuer_id) WHERE d.stage NOT IN ('SETTLED','CANCELLED') ORDER BY d.deal_id").fetchall()
        result = []
        for raw in rows:
            deal = dict(raw)
            score = conn.execute("SELECT risk_score,exposure_score,priority_score,tier,explanation FROM deal_scores WHERE deal_id=? AND run_id=?", (deal["deal_id"], run_id)).fetchone() if run_id else None
            deal["flags"] = [dict(flag) for flag in conn.execute("SELECT rule_id,severity,weight,details_json,status FROM flags WHERE deal_id=? AND status='OPEN' ORDER BY weight DESC,rule_id", (deal["deal_id"],)).fetchall()]
            try:
                ctx = load_deal_context(conn, deal["deal_id"], as_of, rules_source="db")
                deadline = ctx.rofr_deadline.isoformat() if ctx.rofr_deadline else None
                provisional = ctx.rules.rules_status != "VERIFIED"
                deal["rules_status"] = ctx.rules.rules_status
                deal["rules_review_details"] = [
                    name for name in ("rofr_period_days", "rofr_period_unit", "notice_deemed_received")
                    if getattr(ctx.rules, name) is None
                ]
            except (KeyError, ValueError):
                deadline, provisional = None, True
                deal["rules_status"] = "NEEDS_REVIEW"
                deal["rules_review_details"] = ["issuer rule set unavailable or invalid"]
            deal.update(dict(score) if score else {"risk_score": 0.0, "exposure_score": 0.0, "priority_score": 0.0, "tier": "LOW", "explanation": "No pipeline result yet."})
            deal["top_flag"] = deal["flags"][0]["rule_id"] if deal["flags"] else "—"
            deal["deadline"] = deadline
            deal["days_to_deadline"] = (date.fromisoformat(deadline) - as_of).days if deadline else None
            deal["provisional"] = provisional
            result.append(deal)
        result.sort(key=lambda item: (-float(item.get("priority_score") or 0), item.get("days_to_deadline") if item.get("days_to_deadline") is not None else 9999, -float(item.get("deal_value") or 0), item["deal_id"]))
        return result
    finally:
        conn.close()


def get_deal_detail(deal_id: str, as_of: date) -> dict | None:
    init_db(reset=False)
    conn = get_conn()
    try:
        ctx = load_deal_context(conn, deal_id, as_of, rules_source="db")
        deal, issuer = dict(ctx.deal), dict(ctx.issuer)
        requirements = {row["key"]: row["needed_by_stage"] for row in required_items(deal, ctx.rules)}
        checklist = [dict(row, needed_by=requirements.get(row["item_key"], "—")) for row in ctx.checklist]
        flags = [dict(row) for row in conn.execute("SELECT rule_id,severity,weight,details_json,status,first_seen,last_seen FROM flags WHERE deal_id=? AND status IN ('OPEN','SNOOZED') ORDER BY weight DESC,rule_id", (deal_id,)).fetchall()]
        events = [dict(row) for row in conn.execute("SELECT * FROM events WHERE deal_id=? ORDER BY occurred_at,event_id", (deal_id,)).fetchall()]
        for event in events:
            event["classification"] = json.loads(event["classification_json"]) if event.get("classification_json") else None
        current_rules = conn.execute("SELECT rules_id,version,rules_json,status,extracted_at,verified_by,verified_at FROM issuer_rules WHERE issuer_id=? ORDER BY version DESC LIMIT 1", (issuer["issuer_id"],)).fetchone()
        drafts = [dict(row) for row in conn.execute("SELECT draft_id,related_flag_rule,recipient_role,subject,status FROM drafts WHERE deal_id=? ORDER BY created_at DESC", (deal_id,)).fetchall()]
        return {"deal": deal, "issuer": issuer, "rules": ctx.rules.model_dump(mode="json"), "deadline": ctx.rofr_deadline.isoformat() if ctx.rofr_deadline else None, "closing_deadline": ctx.closing_deadline.isoformat() if ctx.closing_deadline else None, "provisional": ctx.rules.rules_status != "VERIFIED", "checklist": checklist, "flags": flags, "events": events, "pending": _pending_transitions(conn, deal_id), "drafts": drafts, "latest_rules": dict(current_rules) if current_rules else None}
    finally:
        conn.close()


def _pending_transitions(conn, deal_id: str | None = None) -> list[dict]:
    where, params = ("AND deal_id=?", (deal_id,)) if deal_id else ("", ())
    rows = conn.execute(f"SELECT * FROM events WHERE direction='INTERNAL' AND event_id LIKE 'P-%' {where} ORDER BY occurred_at DESC", params).fetchall()
    pending = []
    for row in rows:
        item = dict(row)
        meta = json.loads(item.get("classification_json") or "{}")
        if meta.get("awaiting_confirmation"):
            item["proposal"] = meta
            pending.append(item)
    return pending


def get_pending_transitions() -> list[dict]:
    conn = get_conn()
    try:
        return _pending_transitions(conn)
    finally:
        conn.close()


def _mark_source_confirmation(conn, source_event_id: str, reviewer: str) -> None:
    source = conn.execute("SELECT classification_json FROM events WHERE event_id=?", (source_event_id,)).fetchone()
    if source and source["classification_json"]:
        classification = json.loads(source["classification_json"])
        classification.update({"confirmed": True, "confirmed_by": reviewer, "confirmed_at": _now()})
        conn.execute("UPDATE events SET classification_json=? WHERE event_id=?", (json.dumps(classification, sort_keys=True), source_event_id))


def decide_transition(proposal_event_id: str, *, reviewer: str, confirm: bool) -> None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM events WHERE event_id=? AND direction='INTERNAL'", (proposal_event_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown transition proposal {proposal_event_id}")
        proposal = json.loads(row["classification_json"] or "{}")
        if not proposal.get("awaiting_confirmation"):
            raise ValueError("This transition proposal is no longer pending")
        deal = conn.execute("SELECT stage FROM deals WHERE deal_id=?", (row["deal_id"],)).fetchone()
        target = proposal.get("proposed_transition")
        if confirm and target not in TRANSITIONS.get(deal["stage"], set()):
            raise ValueError(f"Transition {deal['stage']} → {target} is not allowed")
        now = _now()
        reviewer_name = _reviewer_name(reviewer)
        with conn:
            proposal.update({"awaiting_confirmation": False, "confirmed": confirm, "dismissed": not confirm, "reviewed_by": reviewer_name, "reviewed_at": now})
            conn.execute("UPDATE events SET classification_json=? WHERE event_id=?", (json.dumps(proposal, sort_keys=True), proposal_event_id))
            if confirm:
                waiver_at = None
                if target in {"ROFR_WAIVED", "ROFR_EXPIRED_DEEMED_WAIVED"}:
                    source = conn.execute("SELECT occurred_at FROM events WHERE event_id=?", (proposal.get("source_event_id"),)).fetchone()
                    waiver_at = (source["occurred_at"] if source else None) or now
                    waiver_at = str(waiver_at)[:10]
                conn.execute(
                    "UPDATE deals SET stage=?,stage_entered_at=?,waiver_at=COALESCE(?,waiver_at) WHERE deal_id=?",
                    (target, now, waiver_at, row["deal_id"]),
                )
                _mark_source_confirmation(conn, proposal["source_event_id"], reviewer_name)
            action = "TRANSITION_CONFIRMED" if confirm else "TRANSITION_DISMISSED"
            append_audit(conn, _actor(reviewer), action, "deal", row["deal_id"], {"proposal_event_id": proposal_event_id, "source_event_id": proposal.get("source_event_id"), "from_stage": deal["stage"], "target_stage": target, "confirmed": confirm})
    finally:
        conn.close()


def get_draft_queue(statuses: list[str] | None = None, deal_id: str | None = None) -> list[dict]:
    init_db(reset=False)
    clauses, params = [], []
    if statuses:
        clauses.append(f"d.status IN ({','.join('?' for _ in statuses)})")
        params.extend(statuses)
    if deal_id:
        clauses.append("d.deal_id=?")
        params.append(deal_id)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    conn = get_conn()
    try:
        return [dict(row) for row in conn.execute(f"SELECT d.*,x.issuer_id,x.buyer_name,x.seller_name,x.stage FROM drafts d JOIN deals x USING(deal_id) {where} ORDER BY d.created_at DESC", params).fetchall()]
    finally:
        conn.close()


def _facts_and_report(row: dict) -> tuple[dict, dict]:
    report = json.loads(row["guardrail_report"] or "{}")
    return report.get("facts", {}), report


def decide_draft(draft_id: int, *, reviewer: str, action: str, edited_body: str | None = None, reason: str | None = None) -> dict:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown draft {draft_id}")
        facts, _ = _facts_and_report(dict(row))
        status, now = row["status"], _now()
        with conn:
            if action in {"approve", "edit_approve"}:
                if status not in {"DRAFTED", "BLOCKED"}:
                    raise ValueError(f"Cannot approve a draft in {status} status")
                body = edited_body if action == "edit_approve" else row["body"]
                report = check_draft({"subject": row["subject"], "body": body}, facts)
                if not report["passed"]:
                    raise ValueError("Draft guardrails failed; it cannot be approved")
                if action == "edit_approve":
                    conn.execute("UPDATE drafts SET edited_body=?,status='EDITED_APPROVED',decided_by=?,decided_at=?,guardrail_report=? WHERE draft_id=?", (body, _reviewer_name(reviewer), now, json.dumps({"facts": facts, **report}, sort_keys=True), draft_id))
                    append_audit(conn, _actor(reviewer), "DRAFT_EDITED", "draft", str(draft_id), {"deal_id": row["deal_id"], "guardrail_report": report})
                    new_status = "EDITED_APPROVED"
                else:
                    conn.execute("UPDATE drafts SET status='APPROVED',decided_by=?,decided_at=? WHERE draft_id=?", (_reviewer_name(reviewer), now, draft_id))
                    new_status = "APPROVED"
                append_audit(conn, _actor(reviewer), "DRAFT_APPROVED", "draft", str(draft_id), {"deal_id": row["deal_id"], "edited": action == "edit_approve"})
                return {"status": new_status, "report": report}
            if action == "reject":
                if status not in {"DRAFTED", "BLOCKED"}:
                    raise ValueError(f"Cannot reject a draft in {status} status")
                if not reason or not reason.strip():
                    raise ValueError("A rejection reason is required")
                conn.execute("UPDATE drafts SET status='REJECTED',decided_by=?,decided_at=?,reject_reason=? WHERE draft_id=?", (_reviewer_name(reviewer), now, reason.strip(), draft_id))
                append_audit(conn, _actor(reviewer), "DRAFT_REJECTED", "draft", str(draft_id), {"deal_id": row["deal_id"], "reason": reason.strip()})
                return {"status": "REJECTED"}
            if action == "export":
                if status not in {"APPROVED", "EDITED_APPROVED"}:
                    raise ValueError("Approve the draft before exporting it")
                conn.execute("UPDATE drafts SET status='EXPORTED',decided_by=?,decided_at=? WHERE draft_id=?", (_reviewer_name(reviewer), now, draft_id))
                append_audit(conn, _actor(reviewer), "DRAFT_EXPORTED", "draft", str(draft_id), {"deal_id": row["deal_id"]})
                return {"status": "EXPORTED"}
            raise ValueError(f"Unknown draft action {action!r}")
    finally:
        conn.close()


def make_eml(draft_id: int) -> bytes:
    row = next((item for item in get_draft_queue() if item["draft_id"] == draft_id), None)
    if row is None:
        raise KeyError(f"Unknown draft {draft_id}")
    facts, _ = _facts_and_report(row)
    message = EmailMessage()
    message["Subject"] = row["subject"]
    message["To"] = facts.get("recipient_email") or row["recipient_role"]
    message["X-Deal-ID"] = row["deal_id"]
    message.set_content(row.get("edited_body") or row["body"])
    return message.as_bytes()


def get_issuers() -> list[dict]:
    conn = get_conn()
    try:
        return [dict(row) for row in conn.execute("SELECT issuer_id,name FROM issuers ORDER BY name").fetchall()]
    finally:
        conn.close()


def get_issuer_rule_versions(issuer_id: str) -> list[dict]:
    conn = get_conn()
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM issuer_rules WHERE issuer_id=? ORDER BY version DESC", (issuer_id,)).fetchall()]
    finally:
        conn.close()


def save_issuer_rules(issuer_id: str, values: IssuerRules, *, reviewer: str, old_values: dict) -> int:
    conn = get_conn()
    try:
        version = conn.execute("SELECT COALESCE(MAX(version),0)+1 FROM issuer_rules WHERE issuer_id=?", (issuer_id,)).fetchone()[0]
        rules_id, now = f"{issuer_id}-v{version}", _now()
        encoded = json.dumps(values.model_dump(mode="json"), sort_keys=True)
        with conn:
            conn.execute("INSERT INTO issuer_rules(rules_id,issuer_id,version,rules_json,status,extracted_at) VALUES (?,?,?,?,'NEEDS_REVIEW',?)", (rules_id, issuer_id, version, encoded, now))
            append_audit(conn, _actor(reviewer), "RULES_EDITED", "issuer", issuer_id, {"version": version, "old": old_values, "new": values.model_dump(mode="json")})
        return version
    finally:
        conn.close()


def verify_issuer_rules(issuer_id: str, *, reviewer: str) -> None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM issuer_rules WHERE issuer_id=? ORDER BY version DESC LIMIT 1", (issuer_id,)).fetchone()
        if row is None:
            raise KeyError(f"No extracted rules for {issuer_id}")
        rules = IssuerRules.model_validate_json(row["rules_json"])
        if rules.conflicts_detected:
            raise ValueError("Resolve all detected conflicts before verifying rules")
        required = (rules.rofr_exists, rules.rofr_period_days, rules.rofr_period_unit, rules.notice_deemed_received)
        if any(item.value is None for item in required):
            raise ValueError("Fill all required ROFR fields before verifying rules")
        if not 1 <= rules.rofr_period_days.value <= 180:
            raise ValueError("ROFR period must be between 1 and 180 days")
        if rules.closing_window_days.value is not None and not 0 <= rules.closing_window_days.value <= 180:
            raise ValueError("Closing window must be between 0 and 180 days")
        now = _now()
        with conn:
            conn.execute("UPDATE issuer_rules SET status='VERIFIED',verified_by=?,verified_at=? WHERE rules_id=?", (_reviewer_name(reviewer), now, row["rules_id"]))
            append_audit(conn, _actor(reviewer), "RULES_VERIFIED", "issuer", issuer_id, {"rules_id": row["rules_id"], "version": row["version"]})
    finally:
        conn.close()


def get_source_text(doc_id: str) -> str:
    conn = get_conn()
    try:
        row = conn.execute("SELECT text_path FROM issuer_documents WHERE doc_id=?", (doc_id,)).fetchone()
        if not row:
            return ""
        path = Path(row["text_path"])
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.read_text(encoding="utf-8") if path.exists() else "Source document unavailable."
    finally:
        conn.close()


def get_audit_rows(filters: dict[str, str] | None = None) -> tuple[list[dict], tuple[bool, int | None]]:
    conn = get_conn()
    try:
        clauses, params = [], []
        for key in ("actor", "action", "entity_type", "entity_id"):
            value = (filters or {}).get(key, "").strip()
            if value:
                clauses.append(f"{key} LIKE ?")
                params.append(f"%{value}%")
        for key, operator in (("from_date", ">="), ("to_date", "<")):
            value = (filters or {}).get(key, "").strip()
            if value:
                bound = value if key == "from_date" else (date.fromisoformat(value) + timedelta(days=1)).isoformat()
                clauses.append(f"ts {operator} ?")
                params.append(bound + "T00:00:00")
        query = "SELECT * FROM audit_log" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY seq DESC LIMIT 2000"
        return [dict(row) for row in conn.execute(query, params).fetchall()], verify_chain(conn)
    finally:
        conn.close()


def audit_csv(rows: list[dict]) -> bytes:
    output = io.StringIO()
    fields = ["seq", "ts", "actor", "action", "entity_type", "entity_id", "payload_json", "prev_hash", "hash"]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()
