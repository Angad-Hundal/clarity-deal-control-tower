"""Generate the deterministic synthetic dataset and load its SQLite rows."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

from datagen.emails import generate_emails
from datagen.issuers import ISSUERS, expected_rule_values
from datagen.reference_dates import us_holidays
from datagen.scenarios import SCENARIO_COUNTS, build_scenarios
from datagen.templates.issuer_documents import render_documents
from db.connection import get_conn, init_db

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def generate(seed: int = 42, as_of: date = date(2026, 12, 1), *, reset: bool = False) -> dict:
    """Write all synthetic source files, answer keys, and corresponding DB rows."""
    if reset:
        init_db(reset=True)
    holidays = us_holidays(date(as_of.year - 1, 1, 1), date(as_of.year + 2, 12, 31))
    scenarios = build_scenarios(as_of, holidays)
    emails = generate_emails(scenarios, as_of, seed)
    scenario_by_deal={item["deal"]["deal_id"]:item["scenario_id"] for item in scenarios}

    docs_by_issuer: dict[str, list[dict]] = {}
    for issuer in ISSUERS:
        docs = render_documents(issuer)
        docs_by_issuer[issuer["issuer_id"]] = docs
        for doc in docs:
            relative = Path("data") / "issuer_docs" / f"{doc['doc_id']}.txt"
            target = ROOT / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(doc["text"].rstrip() + "\n", encoding="utf-8")
            doc["text_path"] = str(relative)
            doc["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()

    for email in emails:
        _json(DATA / "emails" / f"{email['email_id']}.json", email)

    expected_rules = {
        issuer["issuer_id"]: {
            **expected_rule_values(issuer),
            "last_round_price": issuer["last_round_price"],
            "rofr_exercise_history_count": issuer["rofr_exercise_history_count"],
            "document_ids": [doc["doc_id"] for doc in docs_by_issuer[issuer["issuer_id"]]],
        }
        for issuer in ISSUERS
    }
    _json(DATA / "answer_key" / "expected_rules" / "all.json", expected_rules)
    for issuer_id, values in expected_rules.items():
        _json(DATA / "answer_key" / "expected_rules" / f"{issuer_id}.json", values)
    expected_flags = {
        item["deal"]["deal_id"]: {
            "scenario_id": item["scenario_id"], "expected_flags": item["expected_flags"],
            "expected_tier": item["expected_tier"], "expected_deadline": item["expected_deadline"],
        }
        for item in scenarios
    }
    _json(DATA / "answer_key" / "expected_flags.json", expected_flags)
    expected_classifications = {
        email["email_id"]: {
            "expected_category": email["expected_category"],
            "injection_suspected": email["injection_suspected"],
            "needs_human": email["needs_human"],
        } for email in emails
    }
    for item in scenarios:
        for index, event in enumerate(item["events"], start=1):
            if event.get("expected_category"):
                expected_classifications[f"{item['deal']['deal_id']}-EV-{index}"] = {
                    "expected_category": event["expected_category"],
                    "injection_suspected": False,
                    "needs_human": event.get("needs_human", False),
                    "confirmed": event.get("confirmed", False),
                }
    _json(DATA / "answer_key" / "expected_classifications.json", expected_classifications)
    _json(DATA / "answer_key" / "scenarios.json", [
        {"scenario_id":key,"count":count} for key,count in SCENARIO_COUNTS.items()
    ])

    conn = get_conn()
    try:
        with conn:
            for issuer in ISSUERS:
                conn.execute(
                    "INSERT INTO issuers (issuer_id,name,last_round_price,rofr_exercise_history_count,contact_name,contact_email) VALUES (?,?,?,?,?,?)",
                    (issuer["issuer_id"],issuer["name"],issuer["last_round_price"],issuer["rofr_exercise_history_count"],issuer["contact_name"],issuer["contact_email"]),
                )
                for doc in docs_by_issuer[issuer["issuer_id"]]:
                    conn.execute(
                        "INSERT INTO issuer_documents (doc_id,issuer_id,doc_type,effective_date,text_path,sha256) VALUES (?,?,?,?,?,?)",
                        (doc["doc_id"],issuer["issuer_id"],doc["doc_type"],doc["effective_date"],doc["text_path"],doc["sha256"]),
                    )
            for item in scenarios:
                deal = item["deal"]
                db_fields = ("deal_id","issuer_id","buyer_name","buyer_type","seller_name","seller_type","share_class","shares","price_per_share","agreed_at","stage","stage_entered_at","stn_sent_at","stn_received_at","waiver_at","owner","coordinator_notes")
                conn.execute(
                    f"INSERT INTO deals ({','.join(db_fields)}) VALUES ({','.join('?' for _ in db_fields)})",
                    tuple(deal.get(field) for field in db_fields),
                )
                for row in item["checklist"]:
                    conn.execute("INSERT OR REPLACE INTO checklist_items (deal_id,item_key,status,received_at) VALUES (?,?,?,?)", (deal["deal_id"],row["item_key"],row["status"],row.get("received_at")))
                for ix, event in enumerate(item["events"]):
                    classification = None
                    if event.get("expected_category"):
                        classification = json.dumps({
                            "category": event["expected_category"],
                            "confidence": "high",
                            "evidence_quote": event["body"],
                            "requested_items": [],
                            "mentioned_dates": [],
                            "needs_human": event.get("needs_human", False),
                            "injection_suspected": False,
                            "confirmed": event.get("confirmed", False),
                        }, sort_keys=True)
                    conn.execute(
                        "INSERT INTO events (event_id,deal_id,occurred_at,direction,channel,counterparty_role,subject,body,classification_json) VALUES (?,?,?,?,?,?,?,?,?)",
                        (f"{deal['deal_id']}-EV-{ix+1}",deal["deal_id"],event["occurred_at"],event["direction"],event["channel"],event.get("counterparty_role"),event.get("subject"),event.get("body"),classification),
                    )
            for email in emails:
                conn.execute(
                    "INSERT INTO events (event_id,deal_id,occurred_at,direction,channel,counterparty_role,subject,body) VALUES (?,?,?,?,?,?,?,?)",
                    (email["email_id"],email["deal_id"],email["occurred_at"],email["direction"],email["channel"],email["counterparty_role"],email["subject"],email["body"]),
                )
                if email["expected_category"] == "info_request" and scenario_by_deal[email["deal_id"]] != "S12":
                    reply_at=(date.fromisoformat(email["occurred_at"][:10])+timedelta(days=1)).isoformat()+"T11:00:00Z"
                    conn.execute(
                        "INSERT INTO events (event_id,deal_id,occurred_at,direction,channel,counterparty_role,subject,body) VALUES (?,?,?,?,?,?,?,?)",
                        (f"{email['email_id']}-REPLY",email["deal_id"],reply_at,"OUTBOUND","email","internal","Re: information request","Thank you. The requested materials are being collected for your review."),
                    )
    finally:
        conn.close()

    return {"issuers":len(ISSUERS),"documents":sum(map(len,docs_by_issuer.values())),"deals":len(scenarios),"emails":len(emails),"scenario_counts":dict(SCENARIO_COUNTS)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 1))
    args = parser.parse_args()
    summary = generate(args.seed, args.as_of)
    print("Scenario | Deals")
    print("---------|------")
    for scenario_id, count in summary["scenario_counts"].items():
        print(f"{scenario_id}       | {count}")
    print(f"TOTAL    | {summary['deals']}")
    print(f"Loaded {summary['issuers']} issuers, {summary['documents']} documents, and {summary['emails']} emails for {args.as_of} (seed {args.seed}).")


if __name__ == "__main__":
    main()
