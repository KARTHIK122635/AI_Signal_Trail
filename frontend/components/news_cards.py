"""Clean editorial digest, extraction, and verification card renderers."""

from __future__ import annotations

from typing import Any, Optional
from urllib.parse import urlparse

import streamlit as st

from frontend.components.status_badges import (
    format_verification_indicator,
)
from frontend.utils.formatting import (
    escape_markdown,
    format_category,
    format_optional,
    format_timestamp,
)


def _format_source_links_markdown(urls: list[str]) -> str:
    """Format verified URLs into clean clickable Markdown links without inventing links."""
    if not urls:
        return "No source URLs recorded"
    parts: list[str] = []
    for idx, url in enumerate(urls, start=1):
        parsed = urlparse(url)
        host = parsed.netloc or f"Source {idx}"
        label = host[4:] if host.startswith("www.") else host
        suffix = f" ({idx})" if len(urls) > 1 else ""
        parts.append(f"[{label}{suffix}]({url})")
    return " · ".join(parts)


def _fallback_story_subject(section_key: str, story: dict[str, Any]) -> str:
    """Return a clean factual heading when no persisted article headline lookup matches."""
    if section_key == "fundraising":
        company = story.get("company") or "Unknown company"
        parts = [company]
        if story.get("round"):
            parts.append(str(story["round"]))
        if story.get("amount"):
            parts.append(str(story["amount"]))
        return " — ".join(parts[:2]) + (f" ({parts[2]})" if len(parts) > 2 else "")
    if section_key == "talent_leadership_moves":
        person = story.get("person") or "Executive move"
        company = story.get("company")
        new_role = story.get("new_role")
        if new_role and company:
            return f"{person} named {new_role} at {company}"
        if new_role:
            return f"{person} — {new_role}"
        return f"{person} ({company})" if company else str(person)
    if section_key == "startups_hiring":
        company = story.get("company") or "Startup hiring"
        roles = story.get("notable_roles") or []
        return f"{company} hiring {', '.join(roles[:2])}" if roles else f"{company} is hiring"
    return str(story.get("company") or "Company spotlight")


def render_digest_story_card(
    section_key: str,
    story: dict[str, Any],
    *,
    headline: Optional[str] = None,
) -> None:
    """Render a minimal, high-readability News Digest card with Headline, Company, Summary, Source link, Published date, and Verification indicator."""
    needs_review = bool(story.get("needs_review"))
    badge = "needs_review" if needs_review else "verified"
    source_urls = story.get("source_urls") or []
    published = format_timestamp(story.get("published_at"))

    display_headline = headline.strip() if isinstance(headline, str) and headline.strip() else _fallback_story_subject(section_key, story)
    company_name = story.get("company") or story.get("person") or "Not disclosed"

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{escape_markdown(display_headline)}**")
            with st.container(horizontal=True, horizontal_alignment="right", width="content"):
                st.markdown(format_verification_indicator(badge))

        fact_parts = [f"**Company:** {escape_markdown(str(company_name))}"]
        if section_key == "fundraising":
            if story.get("round"):
                fact_parts.append(f"**Round:** {escape_markdown(str(story['round']))}")
            if story.get("amount"):
                fact_parts.append(f"**Amount:** {escape_markdown(str(story['amount']))}")
            investors = story.get("investors") or []
            if investors:
                fact_parts.append(f"**Investors:** {escape_markdown(format_optional(investors))}")
        elif section_key == "talent_leadership_moves":
            fact_parts.append(f"**Person:** {escape_markdown(format_optional(story.get('person')))}")
            if story.get("previous_role"):
                fact_parts.append(f"**Previous:** {escape_markdown(str(story['previous_role']))}")
            if story.get("new_role"):
                fact_parts.append(f"**New role:** {escape_markdown(str(story['new_role']))}")
        elif section_key == "startups_hiring":
            if story.get("stage"):
                fact_parts.append(f"**Stage:** {escape_markdown(str(story['stage']))}")
            if story.get("notable_roles"):
                fact_parts.append(
                    f"**Roles:** {escape_markdown(format_optional(story.get('notable_roles')))}"
                )
        elif section_key == "company_spotlight":
            if story.get("why_it_matters"):
                fact_parts.append(f"**Focus:** {escape_markdown(str(story['why_it_matters']))}")

        st.caption(" · ".join(fact_parts))

        summary_text = story.get("summary") or story.get("what_they_do") or ""
        if summary_text:
            st.write(summary_text)

        if needs_review and story.get("review_reasons"):
            st.caption(f"Review notes: {'; '.join(str(r) for r in story['review_reasons'])}")

        footer_left = f"Published: {published} · Sources: {_format_source_links_markdown(source_urls)}"
        if section_key == "startups_hiring" and story.get("apply_or_source_url"):
            apply_url = story["apply_or_source_url"]
            footer_left += f" · [Careers / Apply]({apply_url})"
        st.markdown(footer_left)


