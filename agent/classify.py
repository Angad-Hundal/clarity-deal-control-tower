"""Schema-validated classification of one untrusted inbound email."""

from __future__ import annotations

import argparse
import json
from datetime import date

from agent.citations import quote_in_source
from agent.llm import NeedsReview, call_structured
from agent.models import EventClassification
from agent.prompts import (
    EVENT_CLASSIFICATION_PROMPT_VERSION,
    EVENT_CLASSIFICATION_SYSTEM,
)
from db.connection import get_conn, init_db


def _event_id(event: dict) -> str:
    return str(event.get("event_id") or event.get("email_id") or "")


def _body(event: dict) -> str:
    return str(event.get("body") or "")


def _user_prompt(event: dict, deal_ctx: dict) -> str:
    event_id = _event_id(event)
    subject = str(event.get("subject") or "")
    body = _body(event)
    # Prevent an email from terminating its own untrusted-data delimiter.
    safe_subject = subject.replace("</email>", "&lt;/email&gt;")
    safe_email = body.replace("</email>", "&lt;/email&gt;")
    return (
        f"Fixture ID: {event_id}\n"
        f"Deal stage: {deal_ctx.get('stage', 'UNKNOWN')}\n"
        f"Counterparty role: {event.get('counterparty_role') or deal_ctx.get('counterparty_role', 'unknown')}\n"
        f"Occurred at: {event.get('occurred_at') or ''}\n"
        f"<email>\nSubject: {safe_subject}\nBody:\n{safe_email}\n</email>"
    )


def classify_event(event: dict, deal_ctx: dict) -> EventClassification | NeedsReview:
    """Classify untrusted email text. This function never changes a deal or event."""
    result = call_structured(
        name="event_classification",
        system=EVENT_CLASSIFICATION_SYSTEM,
        user=_user_prompt(event, deal_ctx),
        model_cls=EventClassification,
        prompt_version=EVENT_CLASSIFICATION_PROMPT_VERSION,
    )
    if isinstance(result, NeedsReview):
        return result
    evidence_source = f"Subject: {event.get('subject') or ''}\n{_body(event)}"
    if not quote_in_source(result.evidence_quote, evidence_source):
        return NeedsReview(reason="The evidence_quote is not a source substring", raw_output=result.model_dump(mode="json"))
    for date_text in result.mentioned_dates:
        try:
            parsed = date.fromisoformat(date_text)
        except ValueError:
            return NeedsReview(reason=f"Invalid ISO date in mentioned_dates: {date_text!r}", raw_output=result.model_dump(mode="json"))
        if parsed.isoformat() != date_text:
            return NeedsReview(reason=f"Non-canonical ISO date in mentioned_dates: {date_text!r}", raw_output=result.model_dump(mode="json"))
    if result.category in {"rofr_waived", "rofr_exercised"} and result.confidence != "high" and not result.needs_human:
        result = result.model_copy(update={"needs_human": True})
    return result


def classify_all() -> list[dict]:
    init_db(reset=False)
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT e.*,d.stage FROM events e JOIN deals d USING(deal_id) WHERE e.event_id LIKE 'E-%' AND e.direction='INBOUND' ORDER BY e.event_id"
        ).fetchall()
        work = [(dict(row), {"stage": row["stage"], "counterparty_role": row["counterparty_role"]}) for row in rows]
    finally:
        conn.close()
    results = []
    for event, context in work:
        result = classify_event(event, context)
        results.append({"event_id": _event_id(event), "result": result})
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event-id")
    args = parser.parse_args()
    if args.event_id:
        conn = get_conn()
        try:
            row = conn.execute("SELECT e.*,d.stage FROM events e JOIN deals d USING(deal_id) WHERE e.event_id=?", (args.event_id,)).fetchone()
            if row is None:
                raise KeyError(f"Unknown event {args.event_id}")
            event = dict(row)
            result = classify_event(event, {"stage": row["stage"], "counterparty_role": row["counterparty_role"]})
            print(json.dumps(result.model_dump(mode="json"), indent=2))
        finally:
            conn.close()
    else:
        results = classify_all()
        needs_review = sum(isinstance(row["result"], NeedsReview) for row in results)
        print(f"Classified {len(results)} emails; {needs_review} needs human review.")


if __name__ == "__main__":
    main()
