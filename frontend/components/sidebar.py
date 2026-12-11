"""Compact sidebar branding and lightweight backend status footer."""

from __future__ import annotations

from typing import Any, Optional

import streamlit as st

from frontend.utils.cache import clear_all_data_caches


def render_sidebar_branding() -> None:
    """Render minimal sidebar brand title before navigation."""
    with st.sidebar:
        st.markdown("#### AI News Intelligence")
        st.caption("Verified editorial briefing")


def render_sidebar_status(
    *,
    status_data: Optional[dict[str, Any]],
    backend_error: Optional[str],
) -> None:
    """Render a compact, non-cluttered connection summary below navigation."""
    with st.sidebar:
        st.space("small")
        if status_data is None or backend_error:
            st.caption("Backend: Disconnected")
            st.caption("Model: Unavailable")
        else:
            db_ok = bool(status_data.get("database_connected"))
            llm = status_data.get("llm") or {}
            model_name = llm.get("configured_model") or "gemini-3.5-flash"
            mode_label = llm.get("inference_mode_label") or "Mock Mode"
            backend_label = (
                "Connected"
                if status_data.get("fastapi_status") == "healthy" and db_ok
                else "Degraded"
            )
            st.caption(f"Backend: {backend_label}")
            st.caption(f"Model: `{model_name}` ({mode_label})")

        if st.button(
            "Refresh",
            key="sidebar_refresh_status",
            icon=":material/refresh:",
            type="tertiary",
            width="stretch",
        ):
            clear_all_data_caches()
            st.rerun()
