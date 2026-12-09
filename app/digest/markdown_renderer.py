"""Markdown digest renderer converting validated EditionDocument records into edition.md."""

from __future__ import annotations

import re
from typing import Iterable, Optional
from urllib.parse import urlparse

from app.schemas.edition import (
    CompanySpotlightEditionItem,
    EditionDocument,
    FundraisingEditionItem,
    StartupsHiringEditionItem,
    TalentLeadershipMoveEditionItem,
)

EMPTY_SECTION_MESSAGE = "No qualifying stories in this edition."


def _escape_md_text(text: str) -> str:
    """Normalize whitespace and escape inline Markdown tokens that can break formatting."""
    collapsed = " ".join(text.split()).strip()
    if not collapsed:
        return ""
    # Escape characters likely to break Markdown links/emphasis when rendered inside list items
    escaped = collapsed.replace("[", "\\[").replace("]", "\\]")
    return escaped


def _escape_md_url(url: str) -> str:
    """Encode parentheses/spaces in URLs so Markdown [label](url) links stay valid."""
    return url.strip().replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _format_verification_badge(needs_review: bool, review_reasons: list[str]) -> str:
    if not needs_review:
        return "Verified (grounded against source articles)"
    if review_reasons:
        cleaned = "; ".join(_escape_md_text(r) for r in review_reasons[:2])
        return f"Needs Review ({cleaned})"
    return "Needs Review (flagged by verification policy)"


def _format_sources(urls: Iterable[str]) -> str:
    links: list[str] = []
    for url in urls:
        parsed = urlparse(url.strip())
        host = parsed.netloc.removeprefix("www.") or "source"
        path_tail = parsed.path.rstrip("/").split("/")[-1]
        if path_tail:
            label = f"{host}: {path_tail[:48]}"
        else:
            label = host
        label_safe = label.replace("[", "").replace("]", "")
        links.append(f"[{label_safe}]({_escape_md_url(url)})")
    return " | ".join(links)


def _format_published(published_at) -> Optional[str]:
    if published_at is None:
        return None
    return published_at.strftime("%Y-%m-%d %H:%M UTC")


def _render_fundraising_item(item: FundraisingEditionItem) -> list[str]:
    lines = [f"### {_escape_md_text(item.company)}"]
    round_parts: list[str] = []
    if item.round:
        round_parts.append(f"Round: {_escape_md_text(item.round)}")
    if item.amount:
        round_parts.append(f"Amount: {_escape_md_text(item.amount)}")
    if round_parts:
        lines.append(f"- **Funding:** {' | '.join(round_parts)}")
    if item.investors:
        investors_str = ", ".join(_escape_md_text(inv) for inv in item.investors)
        lines.append(f"- **Investors:** {investors_str}")
    pub_str = _format_published(item.published_at)
    if pub_str:
        lines.append(f"- **Published:** {pub_str}")
    lines.append(f"- **Summary:** {_escape_md_text(item.summary)}")
    lines.append(f"- **Sources:** {_format_sources(item.source_urls)}")
    lines.append(
        f"- **Verification Status:** {_format_verification_badge(item.needs_review, item.review_reasons)}"
    )
    return lines


def _render_talent_item(item: TalentLeadershipMoveEditionItem) -> list[str]:
    lines = [f"### {_escape_md_text(item.person)}"]
    lines.append(f"- **Person:** {_escape_md_text(item.person)}")
    if item.previous_role:
        lines.append(f"- **Previous Role:** {_escape_md_text(item.previous_role)}")
    if item.new_role:
        lines.append(f"- **New Role:** {_escape_md_text(item.new_role)}")
    if item.company:
        lines.append(f"- **Company:** {_escape_md_text(item.company)}")
    pub_str = _format_published(item.published_at)
    if pub_str:
        lines.append(f"- **Published:** {pub_str}")
    lines.append(f"- **Summary:** {_escape_md_text(item.summary)}")
    lines.append(f"- **Sources:** {_format_sources(item.source_urls)}")
    lines.append(
        f"- **Verification Status:** {_format_verification_badge(item.needs_review, item.review_reasons)}"
    )
    return lines


