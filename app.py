"""Streamlit entrypoint for Clarity Deal Control Tower."""

import streamlit as st

from ui.state import render_sidebar

st.set_page_config(page_title="Clarity Deal Control Tower", page_icon="🧭", layout="wide")
render_sidebar()
st.title("Clarity Deal Control Tower")
st.write("A review queue for ROFR deadlines, transfer risk, and coordinator follow-ups.")
st.info("Start with **Attention List** in the page navigation. State changes require reviewer confirmation; drafts are never sent automatically.")
