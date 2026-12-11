"""Minimal KPI metric cards rendered from verified backend counters."""

from __future__ import annotations

from typing import Any, Optional

import streamlit as st


def render_dashboard_metrics(
    *,
    articles_count: int,
    active_sources: int,
    verified_count: int,
    last_updated: str,
    backend_status: str,
    gemini_status: str,
) -> None:
    """Render the six essential Dashboard KPI cards in a balanced 3x2 responsive grid."""
    with st.grid(3, min_column_width=180, gap="medium"):
        st.metric(
            "Total collected articles",
            f"{articles_count:,}",
            border=True,
            height="stretch",
            help="Total normalized articles stored in SQLite.",
        )
        st.metric(
            "Active news sources",
            f"{active_sources:,}",
            border=True,
            height="stretch",
            help="Enabled RSS, Atom, and HTML sources in configuration.",
        )
        st.metric(
            "Verified stories",
            f"{verified_count:,}",
            border=True,
            height="stretch",
            help="Stories passing independent fact and URL verification.",
        )
        st.metric(
            "Latest collection",
            last_updated,
            border=True,
            height="stretch",
            help="Timestamp of the latest news collection or digest update.",
        )
        st.metric(
            "Backend status",
            backend_status,
            border=True,
            height="stretch",
            help="FastAPI backend and SQLite storage readiness.",
        )
        st.metric(
            "Gemini status",
            gemini_status,
            border=True,
            height="stretch",
            help="Operational state of Google Gemini structured extraction.",
        )


def render_verification_kpis(
    *,
    verified_count: int,
    needs_review_count: int,
    failed_count: int,
    verification_rate: Optional[float],
) -> None:
    """Render Fact Verification KPI strip inside Settings Advanced view."""
    rate_display = f"{verification_rate:.1f}%" if verification_rate is not None else "N/A"
    with st.grid(4, min_column_width=150, gap="medium"):
        st.metric(
            "Verified stories",
            f"{verified_count:,}",
            border=True,
            height="stretch",
        )
        st.metric(
            "Stories requiring review",
            f"{needs_review_count:,}",
            border=True,
            height="stretch",
        )
        st.metric(
            "Failed verification",
            f"{failed_count:,}",
            border=True,
            height="stretch",
        )
        st.metric(
            "Verification rate",
            rate_display,
            border=True,
            height="stretch",
        )


def _format_usage_source_label(source: str) -> str:
    return {
        "api_metadata": "api_metadata (Gemini API)",
        "estimated": "estimated (~4 chars/token approx.)",
        "mock_zero": "mock_zero (Mock Mode)",
        "unavailable": "unavailable",
    }.get(source, source or "unavailable")


def render_extraction_usage_panel(
    run: Optional[dict[str, Any]],
    *,
    title: str = "Token Usage & Cost",
    pricing_version: Optional[str] = None,
) -> None:
    """Render honest model, token, usage-source, duration, and cost telemetry without fabrication."""
    with st.container(border=True):
        st.markdown(f"**{title}**")
        if not run:
            st.caption("No extraction run statistics recorded yet.")
            return

        model_name = str(run.get("model_name") or "Unknown")
        usage_source = str(run.get("usage_source") or "unavailable")
        calls_val = run.get("llm_calls")
        llm_calls_text = f"{int(calls_val):,}" if calls_val is not None else "Unavailable"

        dur_val = run.get("duration_seconds")
        duration_text = f"{float(dur_val):.2f}s" if dur_val is not None else "Unavailable"

        raw_in = run.get("input_tokens")
        raw_out = run.get("output_tokens")
        raw_tot = run.get("total_tokens")
        thoughts = int(run.get("thoughts_tokens") or 0)
        cached = int(run.get("cached_tokens") or 0)

        tokens_unavailable = usage_source == "unavailable" and int(raw_tot or 0) == 0
        prefix = "~" if usage_source == "estimated" else ""
        input_text = "Unavailable" if (tokens_unavailable or raw_in is None) else f"{prefix}{int(raw_in):,}"
        output_text = "Unavailable" if (tokens_unavailable or raw_out is None) else f"{prefix}{int(raw_out):,}"
        total_text = "Unavailable" if (tokens_unavailable or raw_tot is None) else f"{prefix}{int(raw_tot):,}"

        cost_val = run.get("estimated_cost_usd")
        if usage_source == "unavailable":
            cost_text = "Unavailable"
        elif cost_val is None:
            cost_text = "Unavailable (rate unset)"
        else:
            cost_text = f"${float(cost_val):.6f}"

        r1c1, r1c2, r1c3, r1c4 = st.columns(4)
        r1c1.markdown(f"**Model:** `{model_name}`")
        r1c2.markdown(f"**LLM calls:** `{llm_calls_text}`")
        r1c3.markdown(f"**Usage source:** `{_format_usage_source_label(usage_source)}`")
        r1c4.markdown(f"**Extraction duration:** `{duration_text}`")

        r2c1, r2c2, r2c3, r2c4 = st.columns(4)
        r2c1.markdown(f"**Input tokens:** `{input_text}`")
        r2c2.markdown(f"**Output tokens:** `{output_text}`")
        r2c3.markdown(f"**Total tokens:** `{total_text}`")
        r2c4.markdown(f"**Estimated cost:** `{cost_text}`")

        notes: list[str] = []
        if thoughts > 0:
            notes.append(f"Thinking tokens: {thoughts:,} (billed as output)")
        if cached > 0:
            notes.append(f"Cached tokens: {cached:,}")
        if pricing_version:
            notes.append(f"Pricing: {pricing_version}")
        elif cost_val is None and usage_source != "unavailable":
            notes.append(
                "Configure GEMINI_INPUT_COST_PER_1M_TOKENS and GEMINI_OUTPUT_COST_PER_1M_TOKENS "
                "(verified against Google's official Gemini API pricing page) to compute cost."
            )
        if notes:
            st.caption(" · ".join(notes))
