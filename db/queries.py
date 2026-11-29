"""Database-to-domain adapters used by the rules engine and later rounds."""

from __future__ import annotations

import json
import re
from datetime import date

import holidays as holiday_lib

from agent.answer_key_rules import load_classification, load_rules
from agent.config import HOLIDAY_COUNTRIES
from agent.deadlines import closing_deadline, rofr_deadline
from agent.models import DealContext, RulesValues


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
    raw=json.loads(row["rules_json"])
    for key,value in list(raw.items()):
        if isinstance(value,dict) and "value" in value:
            raw[key]=value["value"]
    windows=[]
    for window in raw.get("blackout_windows",[]):
        if isinstance(window,dict):
            windows.append((window["start"],window["end"]))
        else:
            windows.append(window)
    raw["blackout_windows"]=windows
    raw["rules_status"] = row["status"]
    # Extractor models can contain fields unused by the deterministic engine.
    return RulesValues.model_validate(raw)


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
        rules=_from_db(conn,issuer["issuer_id"]) or load_rules(issuer["issuer_id"])
    else:
        raise ValueError("rules_source must be 'answer_key' or 'db'")
    checklist=[_dict(item) for item in conn.execute("SELECT item_key,status,received_at FROM checklist_items WHERE deal_id=? ORDER BY item_key",(deal_id,)).fetchall()]
    events=[]
    for event_row in conn.execute("SELECT * FROM events WHERE deal_id=? ORDER BY occurred_at,event_id",(deal_id,)).fetchall():
        event=_dict(event_row)
        if rules_source == "answer_key":
            category = load_classification(event["event_id"])
            if category:
                event["classification"] = category
                # Scenario event rows encode the answer-key confirmation; inbound
                # emails remain unconfirmed proposals even in oracle mode.
                if category == "rofr_exercised" and "-EV-" in event["event_id"]:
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
