"""Evaluate cited issuer rule outputs against the synthetic oracle."""

from __future__ import annotations

import json

from agent.citations import quote_in_source
from agent.config import PROJECT_ROOT, settings
from agent.extract import extract_rules
from agent.models import Cited, IssuerRules
from db.connection import get_conn

FIELDS = (
    "rofr_exists", "rofr_period_days", "rofr_period_unit", "notice_deemed_received",
    "roll_forward_if_non_business_day", "deemed_waiver_on_expiry", "assignment_allowed",
    "assignment_extra_days", "closing_window_days", "closing_window_unit",
    "board_consent_required", "legal_opinion_required", "exempt_transfers", "blackout_windows",
)


def _expected_value(field: str, raw):
    if field == "exempt_transfers":
        return [] if raw == "none" else [raw]
    if field == "blackout_windows":
        return [[start, end] for start, end in raw]
    return raw


def run_eval() -> dict:
    answer_dir = PROJECT_ROOT / "data" / "answer_key" / "expected_rules"
    issuer_ids = sorted(path.stem for path in answer_dir.glob("I-*.json"))
    conn = get_conn()
    try:
        issuer_docs = {
            issuer_id: {
                row["doc_id"]: (PROJECT_ROOT / row["text_path"]).read_text(encoding="utf-8")
                for row in conn.execute("SELECT doc_id,text_path FROM issuer_documents WHERE issuer_id=?", (issuer_id,)).fetchall()
            }
            for issuer_id in issuer_ids
        }
        current = {
            row["issuer_id"]: row
            for row in conn.execute(
                "SELECT r.* FROM issuer_rules r JOIN (SELECT issuer_id,MAX(version) version FROM issuer_rules GROUP BY issuer_id) latest USING(issuer_id,version)"
            ).fetchall()
        }
    finally:
        conn.close()

    outputs = {}
    for issuer_id in issuer_ids:
        if issuer_id not in current:
            extract_rules(issuer_id)
        conn = get_conn()
        try:
            row = conn.execute("SELECT rules_json,status FROM issuer_rules WHERE issuer_id=? ORDER BY version DESC LIMIT 1", (issuer_id,)).fetchone()
        finally:
            conn.close()
        outputs[issuer_id] = (IssuerRules.model_validate_json(row["rules_json"]), row["status"])

    field_counts = {field: {"correct": 0, "total": 0} for field in FIELDS}
    failures = []
    citation_valid = 0
    citation_total = 0
    for issuer_id in issuer_ids:
        raw = json.loads((answer_dir / f"{issuer_id}.json").read_text(encoding="utf-8"))
        rules, _status = outputs[issuer_id]
        for field in FIELDS:
            expected = _expected_value(field, raw.get(field))
            cited = getattr(rules, field)
            if isinstance(cited, Cited):
                actual = cited.value
                if field == "blackout_windows":
                    actual = [[window.start.isoformat(), window.end.isoformat()] for window in rules.blackout_windows]
            else:
                actual = [[window.start.isoformat(), window.end.isoformat()] for window in cited]
            field_counts[field]["total"] += 1
            if actual == expected:
                field_counts[field]["correct"] += 1
            else:
                failures.append({"issuer_id": issuer_id, "field": field, "expected": expected, "got": actual, "quote": cited.quote if isinstance(cited, Cited) else [window.quote for window in cited]})
        for field in IssuerRules.model_fields:
            cited = getattr(rules, field)
            if isinstance(cited, Cited) and cited.value is not None:
                citation_total += 1
                source = issuer_docs[issuer_id].get(cited.doc_id or "", "")
                if quote_in_source(cited.quote, source):
                    citation_valid += 1
                else:
                    failures.append({"issuer_id": issuer_id, "field": field, "expected": "valid source quote", "got": cited.quote})
        for window in rules.blackout_windows:
            citation_total += 1
            source = issuer_docs[issuer_id].get(window.doc_id, "")
            if quote_in_source(window.quote, source):
                citation_valid += 1
            else:
                failures.append({"issuer_id": issuer_id, "field": "blackout_windows", "expected": "valid source quote", "got": window.quote})

    overall_total = sum(item["total"] for item in field_counts.values())
    overall_correct = sum(item["correct"] for item in field_counts.values())
    citation_rate = citation_valid / citation_total if citation_total else 1.0
    i09_rules, i09_status = outputs["I-09"]
    i07_rules, _ = outputs["I-07"]
    fixture_conformance = overall_correct / overall_total if overall_total else 1.0
    result = {
        "mode": settings.llm_mode,
        "fixture_note": "Fixture conformance compares saved responses to the synthetic answer key; it is not an extraction quality measurement." if settings.llm_mode == "fixture" else None,
        "overall_accuracy": None if settings.llm_mode == "fixture" else fixture_conformance,
        "fixture_conformance_accuracy": fixture_conformance if settings.llm_mode == "fixture" else None,
        "per_field_accuracy": {} if settings.llm_mode == "fixture" else {field: values["correct"] / values["total"] if values["total"] else 1.0 for field, values in field_counts.items()},
        "citation_validity": citation_rate,
        "citation_valid": citation_valid,
        "citation_total": citation_total,
        "i09_needs_review": i09_status == "NEEDS_REVIEW" and bool(i09_rules.conflicts_detected),
        "i07_amendment_value": i07_rules.rofr_period_days.value,
        "failures": failures,
    }
    return result


def main() -> None:
    result = run_eval()
    print(f"Mode: {result['mode']}")
    if result["fixture_note"]:
        print(result["fixture_note"])
    if result["overall_accuracy"] is None:
        print(f"Fixture conformance only: {result['fixture_conformance_accuracy']:.1%}; live model accuracy not measured")
    else:
        print(f"Overall field accuracy: {result['overall_accuracy']:.1%}")
    print(f"Citation validity: {result['citation_valid']}/{result['citation_total']} ({result['citation_validity']:.1%})")
    print(f"I-09 NEEDS_REVIEW: {result['i09_needs_review']}; I-07 ROFR days: {result['i07_amendment_value']}")
    print("Field | Accuracy")
    print("------|---------")
    for field, accuracy in result["per_field_accuracy"].items():
        print(f"{field} | {accuracy:.1%}")
    for failure in result["failures"]:
        print(f"FAIL {failure}")
    if result["citation_validity"] < 1.0 or not result["i09_needs_review"] or result["i07_amendment_value"] != 45:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
