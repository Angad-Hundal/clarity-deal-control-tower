"""Shared session state and sidebar actions."""

from __future__ import annotations

import streamlit as st

from agent.config import settings


@st.cache_data(ttl=60)
def _history(limit: int, db_path: str) -> list[dict]:
    from ui.queries_ui import get_run_history

    return get_run_history(limit)


def initialize_state() -> None:
    st.session_state.setdefault("as_of", settings.as_of_date)
    st.session_state.setdefault("selected_deal_id", None)
    st.session_state.setdefault("reviewer_name", "")


def _run_for_date() -> None:
    from agent.pipeline import run_pipeline

    run_pipeline(st.session_state.as_of, mode="fixture")
    st.cache_data.clear()


def render_sidebar() -> None:
    initialize_state()
    with st.sidebar:
        st.title("Clarity Deal Control Tower")
        st.caption("ROFR transfer oversight · human review required")
        st.date_input("As-of date", key="as_of", on_change=_run_for_date)
        st.markdown(f"**LLM mode:** `{settings.llm_mode}`")
        st.caption("Run Agent uses cached responses and offline fixtures.")
        if st.button("Run agent now", type="primary", use_container_width=True):
            _run_for_date()
            st.success("Agent run completed using fixture mode.")
        st.text_input("Reviewer name", key="reviewer_name", placeholder="Name for audit records")
        runs = _history(5, settings.db_path)
        st.markdown("**Recent runs**")
        if runs:
            for run in runs:
                st.caption(f"{run['as_of']} · {run['mode']} · {run['run_id'][:8]}")
        else:
            st.caption("No runs yet. Use Run agent now to build the attention list.")
        st.markdown("[Project README](https://github.com/Angad-Hundal/clarity-deal-control-tower#readme)")
