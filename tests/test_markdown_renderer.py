"""Tests for Phase 3 Markdown digest renderer formatting, links, escaping, and empty states."""

from __future__ import annotations

from datetime import datetime, timezone

from app.digest.markdown_renderer import EMPTY_SECTION_MESSAGE, render_edition_markdown
from app.schemas.edition import (
    CompanySpotlightEditionItem,
    EditionDocument,
    EditionSectionCounts,
    EditionSections,
    FundraisingEditionItem,
)


def test_markdown_renderer_sections_links_escaping_and_empty_messages() -> None:
    ed = EditionDocument(
        edition_id="edition-2026-12-10-001",
        generated_at=datetime(2026, 12, 10, 1, 30, tzinfo=timezone.utc),
        date="2026-12-10",
        title="AI News Intelligence — Daily Digest",
        total_stories=2,
        section_counts=EditionSectionCounts(
            fundraising=1,
            talent_leadership_moves=0,
            startups_hiring=0,
            company_spotlight=1,
        ),
        sections=EditionSections(
            fundraising=[
                FundraisingEditionItem(
                    company="NovaCompute [Labs]",
                    round=None,
                    amount=None,
                    investors=[],
                    summary="NovaCompute raised Series B [terms undisclosed].",
                    source_urls=["https://example.com/news/nova_(round)"],
                    published_at=None,
                    needs_review=True,
                    verification_status="needs_review",
                    review_reasons=["Conflicting amounts across sources"],
                )
            ],
            talent_leadership_moves=[],
            startups_hiring=[],
            company_spotlight=[
                CompanySpotlightEditionItem(
                    company="Anthropic",
                    what_they_do="Builds Claude models.",
                    why_it_matters="Protects encryption standards.",
                    summary="Builds Claude models.",
                    source_urls=["https://techcrunch.com/2026/12/08/anthropic-encryption"],
                    published_at=datetime(2026, 12, 8, 21, 31, tzinfo=timezone.utc),
                    needs_review=False,
                    verification_status="verified",
                )
            ],
        ),
    )

    md = render_edition_markdown(ed)
    assert "# AI News Intelligence — Daily Digest" in md
    assert "## 1. Fundraising" in md
    assert "## 2. Talent / Leadership Moves" in md
    assert "## 3. Startups Hiring" in md
    assert "## 4. Company Spotlight" in md

    # Empty sections must display explicit fallback message (2 empty sections)
    assert md.count(EMPTY_SECTION_MESSAGE) == 2

    # Escaping preserves valid links cleanly without crashing on None optional fields
    assert r"NovaCompute \[Labs\]" in md
    assert "(https://example.com/news/nova_%28round%29)" in md
    assert "[techcrunch.com: anthropic-encryption](https://techcrunch.com/2026/12/08/anthropic-encryption)" in md

    # Verification vs needs_review visibly distinguished
    assert "Needs Review (Conflicting amounts across sources)" in md
    assert "Verified (grounded against source articles)" in md
