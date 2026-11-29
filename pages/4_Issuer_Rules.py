"""Cited issuer rules, source view, version history, and human verification."""

from __future__ import annotations

import html
import json

import streamlit as st

from agent.config import settings
from agent.models import Cited, IssuerRules
from ui.queries_ui import (
    get_issuer_rule_versions,
    get_issuers,
    get_source_text,
    save_issuer_rules,
    verify_issuer_rules,
)
from ui.state import render_sidebar

BOOL_FIELDS = {"rofr_exists", "roll_forward_if_non_business_day", "deemed_waiver_on_expiry", "assignment_allowed", "board_consent_required", "legal_opinion_required"}
INT_FIELDS = {"rofr_period_days", "assignment_extra_days", "closing_window_days"}
FLOAT_FIELDS = {"transfer_fee_usd"}
LIST_FIELDS = {"exempt_transfers"}


@st.cache_data(ttl=60)
def _issuer_list(db_path: str) -> list[dict]:
    return get_issuers()


@st.cache_data(ttl=60)
def _versions(issuer_id: str, db_path: str) -> list[dict]:
    return get_issuer_rule_versions(issuer_id)


@st.cache_data(ttl=60)
def _source(doc_id: str, db_path: str) -> str:
    return get_source_text(doc_id)


def _edit_value(field: str, cited: Cited, column, errors: list[str]):
    value = cited.value
    label = field.replace("_", " ").title()
    if field in BOOL_FIELDS:
        choices = ["Unspecified", "Yes", "No"]
        selected = "Unspecified" if value is None else ("Yes" if value else "No")
        return {"Unspecified": None, "Yes": True, "No": False}[column.selectbox(label, choices, index=choices.index(selected), key=f"value_{field}")]
    if field in INT_FIELDS:
        known = column.checkbox(f"{label} is specified", value=value is not None, key=f"known_{field}")
        number = column.number_input(label, min_value=0, max_value=999, value=int(value or 0), key=f"value_{field}")
        return int(number) if known else None
    if field in FLOAT_FIELDS:
        known = column.checkbox(f"{label} is specified", value=value is not None, key=f"known_{field}")
        amount = column.number_input(label, min_value=0.0, value=float(value or 0), key=f"value_{field}")
        return float(amount) if known else None
    if field in LIST_FIELDS:
        raw = column.text_area(label + " (JSON list)", value=json.dumps(value or [], ensure_ascii=False), key=f"value_{field}")
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, list):
                raise TypeError("Expected a JSON list")
            return parsed
        except (json.JSONDecodeError, TypeError):
            errors.append(f"{field} must be a valid JSON list")
            return value
    return column.text_input(label, value="" if value is None else str(value), key=f"value_{field}") or None


render_sidebar()
st.title("Issuer Rules")
issuers = _issuer_list(settings.db_path)
if not issuers:
    st.info("No issuers found. Seed the synthetic dataset first.")
    st.stop()
issuer = st.selectbox("Issuer", issuers, format_func=lambda row: f"{row['name']} ({row['issuer_id']})", key="rules_issuer")
versions = _versions(issuer["issuer_id"], settings.db_path)
if not versions:
    st.warning("No extracted rules for this issuer. Run the agent first.")
    st.stop()
current = versions[0]
rules = IssuerRules.model_validate_json(current["rules_json"])
st.markdown(f"**Version:** {current['version']} · **Status:** `{current['status']}` · Extracted {current['extracted_at']}")
if current.get("verified_by"):
    st.caption(f"Verified by {current['verified_by']} at {current.get('verified_at')}")
if rules.conflicts_detected:
    st.error("Detected conflicts: " + "; ".join(rules.conflicts_detected))

