"""Status indicators, inference mode notices, and backend connectivity banners."""

from __future__ import annotations

from typing import Optional

import streamlit as st

from frontend.config import (
    CONFIG_ERROR_NOTICE,
    LIVE_MODE_NOTICE,
    MOCK_MODE_NOTICE,
    get_frontend_config,
)


def verification_badge_spec(badge: str) -> tuple[str, str, str]:
    """Return (label, st_badge_color, material_icon) for a verification state."""
    mapping = {
        "verified": ("Verified", "green", ":material/check_circle:"),
        "needs_review": ("Needs Review", "orange", ":material/warning:"),
        "failed": ("Failed Verification", "red", ":material/error:"),
        "irrelevant": ("Filtered / Off-Topic", "gray", ":material/filter_list:"),
    }
    return mapping.get(badge, ("Needs Review", "orange", ":material/warning:"))


def format_verification_indicator(badge: Optional[str]) -> str:
    """Return clean accessible text + Material icon verification indicator without heavy pill boxes."""
    if not badge or badge == "pending":
        return ":material/schedule: Pending extraction"
    label, color, icon = verification_badge_spec(badge)
    if color == "green":
        return f":green[{icon}] {label}"
    if color == "orange":
        return f":orange[{icon}] {label}"
    if color == "red":
        return f":red[{icon}] {label}"
    return f":gray[{icon}] {label}"


def render_verification_badge(badge: str) -> None:
    """Render a minimal accessible status label pairing icon and explicit text."""
    st.markdown(format_verification_indicator(badge))


def render_inference_mode_banner(
    *,
    mock_mode: bool,
    model_name: str = "gemini-3.5-flash",
    status_state: str = "gemini_live",
    error_message: Optional[str] = None,
) -> None:
    """Display an explicit banner distinguishing Gemini Live, Mock Mode, and API Configuration Errors."""
    if mock_mode or status_state == "mock":
        st.warning(
            f"{MOCK_MODE_NOTICE} (Configured model: `{model_name}`)",
            icon=":material/tune:",
        )
    elif status_state == "config_error":
        detail = f" ({error_message})" if error_message else ""
        st.error(
            f"{CONFIG_ERROR_NOTICE}{detail}",
            icon=":material/error:",
        )
    elif status_state == "api_error":
        detail = error_message or "Google Gemini API is currently unavailable."
        st.error(
            f"Gemini API Error — {detail}",
            icon=":material/error:",
        )
    else:
        st.info(
            f"{LIVE_MODE_NOTICE} (Model: `{model_name}`)",
            icon=":material/psychology:",
        )


def render_backend_offline_state(error_message: str) -> None:
    """Render an actionable offline callout without raw stack traces or fabricated data."""
    cfg = get_frontend_config()
    st.error(
        f"FastAPI backend unavailable at `{cfg.backend_url}`. {error_message}",
        icon=":material/error:",
    )
    st.caption(
        "Start the backend API server from the project root with: "
        "`python run.py serve --host 127.0.0.1 --port 8000`"
    )
