"""Dashboard page — minimal executive summary, Generate Edition CTA, and compact Latest News feed."""

from __future__ import annotations

from typing import Any, Optional

import streamlit as st

from frontend.api_client import BackendAPIError
from frontend.components.metric_cards import render_dashboard_metrics
from frontend.components.status_badges import (
    format_verification_indicator,
    render_backend_offline_state,
)
from frontend.utils.cache import (
    clear_all_data_caches,
    get_api_client,
    load_articles,
    load_extractions,
    load_latest_edition,
    load_sources,
    load_system_status,
)
from frontend.utils.formatting import (
    escape_markdown,
    format_category,
    format_compact_timestamp,
    format_timestamp,
    truncate_text,
)


def _build_url_lookup(extractions: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Map article URLs to their cluster's extracted editorial category and verification state."""
    lookup: dict[str, dict[str, str]] = {}
    for ext in extractions:
        cat = ext.get("category")
        badge = ext.get("verification_badge", "")
        for url in ext.get("source_urls") or []:
            lookup[url] = {
                "category": format_category(cat),
                "badge": badge,
            }
    return lookup


def _resolve_last_updated(
    *,
    articles_payload: dict[str, Any],
    latest_edition: Optional[dict[str, Any]],
    status_data: dict[str, Any],
) -> str:
    """Select the freshest persisted timestamp across ingestion runs and editions without fabrication."""
    latest_run = articles_payload.get("latest_ingestion_run") or {}
    candidates = [
        latest_run.get("completed_at"),
        latest_run.get("started_at"),
        latest_edition.get("generated_at") if latest_edition else None,
        status_data.get("checked_at"),
    ]
    for ts in candidates:
        if ts:
            return format_compact_timestamp(ts)
    return "Never"


if "dashboard_generate_busy" not in st.session_state:
    st.session_state["dashboard_generate_busy"] = False
if "dashboard_edition_notice" in st.session_state:
    notice = st.session_state.pop("dashboard_edition_notice")
    st.success(notice, icon=":material/check_circle:")
    st.page_link(
        "app_pages/news_digest.py",
        label="Open News Digest",
        icon=":material/auto_stories:",
    )

with st.container(horizontal=True, vertical_alignment="center"):
    with st.container(gap=None):
        st.title("Dashboard", anchor=False)
        st.caption("Technology news, transformed into verified intelligence.")
    with st.container(horizontal=True, horizontal_alignment="right", width="content"):
        generate_clicked = st.button(
            "Generate Edition",
            key="dashboard_generate_edition_btn",
            type="primary",
            icon=":material/auto_stories:",
            disabled=bool(st.session_state["dashboard_generate_busy"]),
        )

if generate_clicked and not st.session_state["dashboard_generate_busy"]:
    st.session_state["dashboard_generate_busy"] = True
    try:
        with st.spinner("Generating digest edition from verified stories..."):
            resp = get_api_client().generate_edition(include_needs_review=True)
            new_id = resp.get("edition_id")
            total = int(resp.get("total_stories", 0))
            clear_all_data_caches()
            if new_id:
                st.session_state["pending_edition_selection"] = new_id
            st.session_state["dashboard_edition_notice"] = (
                f"Edition `{new_id}` generated ({total} qualifying stories)."
            )
    except BackendAPIError as exc:
        st.error(f"Could not generate edition: {exc.message}", icon=":material/error:")
    finally:
        st.session_state["dashboard_generate_busy"] = False
    if "dashboard_edition_notice" in st.session_state:
        st.rerun()

try:
    status_data = load_system_status(check_llm=True)
    sources_payload = load_sources()
    articles_payload = load_articles(limit=250)
    extractions_payload = load_extractions(limit=250)
    latest_edition = load_latest_edition()
except BackendAPIError as exc:
    render_backend_offline_state(exc.message)
    st.stop()

metrics = status_data.get("metrics") or {}
llm_data = status_data.get("llm") or {}
db_ok = bool(status_data.get("database_connected"))
fastapi_ok = status_data.get("fastapi_status") == "healthy"
backend_status_label = "Connected" if (fastapi_ok and db_ok) else "Degraded"
gemini_status_label = str(llm_data.get("inference_mode_label") or "Mock Mode")
last_updated_text = _resolve_last_updated(
    articles_payload=articles_payload,
    latest_edition=latest_edition,
    status_data=status_data,
)

render_dashboard_metrics(
    articles_count=int(metrics.get("articles_count", 0)),
    active_sources=int(sources_payload.get("enabled_sources", 0)),
    verified_count=int(metrics.get("verified_count", 0)),
    last_updated=last_updated_text,
    backend_status=backend_status_label,
    gemini_status=gemini_status_label,
)

st.subheader("Latest News", anchor=False)
articles = articles_payload.get("articles") or []

if not articles:
    st.info(
        "No news articles collected yet. Run collection from Settings to populate the feed.",
        icon=":material/info:",
    )
    st.page_link(
        "app_pages/settings.py",
        label="Open Settings",
        icon=":material/settings:",
    )
else:
    url_meta = _build_url_lookup(extractions_payload.get("items") or [])
    latest_items = articles[:10]
    with st.container(border=True):
        for idx, art in enumerate(latest_items):
            title = truncate_text(art.get("title") or "Untitled article", 115)
            url = (art.get("url") or "").strip()
            source_name = escape_markdown(art.get("source_name") or "Unknown source")
            pub_text = format_timestamp(art.get("published_at"))

            meta = url_meta.get(url) or {}
            category_text = meta.get("category") or "Pending"
            verif_text = format_verification_indicator(meta.get("badge"))

            if url:
                st.markdown(f"**[{escape_markdown(title)}]({url})**")
            else:
                st.markdown(f"**{escape_markdown(title)}**")
            st.markdown(f"{source_name} · {pub_text} · {category_text} · {verif_text}")
            if idx < len(latest_items) - 1:
                st.space("xsmall")

    st.caption(
        f"Showing {len(latest_items)} of {articles_payload.get('total_articles', len(articles))} collected articles."
    )
