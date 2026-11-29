"""Issuer-document extraction, citation validation, and versioned persistence."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from agent.citations import quote_in_source
from agent.config import PROJECT_ROOT
from agent.llm import NeedsReview, call_structured
from agent.models import Cited, IssuerRules
from agent.prompts import RULE_EXTRACTION_PROMPT_VERSION, RULE_EXTRACTION_SYSTEM
from db.connection import get_conn, init_db


def _load_documents(conn, issuer_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT doc_id,doc_type,effective_date,text_path,sha256 FROM issuer_documents WHERE issuer_id=? ORDER BY effective_date,doc_id",
        (issuer_id,),
    ).fetchall()
    documents = []
    for row in rows:
        path = Path(row["text_path"])
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        documents.append({**dict(row), "text": path.read_text(encoding="utf-8")})
    if not documents:
        raise KeyError(f"No source documents found for issuer {issuer_id}")
    return documents


def _document_bundle(issuer_id: str, documents: list[dict]) -> str:
    pieces = [f"Issuer ID: {issuer_id}"]
    for doc in documents:
        effective = doc.get("effective_date") or "undated"
        marker = " AMENDMENT" if doc["doc_type"] == "amendment" else ""
        pieces.append(f"=== DOC {doc['doc_id']} ({doc['doc_type']}{marker}, effective {effective}) ===\n{doc['text'].rstrip()}")
    return "\n\n".join(pieces)


def _user_prompt(issuer_id: str, documents: list[dict]) -> str:
    return f"Fixture ID: {issuer_id}\nExtract the transfer rules for issuer {issuer_id} from these documents.\n\n<documents>\n{_document_bundle(issuer_id, documents)}\n</documents>"


def validate_extraction(rules: IssuerRules, documents: list[dict]) -> tuple[IssuerRules, str]:
    """Verify citations and bounds; return the corrected output and storage status."""
    normalized = rules.model_copy(deep=True)
    source_by_id = {doc["doc_id"]: doc["text"] for doc in documents}
    conflicts = list(normalized.conflicts_detected)
    for field_name in type(normalized).model_fields:
        cited = getattr(normalized, field_name)
        if not isinstance(cited, Cited):
            continue
        if cited.quote is None:
            if cited.value is not None:
                setattr(normalized, field_name, cited.model_copy(update={"value": None, "confidence": "low"}))
                conflicts.append(f"citation_failed:{field_name}")
            continue
        source = source_by_id.get(cited.doc_id or "")
        if source is None or not quote_in_source(cited.quote, source):
            setattr(normalized, field_name, cited.model_copy(update={"value": None, "confidence": "low"}))
            conflicts.append(f"citation_failed:{field_name}")

    for field_name, minimum, maximum in (("rofr_period_days", 1, 180), ("closing_window_days", 0, 180)):
        cited = getattr(normalized, field_name)
        if cited.value is not None and not minimum <= cited.value <= maximum:
            setattr(normalized, field_name, cited.model_copy(update={"value": None, "confidence": "low"}))
            conflicts.append(f"sanity_failed:{field_name}")

    valid_windows = []
    for index, window in enumerate(normalized.blackout_windows):
        source = source_by_id.get(window.doc_id)
        if source is None or not quote_in_source(window.quote, source) or window.end < window.start:
            conflicts.append(f"citation_failed:blackout_windows[{index}]")
            continue
        valid_windows.append(window)
    normalized.blackout_windows = valid_windows
    normalized.conflicts_detected = list(dict.fromkeys(conflicts))

    required = (normalized.rofr_exists, normalized.rofr_period_days, normalized.rofr_period_unit, normalized.notice_deemed_received)
    needs_review = bool(normalized.conflicts_detected) or any(cited.value is None or cited.confidence == "low" for cited in required)
    status = "NEEDS_REVIEW" if needs_review else "UNVERIFIED"
    return normalized, status


def _placeholder_rules(reason: str) -> IssuerRules:
    def empty() -> dict:
        return {"value": None, "quote": None, "doc_id": None, "confidence": "low"}

    return IssuerRules.model_validate({
        field: [] if field == "blackout_windows" else ( [reason] if field == "conflicts_detected" else ("Extraction requires review" if field == "precedence_notes" else empty()) )
        for field in IssuerRules.model_fields
    })


def _persist_rules(conn, issuer_id: str, rules: IssuerRules, status: str) -> dict:
    version = conn.execute("SELECT COALESCE(MAX(version),0)+1 FROM issuer_rules WHERE issuer_id=?", (issuer_id,)).fetchone()[0]
    rules_id = f"{issuer_id}-v{version}"
    extracted_at = datetime.now(UTC).isoformat()
    rules_json = json.dumps(rules.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    conn.execute(
        "INSERT INTO issuer_rules (rules_id,issuer_id,version,rules_json,status,extracted_at) VALUES (?,?,?,?,?,?)",
        (rules_id, issuer_id, version, rules_json, status, extracted_at),
    )
    return {"rules_id": rules_id, "issuer_id": issuer_id, "version": version, "rules_json": rules_json, "status": status, "extracted_at": extracted_at}


def extract_rules(issuer_id: str, *, conn=None) -> dict:
    """Extract one issuer's transfer rules, validate every citation, and persist a version."""
    init_db(reset=False)
    owns_connection = conn is None
    conn = conn or get_conn()
    try:
        documents = _load_documents(conn, issuer_id)
        try:
            result = call_structured(
                name="issuer_rules",
                system=RULE_EXTRACTION_SYSTEM,
                user=_user_prompt(issuer_id, documents),
                model_cls=IssuerRules,
                prompt_version=RULE_EXTRACTION_PROMPT_VERSION,
            )
        except (ValidationError, ValueError) as exc:
            result = NeedsReview(reason=f"Extraction output could not be validated: {exc}")
        if isinstance(result, NeedsReview):
            rules = _placeholder_rules(result.reason)
            status = "NEEDS_REVIEW"
        else:
            rules, status = validate_extraction(result, documents)
        if owns_connection:
            with conn:
                saved = _persist_rules(conn, issuer_id, rules, status)
        else:
            saved = _persist_rules(conn, issuer_id, rules, status)
        saved["rules"] = rules
        return saved
    finally:
        if owns_connection:
            conn.close()


def extract_all() -> list[dict]:
    init_db(reset=False)
    conn = get_conn()
    try:
        issuer_ids = [row[0] for row in conn.execute("SELECT issuer_id FROM issuers ORDER BY issuer_id").fetchall()]
    finally:
        conn.close()
    return [extract_rules(issuer_id) for issuer_id in issuer_ids]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issuer-id")
    args = parser.parse_args()
    results = [extract_rules(args.issuer_id)] if args.issuer_id else extract_all()
    for row in results:
        print(f"{row['issuer_id']} v{row['version']}: {row['status']}")


if __name__ == "__main__":
    main()