def render_extraction_card(item: dict[str, Any]) -> None:
    """Render an AI extraction record inside Settings -> Advanced information."""
    category = item.get("category", "")
    category_label = format_category(category)
    company = item.get("company") or "Unidentified company"
    headline = escape_markdown(item.get("headline") or item.get("story_cluster_id") or "")
    extracted_data = item.get("extracted_data") or {}
    badge = item.get("verification_badge", "needs_review")
    is_mock = bool(item.get("is_mock_result"))
    model_name = item.get("extraction_model") or "unknown"
    confidence = item.get("confidence")
    ranking = item.get("ranking") or {}
    rank_score = ranking.get("rank_score")
    source_names = item.get("source_names") or []
    source_urls = item.get("source_urls") or []

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{headline}**")
            with st.container(horizontal=True, horizontal_alignment="right", width="content"):
                st.markdown(f"`{category_label}` · {format_verification_indicator(badge)}")

        meta_parts = [f"Company: **{escape_markdown(company)}**"]
        if source_names:
            meta_parts.append(f"Sources: {', '.join(escape_markdown(s) for s in source_names)}")
        meta_parts.append(f"Published: {format_timestamp(item.get('published_at'))}")
        meta_parts.append(f"Extracted: {format_timestamp(item.get('extraction_timestamp'))}")
        st.caption(" · ".join(meta_parts))

        if extracted_data:
            if category == "FUNDRAISING":
                c1, c2, c3 = st.columns(3)
                c1.markdown(f"**Round:** {escape_markdown(format_optional(extracted_data.get('round')))}")
                c2.markdown(f"**Amount:** {escape_markdown(format_optional(extracted_data.get('amount')))}")
                c3.markdown(
                    f"**Investors:** {escape_markdown(format_optional(extracted_data.get('investors')))}"
                )
                if extracted_data.get("summary"):
                    st.write(extracted_data["summary"])
            elif category == "TALENT_LEADERSHIP_MOVES":
                c1, c2, c3 = st.columns(3)
                c1.markdown(f"**Person:** {escape_markdown(format_optional(extracted_data.get('person')))}")
                c2.markdown(
                    f"**Previous role:** {escape_markdown(format_optional(extracted_data.get('previous_role')))}"
                )
                c3.markdown(
                    f"**New role:** {escape_markdown(format_optional(extracted_data.get('new_role')))}"
                )
                if extracted_data.get("summary"):
                    st.write(extracted_data["summary"])
            elif category == "STARTUPS_HIRING":
                c1, c2 = st.columns([1, 2])
                c1.markdown(f"**Stage:** {escape_markdown(format_optional(extracted_data.get('stage')))}")
                c2.markdown(
                    f"**Notable roles:** {escape_markdown(format_optional(extracted_data.get('notable_roles')))}"
                )
                apply_url = extracted_data.get("apply_or_source_url")
                if apply_url:
                    st.markdown(f"**Application / Source:** [{apply_url}]({apply_url})")
            elif category == "COMPANY_SPOTLIGHT":
                st.markdown(
                    f"**What they do:** {escape_markdown(format_optional(extracted_data.get('what_they_do'), 'Unavailable'))}"
                )
                st.markdown(
                    f"**Why it matters:** {escape_markdown(format_optional(extracted_data.get('why_it_matters'), 'Unavailable'))}"
                )

        conf_text = f"{float(confidence):.2f}" if isinstance(confidence, (int, float)) else "N/A"
        rank_text = f"{float(rank_score):.1f}" if isinstance(rank_score, (int, float)) else "N/A"
        mode_tag = "Mock Response" if is_mock else ("Gemini Live" if "gemini" in str(model_name).lower() else "Live Model")
        st.caption(f"Model: `{model_name}` ({mode_tag}) · Confidence: {conf_text} · Rank Score: {rank_text}")
        st.markdown(f"Sources: {_format_source_links_markdown(source_urls)}")


def render_verification_card(item: dict[str, Any]) -> None:
    """Render an independent Fact Verification inspection card inside Settings -> Advanced information."""
    badge = item.get("verification_badge", "needs_review")
    company = item.get("company") or "Unidentified company"
    category_label = format_category(item.get("category"))
    headline = escape_markdown(item.get("headline") or item.get("story_cluster_id") or "")
    verification = item.get("verification") or {}
    unsupported_facts = verification.get("unsupported_facts") or []
    warnings = verification.get("verification_warnings") or []
    checked_claims = verification.get("checked_claims") or {}
    review_reasons = item.get("review_reasons") or verification.get("review_reasons") or []
    extracted_data = item.get("extracted_data") or {}
    source_urls = item.get("source_urls") or []

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{escape_markdown(company)}** — {headline}")
            with st.container(horizontal=True, horizontal_alignment="right", width="content"):
                st.markdown(f"`{category_label}` · {format_verification_indicator(badge)}")

        if badge == "verified":
            elig_text = "Eligible for automated digest publication"
        elif badge == "needs_review":
            elig_text = "Eligible only when review-flagged stories are included"
        else:
            elig_text = "Excluded from digest editions (failed verification)"
        st.caption(f"Publication policy: **{elig_text}** · Published: {format_timestamp(item.get('published_at'))}")

        if checked_claims:
            checks_fmt = [f"{k.replace('_', ' ')}: {'PASS' if v else 'FAIL'}" for k, v in checked_claims.items()]
            st.markdown(f"**Deterministic checks:** {' · '.join(checks_fmt)}")

        if unsupported_facts:
            for fact in unsupported_facts:
                st.error(f"Unsupported claim: {fact}", icon=":material/error:")

        if warnings:
            for warn in warnings:
                st.warning(f"Verification warning: {warn}", icon=":material/warning:")

        if review_reasons and not unsupported_facts and not warnings:
            st.warning(f"Review reason: {'; '.join(str(r) for r in review_reasons)}", icon=":material/warning:")

        if extracted_data:
            with st.expander("Inspect extracted facts"):
                st.json(extracted_data)

        st.markdown(f"Sources: {_format_source_links_markdown(source_urls)}")