def _render_hiring_item(item: StartupsHiringEditionItem) -> list[str]:
    lines = [f"### {_escape_md_text(item.company)}"]
    lines.append(f"- **Company:** {_escape_md_text(item.company)}")
    if item.stage:
        lines.append(f"- **Stage:** {_escape_md_text(item.stage)}")
    if item.notable_roles:
        roles_str = ", ".join(_escape_md_text(r) for r in item.notable_roles)
        lines.append(f"- **Notable Roles:** {roles_str}")
    if item.apply_or_source_url:
        lines.append(
            f"- **Application / Careers Link:** [{_escape_md_text(item.apply_or_source_url)}]({_escape_md_url(item.apply_or_source_url)})"
        )
    pub_str = _format_published(item.published_at)
    if pub_str:
        lines.append(f"- **Published:** {pub_str}")
    lines.append(f"- **Summary:** {_escape_md_text(item.summary)}")
    lines.append(f"- **Sources:** {_format_sources(item.source_urls)}")
    lines.append(
        f"- **Verification Status:** {_format_verification_badge(item.needs_review, item.review_reasons)}"
    )
    return lines


def _render_spotlight_item(item: CompanySpotlightEditionItem) -> list[str]:
    lines = [f"### {_escape_md_text(item.company)}"]
    lines.append(f"- **Company:** {_escape_md_text(item.company)}")
    lines.append(f"- **What They Do:** {_escape_md_text(item.what_they_do)}")
    lines.append(f"- **Why It Matters:** {_escape_md_text(item.why_it_matters)}")
    pub_str = _format_published(item.published_at)
    if pub_str:
        lines.append(f"- **Published:** {pub_str}")
    lines.append(f"- **Summary:** {_escape_md_text(item.summary)}")
    lines.append(f"- **Sources:** {_format_sources(item.source_urls)}")
    lines.append(
        f"- **Verification Status:** {_format_verification_badge(item.needs_review, item.review_reasons)}"
    )
    return lines


def render_edition_markdown(edition: EditionDocument) -> str:
    """Render a validated EditionDocument into a readable, safe Markdown digest."""
    title_clean = _escape_md_text(edition.title) or "AI News Intelligence — Daily Digest"
    generated_str = edition.generated_at.strftime("%Y-%m-%dT%H:%M:%SZ")

    out: list[str] = [
        f"# {title_clean}",
        "",
        f"- **Edition:** `{edition.edition_id}`",
        f"- **Date:** {edition.date}",
        f"- **Generated:** {generated_str}",
        f"- **Total Qualifying Stories:** {edition.total_stories}",
        "",
    ]

    # Section 1: Fundraising
    out.extend(["## 1. Fundraising", ""])
    if not edition.sections.fundraising:
        out.extend([EMPTY_SECTION_MESSAGE, ""])
    else:
        for item in edition.sections.fundraising:
            out.extend(_render_fundraising_item(item))
            out.append("")

    # Section 2: Talent / Leadership Moves
    out.extend(["## 2. Talent / Leadership Moves", ""])
    if not edition.sections.talent_leadership_moves:
        out.extend([EMPTY_SECTION_MESSAGE, ""])
    else:
        for item in edition.sections.talent_leadership_moves:
            out.extend(_render_talent_item(item))
            out.append("")

    # Section 3: Startups Hiring
    out.extend(["## 3. Startups Hiring", ""])
    if not edition.sections.startups_hiring:
        out.extend([EMPTY_SECTION_MESSAGE, ""])
    else:
        for item in edition.sections.startups_hiring:
            out.extend(_render_hiring_item(item))
            out.append("")

    # Section 4: Company Spotlight
    out.extend(["## 4. Company Spotlight", ""])
    if not edition.sections.company_spotlight:
        out.extend([EMPTY_SECTION_MESSAGE, ""])
    else:
        for item in edition.sections.company_spotlight:
            out.extend(_render_spotlight_item(item))
            out.append("")

    rendered = "\n".join(out)
    rendered = re.sub(r"\n{3,}", "\n\n", rendered).strip() + "\n"
    return rendered
