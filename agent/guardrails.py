"""Deterministic checks for coordinator-facing draft text."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

FORBIDDEN = re.compile(
    r"\b(?:guarantee\w*|will\s+close|no\s+risk|expect(?:ed)?\s+to\s+waive|likely\s+to\s+exercise|"
    r"recommend(?:ed)?\s+(?:buying|selling)|price\s+target)\b",
    re.IGNORECASE,
)
ASK = re.compile(r"\b(?:please|could you|would you|can you|kindly|let us know|provide|confirm|send|share)\b", re.IGNORECASE)


def _fact_strings(facts: dict) -> set[str]:
    values: set[str] = set()
    def visit(value):
        if isinstance(value, dict):
            for item in value.values():
                visit(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                visit(item)
        elif value is not None and not isinstance(value, bool):
            values.add(str(value))
            if isinstance(value, (date,)):
                values.add(value.isoformat())
    visit(facts)
    return values


def check_draft(draft: dict, facts: dict) -> dict:
    subject = str(draft.get("subject") or "")
    body = str(draft.get("body") or "")
    text = f"{subject}\n{body}"
    words = re.findall(r"\b[\w'-]+\b", text)
    fact_strings = _fact_strings(facts)
    known_names = [str(facts.get(k)) for k in ("buyer_name", "seller_name", "issuer_name", "deal_id") if facts.get(k)]
    ids = re.findall(r"\b[A-Z]{1,5}-\d{3,}\b", text)
    dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text)
    numeric_text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", text)
    numeric_text = re.sub(r"\b[A-Z]{1,5}(?:-\d{2,}){1,}\b", "", numeric_text)
    numerics = re.findall(r"(?<!\d)\d[\d,]*(?:\.\d+)?(?!\d)", numeric_text)
    unsupported = []
    normalized_facts = {value.casefold() for value in fact_strings}
    for item in [*known_names, *ids, *dates]:
        if item.casefold() not in normalized_facts:
            unsupported.append(item)
    allowed_numbers = set()
    for value in fact_strings:
        try:
            allowed_numbers.add(Decimal(value.replace(",", "")))
        except InvalidOperation:
            continue
    for number in numerics:
        try:
            supported = Decimal(number.replace(",", "")) in allowed_numbers
        except InvalidOperation:
            supported = False
        if not supported:
            unsupported.append(number)
    allowed_names = {name.casefold() for name in known_names if name}
    item_acronyms = {"kyc": "KYC", "stn": "STN", "sta": "STA", "id": "ID"}
    for item in facts.get("missing_items", []):
        label = " ".join(item_acronyms.get(part, part.title()) for part in str(item).split("_"))
        allowed_names.add(label.casefold())
    candidate_names = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b", text)
    common_phrases = {"Clarity Transaction Services", "Hello I", "Regards Clarity", "Thank You", "Please Let"}
    other_names = [name for name in candidate_names if name.casefold() not in allowed_names and name not in common_phrases]
    # Any proper-party names included in facts are allowed; explicit foreign deal IDs are not.
    extra_ids = [value for value in ids if value != str(facts.get("deal_id", ""))]
    fee_allowed = bool(facts.get("fee_info_explicit"))
    checks = [
        {"name": "facts_match", "passed": not unsupported, "detail": "All detected dates, amounts, counts, IDs, and party names are supported." if not unsupported else f"Unsupported factual tokens: {sorted(set(unsupported))}"},
        {"name": "no_forbidden_claims", "passed": not bool(FORBIDDEN.search(text)), "detail": "No prohibited outcome or advice language." if not FORBIDDEN.search(text) else f"Forbidden phrase: {FORBIDDEN.search(text).group(0)}"},
        {"name": "no_other_party_info", "passed": not extra_ids and not other_names, "detail": "No unrelated deal IDs or party names detected." if not extra_ids and not other_names else f"Unrelated references: {extra_ids + other_names}"},
        {"name": "no_fee_talk", "passed": fee_allowed or not re.search(r"\bfee\b|\bcommission\b|%", text, re.IGNORECASE), "detail": "Fee terms are absent or explicitly supplied."},
        {"name": "length", "passed": 40 <= len(words) <= 220, "detail": f"{len(words)} words; allowed range is 40–220."},
        {"name": "tone", "passed": not any(len(token) > 4 for token in re.findall(r"\b[A-Z]{5,}\b", text)) and text.count("!") <= 1, "detail": "No long all-caps words and at most one exclamation mark."},
        {"name": "required_elements", "passed": bool(ASK.search(body)) and str(facts.get("deal_id", "")) in text, "detail": "Contains a specific request and the deal reference."},
        {"name": "pii", "passed": not bool(re.search(r"(?<!\d)\d{8,}(?!\d)", text)), "detail": "No 8+ digit account or wire number."},
    ]
    return {"passed": all(check["passed"] for check in checks), "checks": checks}
