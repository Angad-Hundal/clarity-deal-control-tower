"""Four structural variants for synthetic transfer restriction documents."""

from __future__ import annotations


def _period(days: int, unit: str, issuer_id: str) -> str:
    if issuer_id == "I-11":
        words = {30: "thirty", 45: "forty-five", 60: "sixty"}[days]
        return f"{words} ({days}) {unit} days"
    return f"{days} {unit} days"


def _clauses(issuer: dict, period_days: int | None = None) -> str:
    period = _period(period_days or issuer["rofr_period_days"], issuer["rofr_period_unit"], issuer["issuer_id"])
    receipt = "is deemed received on the next Business Day" if issuer["notice_deemed_received"] == "next_business_day" else "is received when delivered"
    if issuer["issuer_id"] == "I-11":
        receipt = "receipt occurs on the first Business Day following electronic delivery"
    clauses = [
        f"A Stockholder must deliver a Transfer Notice stating the proposed transferee, number of Shares, price and terms. {receipt}.",
        f"The Company may elect to purchase the Shares within {period} after receipt of the Transfer Notice.",
        ("If the Company does not exercise its right within the period, the right is deemed waived." if issuer["deemed_waiver_on_expiry"] else "Expiration of the period does not itself waive the right; written notice of waiver is required."),
        ("If the last day is not a Business Day, the period ends on the next Business Day." if issuer["roll_forward_if_non_business_day"] else "A period ending on a non-Business Day is not extended."),
    ]
    if issuer.get("assignment_allowed"):
        clauses.append(f"The Company may assign its right to eligible investors, who receive an additional {issuer['assignment_extra_days']} days.")
    else:
        clauses.append("The Company may not assign its right of first refusal.")
    if issuer.get("closing_window_days"):
        clauses.append(f"After waiver, the transfer must close within {issuer['closing_window_days']} {issuer['closing_window_unit']} days on terms no more favourable than those noticed.")
    if issuer["board_consent_required"]:
        clauses.append("Board consent is required before the transfer may be recorded.")
    else:
        clauses.append("No separate board consent is required for a transfer under this section.")
    if issuer["legal_opinion_required"]:
        clauses.append("A legal opinion in form reasonably acceptable to the Company is required before closing.")
    else:
        clauses.append("No legal opinion is required for a transfer under this section.")
    exempt = issuer["exempt_transfers"]
    if exempt == "affiliates":
        clauses.append("Transfers to affiliates are exempt from this right of first refusal.")
    elif exempt == "family_trusts":
        clauses.append("Transfers to a family trust are exempt from this right of first refusal.")
    else:
        clauses.append("No exempt transfer category is provided in this section.")
    for start, end in issuer["blackout_windows"]:
        clauses.append(f"No transfers are permitted from {start} through {end} during the stated blackout window.")
    return "\n".join(clauses)


def render_documents(issuer: dict) -> list[dict]:
    issuer_id = issuer["issuer_id"]
    structure = issuer["structure"]
    if structure == "single":
        docs = [("D1", "rofr_agreement", "ROFR AGREEMENT\n\nARTICLE 7 — TRANSFER RESTRICTIONS\n" + _clauses(issuer))]
    elif structure == "bylaws":
        docs = [("D1", "bylaws", "BYLAWS — ARTICLE 8\n\n" + _clauses(issuer)), ("D2", "rofr_agreement", "STOCKHOLDER ROFR AGREEMENT\n\n" + _clauses(issuer))]
    elif structure == "amendment":
        base = dict(issuer, rofr_period_days=issuer["base_rofr_period_days"])
        docs = [("D1", "rofr_agreement", "ROFR AGREEMENT — effective 2024-01-10\n\n" + _clauses(base)), ("D2", "amendment", "AMENDMENT 2 — effective 2025-06-01\n\n" + "Section 7.2 is amended: the Company may elect to purchase the Shares within 45 calendar days after receipt of the Transfer Notice. All other terms remain in effect.")]
    elif structure == "conflict":
        other = dict(issuer, rofr_period_days=issuer["conflicting_period_days"])
        docs = [("D1", "rofr_agreement", "STOCKHOLDER AGREEMENT\n\n" + _clauses(issuer)), ("D2", "bylaws", "BYLAWS — TRANSFER ARTICLE\n\n" + _clauses(other))]
    else:
        worded = _clauses(issuer).replace("The Company may elect to purchase the Shares within", "The period during which the Company retains its purchase election shall be").replace("after receipt of the Transfer Notice.", "following the date the Transfer Notice is treated as received.")
        docs = [("D1", "policy", "TRANSFER PROCEDURES — INTERPRETIVE PROVISIONS\n\n" + worded)]
    rendered = []
    for suffix, doc_type, text in docs:
        rendered.append({"doc_id": f"{issuer_id}-{suffix}", "doc_type": doc_type, "effective_date": "2025-06-01" if suffix == "D2" and structure == "amendment" else "2024-01-10", "text": text})
    return rendered
