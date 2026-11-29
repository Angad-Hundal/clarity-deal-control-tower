"""Small presentation helpers shared by Streamlit pages."""

from __future__ import annotations

import json
from datetime import date

import streamlit as st

TIER_COLORS = {"CRITICAL": "#b42318", "HIGH": "#c2410c", "MEDIUM": "#a16207", "LOW": "#667085"}


def tier_badge(tier: str) -> str:
    color = TIER_COLORS.get(tier, "#667085")
    return f'<span style="background:{color};color:white;padding:3px 8px;border-radius:12px;font-weight:600">{tier}</span>'


def show_tier(tier: str) -> None:
    st.markdown(tier_badge(tier), unsafe_allow_html=True)


def format_money(value: float | None) -> str:
    return "—" if value is None else f"${float(value):,.0f}"


def countdown_chip(deadline: date | str | None, as_of: date) -> str:
    if not deadline:
        return "Unknown"
    day = deadline if isinstance(deadline, date) else date.fromisoformat(str(deadline)[:10])
    remaining = (day - as_of).days
    return "Due today" if remaining == 0 else f"{abs(remaining)} days {'overdue' if remaining < 0 else 'remaining'}"


def provisional_badge(provisional: bool) -> str:
    return "🟠 PROVISIONAL" if provisional else "✅ VERIFIED"


def parse_json(raw: str, fallback):
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return fallback
