"""Database-to-domain adapters used by the rules engine and later rounds."""

from __future__ import annotations

import json
import re
from datetime import date

import holidays as holiday_lib
from pydantic import ValidationError

from agent.answer_key_rules import load_classification, load_rules
from agent.config import HOLIDAY_COUNTRIES
from agent.deadlines import closing_deadline, rofr_deadline
from agent.models import DealContext, IssuerRules, RulesValues


def _dict(row) -> dict:
    return dict(row) if row is not None else {}


def _date(value: str | date | None) -> date | None:
    if value is None or value == "":
        return None
    return value if isinstance(value,date) else date.fromisoformat(str(value)[:10])


def _holiday_set(as_of: date) -> set[date]:
    result: set[date] = set()
    years = range(as_of.year-1,as_of.year+2)
    for country in HOLIDAY_COUNTRIES:
        result.update(holiday_lib.country_holidays(country,years=years).keys())
    return result


def _from_db(conn, issuer_id: str) -> RulesValues | None:
    row=conn.execute("SELECT rules_json,status FROM issuer_rules WHERE issuer_id=? ORDER BY version DESC LIMIT 1",(issuer_id,)).fetchone()
    if row is None:
        return None
    try:
        extracted = IssuerRules.model_validate_json(row["rules_json"])
        values = extracted.to_values()
    except (ValidationError, ValueError, TypeError, json.JSONDecodeError):
        return _unknown_rules()
    status = row["status"]
    if values.rules_status == "NEEDS_REVIEW" or status == "NEEDS_REVIEW":
        effective_status = "NEEDS_REVIEW"
    elif status == "VERIFIED":
        effective_status = "VERIFIED"
    else:
        effective_status = "UNVERIFIED"
    return values.model_copy(update={"rules_status": effective_status})


def _unknown_rules() -> RulesValues:
    """Conservative deadline inputs when extraction is absent or invalid."""
    return RulesValues(
        rofr_exists=True,
        rofr_period_days=None,
        rofr_period_unit=None,
        notice_deemed_received=None,
        roll_forward_if_non_business_day=False,
        deemed_waiver_on_expiry=False,
        assignment_allowed=False,
        assignment_extra_days=0,
        closing_window_days=None,
        closing_window_unit=None,
        board_consent_required=False,
        legal_opinion_required=False,
        blackout_windows=[],
        rules_status="NEEDS_REVIEW",
    )


def _add_mismatch_fields(deal: dict) -> None:
    notes=deal.get("coordinator_notes") or ""
    match=re.search(r"Name on STN:\s*([^;]+);\s*name on holdings record:\s*([^.]*)",notes,re.IGNORECASE)
    if match:
        deal["name_on_stn"]=match.group(1).strip()
        deal["name_on_record"]=match.group(2).strip()


def load_deal_context(conn, deal_id: str, as_of: date, rules_source: str = "db") -> DealContext:
    """Load one deal context, optionally taking rules/classifications from the oracle."""
    row=conn.execute("SELECT d.*,i.name AS issuer_name,i.last_round_price,i.rofr_exercise_history_count,i.contact_name,i.contact_email FROM deals d JOIN issuers i USING(issuer_id) WHERE deal_id=?",(deal_id,)).fetchone()
    if row is None:
        raise KeyError(f"Unknown deal {deal_id}")
    deal=_dict(row)
    issuer={key:deal[key] for key in ("issuer_id","issuer_name","last_round_price","rofr_exercise_history_count","contact_name","contact_email")}
    for key in ("issuer_name","last_round_price","rofr_exercise_history_count","contact_name","contact_email"):
        deal.pop(key,None)
    issuer["name"]=issuer.pop("issuer_name")
    _add_mismatch_fields(deal)
    if rules_source == "answer_key":
        rules=load_rules(issuer["issuer_id"])
    elif rules_source == "db":
        rules=_from_db(conn,issuer["issuer_id"]) or _unknown_rules()
    else:
        raise ValueError("rules_source must be 'answer_key' or 'db'")
    checklist=[_dict(item) for item in conn.execute("SELECT item_key,status,received_at FROM checklist_items WHERE deal_id=? ORDER BY item_key",(deal_id,)).fetchall()]
    events=[]
    for event_row in conn.execute("SELECT * FROM events WHERE deal_id=? ORDER BY occurred_at,event_id",(deal_id,)).fetchall():
        event=_dict(event_row)
        if rules_source == "answer_key":
            expected = load_classification(event["event_id"])
            if expected:
                event["classification"] = expected["expected_category"]
                if expected.get("confirmed"):
                    event["confirmed"] = True
        elif event.get("classification_json"):
            try:
                event["classification"] = json.loads(event["classification_json"])
            except json.JSONDecodeError:
                event["classification"] = None
        events.append(event)
    holiday_dates=_holiday_set(as_of)
    sent=_date(deal.get("stn_sent_at"))
    rofr_due=None
    if sent and rules.rofr_exists and rules.rofr_period_days is not None and rules.rofr_period_unit and rules.notice_deemed_received:
        rofr_due=rofr_deadline(sent,rules,holiday_dates)
    waiver=_date(deal.get("waiver_at"))
    closing_due=closing_deadline(waiver,rules,holiday_dates) if waiver else None
    return DealContext(
        deal=deal,issuer=issuer,rules=rules,checklist=checklist,events=events,as_of=as_of,
        holidays=holiday_dates,rofr_deadline=rofr_due,closing_deadline=closing_due,
    )
