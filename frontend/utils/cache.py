"""Shared Streamlit resource and short-TTL data loaders wrapping BackendAPIClient."""

from __future__ import annotations

from typing import Any, Optional

import streamlit as st

from frontend.api_client import BackendAPIClient


@st.cache_resource
def get_api_client() -> BackendAPIClient:
    """Return a shared BackendAPIClient instance across pages and reruns."""
    return BackendAPIClient()


def clear_all_data_caches() -> None:
    """Invalidate cached GET responses after mutating pipeline runs or manual refresh."""
    load_health_check.clear()
    load_system_status.clear()
    load_scheduler_status.clear()
    load_sources.clear()
    load_articles.clear()
    load_extractions.clear()
    load_editions_list.clear()
    load_latest_edition.clear()
    load_edition_by_id.clear()


@st.cache_data(ttl=10, show_spinner=False)
def load_scheduler_status() -> dict[str, Any]:
    return get_api_client().get_scheduler_status()


@st.cache_data(ttl=10, show_spinner=False)
def load_health_check() -> tuple[bool, Optional[dict[str, Any]], Optional[float], Optional[str]]:
    return get_api_client().measure_health()


@st.cache_data(ttl=15, show_spinner=False)
def load_system_status(*, check_llm: bool = True) -> dict[str, Any]:
    return get_api_client().get_system_status(check_llm=check_llm)


@st.cache_data(ttl=30, show_spinner=False)
def load_sources() -> dict[str, Any]:
    return get_api_client().get_sources()


@st.cache_data(ttl=15, show_spinner=False)
def load_articles(limit: int = 200) -> dict[str, Any]:
    return get_api_client().get_articles(limit=limit, offset=0)


@st.cache_data(ttl=15, show_spinner=False)
def load_extractions(
    category: Optional[str] = None,
    review_status: Optional[str] = None,
    limit: int = 200,
) -> dict[str, Any]:
    return get_api_client().get_extractions(
        category=category,
        review_status=review_status,
        limit=limit,
        offset=0,
    )


@st.cache_data(ttl=15, show_spinner=False)
def load_editions_list(limit: int = 50) -> dict[str, Any]:
    return get_api_client().list_editions(limit=limit)


@st.cache_data(ttl=15, show_spinner=False)
def load_latest_edition() -> Optional[dict[str, Any]]:
    return get_api_client().get_latest_edition()


@st.cache_data(ttl=30, show_spinner=False)
def load_edition_by_id(edition_id: str) -> Optional[dict[str, Any]]:
    return get_api_client().get_edition_by_id(edition_id)
