"""Guarded follow-up draft generation. Drafts are never sent automatically."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from pydantic import BaseModel

from agent.guardrails import check_draft
from agent.llm import FixtureMissing, NeedsReview, call_structured


class DraftOutput(BaseModel):
    subject: str
    body: str


DRAFT_PROMPT_VERSION = "follow-up-draft-v1"
DRAFT_SYSTEM = """Write a short, professional email from Clarity Transaction Services. Use only the structured facts provided. Do not speculate about outcomes. Do not predict ROFR exercise, give price opinions or investment advice, promise a closing date, mention fees or commissions, describe other clients' deals, or include non-public information about other parties. End with a clear specific request and a deadline only if provided. Return subject and body using the provided schema."""

TRIGGERS = {
    "R01": ("issuer", "Polite status check on the ROFR response"),
    "R02": ("issuer", "Polite status check on the ROFR response"),
    "R03": ("buyer", "Request missing transfer items"),
    "R04": ("issuer", "Polite status check on the ROFR response"),
    "R06": ("issuer", "Proposed reply to outstanding question"),
    "R10": ("buyer", "Reminder about the outstanding signature"),
    "R11": ("buyer", "Reminder about the closing window"),
    "R12": ("buyer", "Internal review notice about ROFR exercise"),
    "R07": ("internal", "Coordinator note about data discrepancy"),
}


def _item_label(item: str) -> str:
    labels = {"kyc": "KYC", "stn": "STN", "sta": "STA", "id": "ID"}
    return " ".join(labels.get(part, part.title()) for part in str(item).split("_"))


def _recipient_for(rule_id: str, facts: dict, default: str) -> str:
    if rule_id != "R03":
        return default
    roles = {str(item).split("_", 1)[0] for item in facts.get("missing_items", [])}
    return "seller" if roles == {"seller"} else "buyer" if roles == {"buyer"} else "internal"


def _fallback(facts: dict) -> DraftOutput:
    deal = str(facts["deal_id"])
    purpose = facts.get("purpose", "review the current transfer status")
    deadline = facts.get("deadline")
    missing = facts.get("missing_items") or []
    if facts.get("rule_id") == "R03" and missing:
        item_labels = ", ".join(_item_label(item) for item in missing)
        request = f"Please provide the following outstanding transfer items for {deal}: {item_labels}"
    else:
        request = f"Please review {purpose} for {deal}"
    if deadline:
        request += f" by {deadline}"
    request += "."
    body = (
        f"Hello,\n\nI am following up regarding transfer {deal}. "
        f"{request} Please let us know if you need any additional information.\n\n"
        "We are tracking the transfer and will update our file after we hear from you. "
        "Regards,\nClarity Transaction Services"
    )
    return DraftOutput(subject=f"Follow-up: {deal}", body=body)


def generate_draft(facts: dict) -> tuple[DraftOutput, dict]:
    user = f"Fixture ID: {facts.get('deal_id','deal')}_{facts.get('rule_id','R00')}_{facts.get('recipient_role','internal')}\nFacts JSON:\n{json.dumps(facts, sort_keys=True, default=str)}"
    try:
        result = call_structured(name="follow_up_draft", system=DRAFT_SYSTEM, user=user, model_cls=DraftOutput, prompt_version=DRAFT_PROMPT_VERSION)
    except (FixtureMissing, RuntimeError):
        result = _fallback(facts)
    if isinstance(result, NeedsReview):
        result = _fallback(facts)
    report = check_draft(result.model_dump(), facts)
    return result, report


def draft_record(conn, facts: dict, *, actor: str = "agent") -> dict | None:
    recipient, purpose = TRIGGERS.get(facts["rule_id"], (None, None))
    if recipient is None:
        return None
    recipient = _recipient_for(facts["rule_id"], facts, recipient)
    facts = {**facts, "recipient_role": recipient, "purpose": purpose}
    existing = conn.execute(
        "SELECT draft_id,status FROM drafts WHERE deal_id=? AND related_flag_rule=? AND recipient_role=? AND status IN ('DRAFTED','BLOCKED') ORDER BY draft_id DESC LIMIT 1",
        (facts["deal_id"], facts["rule_id"], recipient),
    ).fetchone()
    if existing:
        return {"draft_id": existing["draft_id"], "status": existing["status"], "created": False}
    draft, report = generate_draft(facts)
    status = "DRAFTED" if report["passed"] else "BLOCKED"
    with conn:
        cursor = conn.execute(
            "INSERT INTO drafts(deal_id,related_flag_rule,recipient_role,subject,body,status,guardrail_report,created_at) VALUES (?,?,?,?,?,?,?,?)",
            (facts["deal_id"], facts["rule_id"], recipient, draft.subject, draft.body, status, json.dumps({"facts": facts, **report}, sort_keys=True), datetime.now(UTC).isoformat()),
        )
        draft_id = cursor.lastrowid
        from agent.audit import append_audit
        append_audit(conn, actor, "DRAFT_CREATED", "draft", str(draft_id), {"deal_id": facts["deal_id"], "rule_id": facts["rule_id"], "recipient_role": recipient})
        if status == "BLOCKED":
            append_audit(conn, actor, "DRAFT_BLOCKED", "draft", str(draft_id), report)
    return {"draft_id": draft_id, "status": status, "created": True, "guardrail_report": report}
