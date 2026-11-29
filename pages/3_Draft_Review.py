"""Human review queue for safe draft approval and export."""

from __future__ import annotations

import json

import streamlit as st

from agent.config import settings
from agent.guardrails import check_draft
from ui.queries_ui import decide_draft, get_draft_queue, make_eml
from ui.state import render_sidebar


@st.cache_data(ttl=60)
def _queue(statuses: tuple[str, ...], db_path: str) -> list[dict]:
    return get_draft_queue(list(statuses))


def _render_queue(statuses: list[str], label: str) -> None:
    rows = _queue(tuple(statuses), settings.db_path)
    if not rows:
        st.caption(f"No {label.lower()} drafts.")
        return
    draft_id = st.selectbox("Draft", [row["draft_id"] for row in rows], format_func=lambda value: next(f"#{row['draft_id']} · {row['deal_id']} · {row['related_flag_rule']} · {row['subject']}" for row in rows if row["draft_id"] == value), key=f"draft_select_{label}")
    row = next(item for item in rows if item["draft_id"] == draft_id)
    st.subheader(f"{row['deal_id']} · {row['related_flag_rule']} · {row['recipient_role']}")
    stored = json.loads(row["guardrail_report"] or "{}")
    facts = stored.get("facts", {})
    st.write(f"**Status:** {row['status']} · **Subject:** {row['subject']}")
    edited = st.text_area("Draft body", value=row.get("edited_body") or row["body"], height=240, key=f"draft_body_{row['draft_id']}")
    live_report = check_draft({"subject": row["subject"], "body": edited}, facts)
    facts_col, checks_col = st.columns(2)
    with facts_col:
        st.markdown("#### Facts used")
        st.json(facts)
    with checks_col:
        st.markdown("#### Guardrail report")
        for check in live_report["checks"]:
            st.markdown(f"{'✅' if check['passed'] else '❌'} **{check['name']}** — {check['detail']}")
    editable = row["status"] in {"DRAFTED", "BLOCKED"}
    original_report = check_draft({"subject": row["subject"], "body": row["body"]}, facts)
    actions = st.columns(4)
    if actions[0].button("Approve", disabled=not editable or not original_report["passed"], key=f"approve_{row['draft_id']}"):
        decide_draft(row["draft_id"], reviewer=st.session_state.reviewer_name, action="approve")
        st.cache_data.clear()
        st.success("Draft approved and recorded in the audit log.")
        st.rerun()
    if actions[1].button("Save edits & approve", disabled=not editable or not live_report["passed"], key=f"edit_approve_{row['draft_id']}"):
        decide_draft(row["draft_id"], reviewer=st.session_state.reviewer_name, action="edit_approve", edited_body=edited)
        st.cache_data.clear()
        st.success("Edited draft approved and recorded in the audit log.")
        st.rerun()
    reason = st.text_input("Rejection reason", key=f"reject_reason_{row['draft_id']}")
    if actions[2].button("Reject", disabled=not editable or not reason.strip(), key=f"reject_{row['draft_id']}"):
        decide_draft(row["draft_id"], reviewer=st.session_state.reviewer_name, action="reject", reason=reason)
        st.cache_data.clear()
        st.success("Draft rejected and recorded.")
        st.rerun()
    if row["status"] in {"APPROVED", "EDITED_APPROVED", "EXPORTED"}:
        actions[3].download_button("Export .eml", data=make_eml(row["draft_id"]), file_name=f"{row['deal_id']}-{row['related_flag_rule']}.eml", mime="message/rfc822", disabled=row["status"] == "EXPORTED", on_click=decide_draft, args=(row["draft_id"],), kwargs={"reviewer": st.session_state.reviewer_name, "action": "export"})
    elif not live_report["passed"]:
        st.warning("Approval is disabled until every guardrail passes. Edit the draft and rerun the checks.")


render_sidebar()
st.title("Draft Review")
queues = {"Awaiting": ["DRAFTED"], "Approved": ["APPROVED", "EDITED_APPROVED", "EXPORTED"], "Rejected": ["REJECTED"], "Blocked": ["BLOCKED"]}
tabs = st.tabs(list(queues))
for tab, (label, statuses) in zip(tabs, queues.items()):
    with tab:
        _render_queue(statuses, label)
