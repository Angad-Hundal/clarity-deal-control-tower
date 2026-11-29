"""Prioritized overview of open transfer deals."""

from __future__ import annotations

from datetime import date

import streamlit as st

from agent.config import settings
from ui.components import format_money
from ui.queries_ui import get_attention_rows, get_draft_queue
from ui.state import render_sidebar


@st.cache_data(ttl=60)
def _rows(as_of: date, db_path: str) -> list[dict]:
    return get_attention_rows(as_of)


@st.cache_data(ttl=60)
def _awaiting_drafts(db_path: str) -> list[dict]:
    return get_draft_queue(["DRAFTED"])


render_sidebar()
st.title("Attention List")
as_of = st.session_state.as_of
rows = _rows(as_of, settings.db_path)
awaiting = _awaiting_drafts(settings.db_path)
issuer_review = {}
for row in rows:
    if row.get("rules_status") != "VERIFIED":
        issuer_review[row["issuer_id"]] = row
for row in issuer_review.values():
    details = ", ".join(row.get("rules_review_details", []))
    detail_text = f" Missing or invalid deadline fields: {details}." if details else " Deadlines are provisional until a reviewer verifies this issuer's rules."
    st.warning(f"{row['issuer_name']} rules need review.{detail_text}")
critical = [row for row in rows if row["tier"] == "CRITICAL"]
high = [row for row in rows if row["tier"] == "HIGH"]
fee_at_risk = sum(float(row.get("deal_value") or 0) * settings.default_fee_rate for row in rows if row["tier"] in {"CRITICAL", "HIGH"})
kpis = st.columns(5)
kpis[0].metric("Open deals", len(rows))
kpis[1].metric("Critical", len(critical))
kpis[2].metric("High", len(high))
kpis[3].metric("Fee at risk · critical/high", format_money(fee_at_risk))
kpis[4].metric("Drafts awaiting review", len(awaiting))

with st.expander("Daily brief", expanded=False):
    for row in rows[:8]:
        st.markdown(f"**{row['deal_id']} · {row['issuer_name']} · {row['tier']}** — {row.get('explanation') or 'No stored explanation yet.'}")

filters = st.columns(5)
tiers = filters[0].multiselect("Tier", sorted({row["tier"] for row in rows}))
owners = filters[1].multiselect("Owner", sorted({row["owner"] for row in rows if row.get("owner")}))
issuers = filters[2].multiselect("Issuer", sorted({row["issuer_name"] for row in rows}))
stages = filters[3].multiselect("Stage", sorted({row["stage"] for row in rows}))
flag_rules = filters[4].multiselect("Flag rule", sorted({flag["rule_id"] for row in rows for flag in row["flags"]}))
filtered = [row for row in rows if (not tiers or row["tier"] in tiers) and (not owners or row.get("owner") in owners) and (not issuers or row["issuer_name"] in issuers) and (not stages or row["stage"] in stages) and (not flag_rules or any(flag["rule_id"] in flag_rules for flag in row["flags"]))]
tier_labels = {"CRITICAL": "🔴 CRITICAL", "HIGH": "🟠 HIGH", "MEDIUM": "🟡 MEDIUM", "LOW": "⚪ LOW"}
table = [{"Deal ID": row["deal_id"], "Issuer": row["issuer_name"], "Value": format_money(row["deal_value"]), "Stage": row["stage"], "Days to deadline": row["days_to_deadline"], "Tier": tier_labels.get(row["tier"], row["tier"]), "Top flag": row["top_flag"], "Reason": row.get("explanation") or "—", "Owner": row.get("owner") or "—"} for row in filtered]
st.dataframe(table, width="stretch", hide_index=True)
if filtered:
    selected = st.selectbox("Open deal", [row["deal_id"] for row in filtered], key="attention_open_deal")
    if st.button("Open Deal Detail", type="primary"):
        st.session_state.selected_deal_id = selected
        st.switch_page("pages/2_Deal_Detail.py")
else:
    st.info("No deals match the selected filters.")
