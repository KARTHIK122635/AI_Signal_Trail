"""Multipage Streamlit dashboard entrypoint for the AI News Intelligence Platform."""

from __future__ import annotations

from pathlib import Path
import sys

# Guarantee `frontend.*` imports resolve identically under `streamlit run` and `AppTest`
REPO_ROOT = str(Path(__file__).resolve().parents[1])
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import streamlit as st

from frontend.api_client import BackendAPIError
from frontend.components.sidebar import render_sidebar_branding, render_sidebar_status
from frontend.utils.cache import load_system_status

st.set_page_config(
    page_icon=":material/newspaper:",
    layout="wide",
    initial_sidebar_state="expanded",
)

render_sidebar_branding()

pages = [
    st.Page(
        "app_pages/dashboard_view.py",
        title="Dashboard",
        icon=":material/dashboard:",
        url_path="dashboard",
        help="Executive dashboard of collected news counts, backend health, edition generation, and latest headlines.",
        default=True,
    ),
    st.Page(
        "app_pages/news_digest.py",
        title="News Digest",
        icon=":material/auto_stories:",
        url_path="digest",
        help="Read curated briefings across Fundraising, Talent / Leadership Moves, Startups Hiring, and Company Spotlight.",
    ),
    st.Page(
        "app_pages/settings.py",
        title="Settings",
        icon=":material/settings:",
        url_path="settings",
        help="Manage news source status, Gemini configuration, scheduler automation, and advanced pipeline diagnostics.",
    ),
]

current_page = st.navigation(pages, position="sidebar", expanded=True)

sidebar_status_data = None
sidebar_backend_error = None
try:
    sidebar_status_data = load_system_status(check_llm=True)
except BackendAPIError as exc:
    sidebar_backend_error = exc.message

render_sidebar_status(
    status_data=sidebar_status_data,
    backend_error=sidebar_backend_error,
)

current_page.run()
