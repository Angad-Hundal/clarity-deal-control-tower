"""Filterable append-only audit history with verified chain status."""

from __future__ import annotations

import streamlit as st

from agent.config import settings
from ui.queries_ui import audit_csv, get_audit_rows
from ui.state import render_sidebar


@st.cache_data(ttl=60)
def _audit(filters: dict[str, str], db_path: str):
    return get_audit_rows(filters)


render_sidebar()
st.title("Audit Log")
filters_cols = st.columns(6)
use_date_filter = filters_cols[4].checkbox("Filter by date", value=False)
filters = {
    "actor": filters_cols[0].text_input("Actor contains"),
    "action": filters_cols[1].text_input("Action contains"),
    "entity_type": filters_cols[2].text_input("Entity type contains"),
    "entity_id": filters_cols[3].text_input("Entity ID contains"),
    "from_date": str(filters_cols[4].date_input("From date", disabled=not use_date_filter)) if use_date_filter else "",
    "to_date": str(filters_cols[5].date_input("To date", disabled=not use_date_filter)) if use_date_filter else "",
}
rows, chain = _audit(filters, settings.db_path)
if chain == (True, None):
    st.success("Chain integrity: ✅ verified")
else:
    st.error(f"Chain integrity: ❌ invalid at sequence {chain[1]}")
st.caption(f"Showing {len(rows)} matching records (up to 2,000). Integrity check covers the full log.")
st.dataframe(rows, use_container_width=True, hide_index=True)
st.download_button("Export audit CSV", data=audit_csv(rows), file_name="audit-log.csv", mime="text/csv")
