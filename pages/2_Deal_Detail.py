"""Detailed timeline and human review for one transfer."""

from __future__ import annotations

from datetime import date

import streamlit as st

from agent.config import settings
from ui.components import countdown_chip, format_money, parse_json, provisional_badge
from ui.queries_ui import decide_transition, get_attention_rows, get_deal_detail
from ui.state import render_sidebar


@st.cache_data(ttl=60)
def _attention(as_of: date, db_path: str) -> list[dict]:
    return get_attention_rows(as_of)


@st.cache_data(ttl=60)
def _detail(deal_id: str, as_of: date, db_path: str) -> dict | None:
    return get_deal_detail(deal_id, as_of)


render_sidebar()
st.title("Deal Detail")
as_of = st.session_state.as_of
ids = [row["deal_id"] for row in _attention(as_of, settings.db_path)]
if not ids:
    st.info("No deals are available. Seed the synthetic dataset, then run the agent.")
    st.stop()
default = st.session_state.selected_deal_id if st.session_state.selected_deal_id in ids else ids[0]
deal_id = st.selectbox("Deal", ids, index=ids.index(default), key="deal_detail_id")
st.session_state.selected_deal_id = deal_id
data = _detail(deal_id, as_of, settings.db_path)
deal, issuer = data["deal"], data["issuer"]
st.subheader(f"{deal_id} · {issuer.get('name', 'Issuer')}")
summary = st.columns(5)
summary[0].metric("Stage", deal["stage"])
summary[1].metric("Buyer", deal.get("buyer_name", "—"))
summary[2].metric("Seller", deal.get("seller_name", "—"))
summary[3].metric("Shares × price", f"{deal.get('shares', 0):,} × {format_money(deal.get('price_per_share'))}")
summary[4].metric("Deal value", format_money(deal.get("deal_value")))

st.markdown("### Timeline")
if deal.get("stn_sent_at"):
    st.markdown(f"📨 **STN sent:** {str(deal['stn_sent_at'])[:10]}")
if data["deadline"]:
    st.markdown(f"⏳ **ROFR deadline:** {data['deadline']} · {countdown_chip(data['deadline'], as_of)}")
for event in data["events"]:
    direction = {"INBOUND": "📥", "OUTBOUND": "📤", "INTERNAL": "🗒️"}.get(event["direction"], "•")
    classification = event.get("classification") or {}
    category = classification.get("category") or classification.get("proposed_transition") or "unclassified"
    st.markdown(f"{direction} **{str(event['occurred_at'])[:16]} · {event['counterparty_role'] or event['direction']} · {category}** — {event.get('subject') or ''}")

left, right = st.columns([1, 1])
with left:
    st.markdown("### Deadline")
    st.markdown(f"**Status:** {provisional_badge(data['provisional'])}")
    if data["deadline"]:
        st.write(f"ROFR deadline is **{data['deadline']}** ({countdown_chip(data['deadline'], as_of)}).")
    else:
        st.warning("UNKNOWN — required ROFR rules need review.")
    rules = data["rules"]
    st.caption(f"Inputs: {rules.get('rofr_period_days')} {rules.get('rofr_period_unit')} days · notice receipt {rules.get('notice_deemed_received')} · roll forward {rules.get('roll_forward_if_non_business_day')}")
    latest_rules = data.get("latest_rules")
    cited = parse_json(latest_rules["rules_json"], {}) if latest_rules else {}
    period_quote = cited.get("rofr_period_days", {}).get("quote") if cited else None
    if period_quote:
        st.info(f"Source quote: “{period_quote}” · {cited.get('rofr_period_days', {}).get('doc_id')}")
    if st.button("Open Issuer Rules"):
        st.switch_page("pages/4_Issuer_Rules.py")
with right:
    st.markdown("### Active flags")
    if data["flags"]:
        for flag in data["flags"]:
            st.markdown(f"**{flag['rule_id']} · {flag['severity']} · weight {flag['weight']}**")
            st.json(parse_json(flag["details_json"], {}))
    else:
        st.success("No active flags.")

st.markdown("### Checklist")
st.dataframe([{"Item": row["item_key"], "Status": row["status"], "Received": row.get("received_at") or "—", "Needed by": row.get("needed_by", "—")} for row in data["checklist"]], use_container_width=True, hide_index=True)
st.markdown("### Event evidence")
for event in data["events"]:
    classification = event.get("classification") or {}
    if classification:
        st.markdown(f"**{event.get('subject') or event['event_id']}** · `{classification.get('category', classification.get('proposed_transition', 'NEEDS_REVIEW'))}`")
        if classification.get("evidence_quote"):
            st.caption(f"Evidence: “{classification['evidence_quote']}”")

st.markdown("### Proposed transitions")
if not data["pending"]:
    st.caption("No transitions awaiting confirmation.")
for proposal in data["pending"]:
    meta = proposal["proposal"]
    st.warning(f"{deal_id}: propose {deal['stage']} → {meta['proposed_transition']} based on {meta['source_event_id']}. Confirming updates the deal stage.")
    confirm_col, dismiss_col = st.columns(2)
    if confirm_col.button("Confirm transition", key=f"confirm_{proposal['event_id']}"):
        decide_transition(proposal["event_id"], reviewer=st.session_state.reviewer_name, confirm=True)
        st.cache_data.clear()
        st.rerun()
    if dismiss_col.button("Dismiss proposal", key=f"dismiss_{proposal['event_id']}"):
        decide_transition(proposal["event_id"], reviewer=st.session_state.reviewer_name, confirm=False)
        st.cache_data.clear()
        st.rerun()

st.markdown("### Drafts")
if data["drafts"]:
    st.dataframe([{"Draft": row["draft_id"], "Flag": row.get("related_flag_rule") or "—", "Recipient": row["recipient_role"], "Subject": row["subject"], "Status": row["status"]} for row in data["drafts"]], use_container_width=True, hide_index=True)
    if st.button("Review Drafts"):
        st.switch_page("pages/3_Draft_Review.py")
else:
    st.caption("No drafts for this deal yet.")
