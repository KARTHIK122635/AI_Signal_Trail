"""News Digest page — clean four-category editorial reader with Markdown and JSON export/preview."""

from __future__ import annotations

import json
from typing import Any, Optional

import streamlit as st

from frontend.api_client import BackendAPIError
from frontend.components.news_cards import render_digest_story_card
from frontend.components.status_badges import render_backend_offline_state
from frontend.config import SECTION_KEYS
from frontend.utils.cache import (
    clear_all_data_caches,
    get_api_client,
    load_articles,
    load_edition_by_id,
    load_editions_list,
    load_extractions,
    load_latest_edition,
)
from frontend.utils.formatting import format_timestamp


def _build_download_json(edition: dict[str, Any]) -> str:
    """Serialize validated EditionDocument JSON matching edition.json."""
    document = {
        "edition_id": edition.get("edition_id"),
        "generated_at": edition.get("generated_at"),
        "date": edition.get("date"),
        "title": edition.get("title"),
        "total_stories": edition.get("total_stories"),
        "section_counts": edition.get("section_counts"),
        "sections": edition.get("sections"),
    }
    return json.dumps(document, indent=2)


def _build_headline_lookup() -> tuple[dict[str, str], dict[str, str]]:
    """Fetch persisted cluster/article headlines gracefully without blocking digest viewing."""
    by_cluster: dict[str, str] = {}
    by_url: dict[str, str] = {}
    try:
        ext_payload = load_extractions(limit=300)
        for item in ext_payload.get("items") or []:
            cid = item.get("story_cluster_id")
            headline = item.get("headline")
            if cid and headline:
                by_cluster[str(cid)] = str(headline)
    except BackendAPIError:
        pass
    try:
        art_payload = load_articles(limit=300)
        for art in art_payload.get("articles") or []:
            url = (art.get("url") or "").strip()
            title = (art.get("title") or "").strip()
            if url and title and url not in by_url:
                by_url[url] = title
    except BackendAPIError:
        pass
    return by_cluster, by_url


def _resolve_story_headline(
    story: dict[str, Any],
    *,
    by_cluster: dict[str, str],
    by_url: dict[str, str],
) -> Optional[str]:
    cid = story.get("story_cluster_id")
    if cid and str(cid) in by_cluster:
        return by_cluster[str(cid)]
    for url in story.get("source_urls") or []:
        if url in by_url:
            return by_url[url]
    return None


st.title("News Digest", anchor=False)
st.caption(
    "Curated editorial intelligence across Fundraising, Talent / Leadership Moves, Startups Hiring, and Company Spotlight."
)

if "digest_busy" not in st.session_state:
    st.session_state["digest_busy"] = False
if "pending_edition_selection" in st.session_state:
    st.session_state["selected_edition_id"] = st.session_state.pop("pending_edition_selection")
if "selected_edition_id" not in st.session_state:
    st.session_state["selected_edition_id"] = "latest"
if "last_generated_edition_notice" in st.session_state:
    st.success(st.session_state.pop("last_generated_edition_notice"), icon=":material/check_circle:")

try:
    editions_meta = load_editions_list(limit=50)
except BackendAPIError as exc:
    render_backend_offline_state(exc.message)
    st.stop()

editions_list = editions_meta.get("editions") or []

with st.container(border=True):
    option_ids = ["latest"]
    label_map: dict[str, str] = {"latest": "Latest Edition"}
    for item in editions_list:
        eid = item.get("edition_id")
        if eid:
            option_ids.append(eid)
            label_map[eid] = f"{eid} ({item.get('date', '')} · {item.get('total_stories', 0)} stories)"

    if st.session_state["selected_edition_id"] not in option_ids:
        st.session_state["selected_edition_id"] = "latest"

    with st.container(horizontal=True, vertical_alignment="bottom"):
        selected_choice = st.selectbox(
            "Edition",
            options=option_ids,
            format_func=lambda v: label_map.get(v, v),
            key="selected_edition_id",
            width="stretch",
        )
        include_review = st.checkbox(
            "Include needs review",
            value=True,
            key="digest_include_needs_review",
        )
        generate_clicked = st.button(
            "Generate Edition",
            key="generate_new_edition_btn",
            type="primary",
            icon=":material/play_arrow:",
            disabled=bool(st.session_state["digest_busy"]),
        )

if generate_clicked and not st.session_state["digest_busy"]:
    st.session_state["digest_busy"] = True
    try:
        with st.spinner("Generating digest edition from verified stories..."):
            resp = get_api_client().generate_edition(include_needs_review=include_review)
            new_id = resp.get("edition_id")
            clear_all_data_caches()
            if new_id:
                st.session_state["pending_edition_selection"] = new_id
            st.session_state["last_generated_edition_notice"] = (
                f"Edition `{new_id}` generated ({resp.get('total_stories', 0)} stories)."
            )
    except BackendAPIError as exc:
        st.error(f"Failed to generate edition: {exc.message}", icon=":material/error:")
    finally:
        st.session_state["digest_busy"] = False
    if "last_generated_edition_notice" in st.session_state:
        st.rerun()

try:
    edition: Optional[dict[str, Any]]
    if selected_choice == "latest":
        edition = load_latest_edition()
    else:
        edition = load_edition_by_id(selected_choice)
except BackendAPIError as exc:
    render_backend_offline_state(exc.message)
    st.stop()

if edition is None:
    st.info(
        "No digest edition is currently stored. Click 'Generate Edition' to compile one from verified stories.",
        icon=":material/info:",
    )
    st.stop()

eid = edition.get("edition_id", "edition")
sections = edition.get("sections") or {}
markdown_text = edition.get("markdown") or ""
json_payload = _build_download_json(edition)

with st.container(border=True):
    st.markdown(f"**{edition.get('title', 'AI News Intelligence — Daily Digest')}**")
    st.caption(
        f"Edition `{eid}` · Generated {format_timestamp(edition.get('generated_at'))} · "
        f"Total stories: {edition.get('total_stories', 0)}"
    )
    with st.container(horizontal=True, vertical_alignment="center"):
        view_mode = st.segmented_control(
            "View format",
            ["Editorial View", "Markdown", "JSON"],
            default="Editorial View",
            required=True,
            key="digest_view_mode",
            label_visibility="collapsed",
        )
        with st.container(horizontal=True, horizontal_alignment="right", width="content"):
            st.download_button(
                "Download Markdown",
                data=markdown_text,
                file_name=f"{eid}.md",
                mime="text/markdown",
                icon=":material/download:",
                key="download_edition_md_btn",
            )
            st.download_button(
                "Download JSON",
                data=json_payload,
                file_name=f"{eid}.json",
                mime="application/json",
                icon=":material/download:",
                key="download_edition_json_btn",
            )

if view_mode == "Markdown":
    if markdown_text:
        st.code(markdown_text, language="markdown")
    else:
        st.info("No Markdown content was generated for this edition.", icon=":material/info:")
elif view_mode == "JSON":
    st.json(json.loads(json_payload))
else:
    by_cluster, by_url = _build_headline_lookup()
    for idx, (sec_key, sec_label, sec_icon) in enumerate(SECTION_KEYS, start=1):
        items = sections.get(sec_key) or []
        st.subheader(f"{idx}. {sec_label}", icon=sec_icon, anchor=False)
        if not items:
            st.caption("No qualifying stories in this category.")
            continue
        for story in items:
            resolved_headline = _resolve_story_headline(
                story,
                by_cluster=by_cluster,
                by_url=by_url,
            )
            render_digest_story_card(sec_key, story, headline=resolved_headline)