st.markdown("### Cited fields")
field_rows = []
for field in IssuerRules.model_fields:
    value = getattr(rules, field)
    if isinstance(value, Cited):
        # Rule values can mix booleans, integers, dates, and strings; keep this
        # presentation column consistently typed for Streamlit's Arrow table.
        field_rows.append({"Field": field, "Value": str(value.value), "Confidence": value.confidence, "Quote": value.quote, "Document": value.doc_id})
st.dataframe(field_rows, width="stretch", hide_index=True)

with st.expander("Edit cited rule values", expanded=False):
    updated = rules.model_copy(deep=True)
    edit_errors = []
    with st.form("issuer_rules_edit"):
        for field in IssuerRules.model_fields:
            value = getattr(rules, field)
            if isinstance(value, Cited):
                value_col, confidence_col = st.columns([2, 1])
                new_value = _edit_value(field, value, value_col, edit_errors)
                confidence = confidence_col.selectbox(f"{field} confidence", ["high", "medium", "low"], index=["high", "medium", "low"].index(value.confidence), key=f"confidence_{field}")
                setattr(updated, field, value.model_copy(update={"value": new_value, "confidence": confidence}))
            elif field == "conflicts_detected":
                conflict_text = st.text_area("Conflicts (one per line; resolve before verification)", value="\n".join(value), key="conflicts_edit")
                updated.conflicts_detected = [line.strip() for line in conflict_text.splitlines() if line.strip()]
            elif field == "precedence_notes":
                updated.precedence_notes = st.text_area("Precedence notes", value=value, key="precedence_edit")
            elif field == "blackout_windows":
                window_text = st.text_area("Blackout windows (JSON)", value=json.dumps([window.model_dump(mode="json") for window in value], indent=2), key="blackout_edit")
                try:
                    parsed_windows = json.loads(window_text)
                    if not isinstance(parsed_windows, list):
                        raise TypeError("Expected a JSON list")
                    updated.blackout_windows = parsed_windows
                except (json.JSONDecodeError, TypeError):
                    edit_errors.append("Blackout windows must be a valid JSON list")
        saved = st.form_submit_button("Save edited rules as a new version")
    if saved:
        try:
            if edit_errors:
                raise ValueError("; ".join(edit_errors))
            validated = IssuerRules.model_validate(updated.model_dump(mode="python"))
            version = save_issuer_rules(issuer["issuer_id"], validated, reviewer=st.session_state.reviewer_name, old_values=rules.model_dump(mode="json"))
            st.cache_data.clear()
            st.success(f"Saved version {version} as NEEDS_REVIEW. Review its source, then verify it.")
            st.rerun()
        except (ValueError, json.JSONDecodeError) as exc:
            st.error(f"Could not save edited rules: {exc}")

if current["status"] != "VERIFIED":
    if st.button("Verify current rules", type="primary"):
        try:
            verify_issuer_rules(issuer["issuer_id"], reviewer=st.session_state.reviewer_name)
            st.cache_data.clear()
            st.success("Rules verified and recorded in the audit log.")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
else:
    st.success("Current rule version is verified.")

st.markdown("### Source document")
field_names = [row["Field"] for row in field_rows if row.get("Document")]
if field_names:
    selected_field = st.selectbox("Citation", field_names, key="source_citation")
    selected = getattr(rules, selected_field)
    source = _source(selected.doc_id, settings.db_path)
    escaped_source, escaped_quote = html.escape(source), html.escape(selected.quote or "")
    highlighted = escaped_source.replace(escaped_quote, f"<mark>{escaped_quote}</mark>", 1) if escaped_quote else escaped_source
    st.markdown(f"<div style='max-height:420px;overflow:auto;background:#f6f8fa;padding:12px;white-space:pre-wrap'>{highlighted}</div>", unsafe_allow_html=True)
else:
    st.caption("No cited source text is available for this version.")

st.markdown("### Version history")
st.dataframe([{"Version": row["version"], "Status": row["status"], "Extracted": row["extracted_at"], "Verified by": row.get("verified_by") or "—"} for row in versions], width="stretch", hide_index=True)
