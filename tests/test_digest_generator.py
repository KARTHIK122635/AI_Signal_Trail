"""Tests for Phase 3 DigestGenerator eligibility, grouping, deduplication, ordering, and error handling."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.digest.generator import DigestGenerator
from app.extraction.schemas import (
    CompanySpotlightData,
    ExtractedStoryRecord,
    ExtractionCategory,
    FundraisingData,
    RankingResult,
    StartupsHiringData,
    TalentLeadershipMovesData,
    VerificationResult,
)
from app.schemas.article import ArticleRecord, compute_content_hash
from app.schemas.story import StoryCluster


def _cluster(cluster_id: str, title: str, text: str, urls: list[str], pub: datetime | None) -> StoryCluster:
    articles = [
        ArticleRecord(
            title=title,
            url=u,
            normalized_url=u,
            published_at=pub,
            source_name=f"Source {i + 1}",
            clean_text=text,
            fetched_at=datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc),
            content_hash=compute_content_hash(title, text),
        )
        for i, u in enumerate(urls)
    ]
    return StoryCluster(
        cluster_id=cluster_id,
        representative_title=title,
        representative_url=urls[0],
        representative_clean_text=text,
        article_count=len(articles),
        source_names=[a.source_name for a in articles],
        source_urls=list(urls),
        normalized_urls=list(urls),
        published_dates=[pub for _ in urls],
        earliest_published_at=pub,
        latest_published_at=pub,
        articles=articles,
        cluster_reason="Test",
    )


def _record(
    cluster_id: str,
    category: ExtractionCategory,
    data,
    urls: list[str],
    rank_score: float,
    *,
    status: str = "extracted",
    verified: bool = True,
    needs_review: bool = False,
    review_reasons: list[str] | None = None,
    published_at: datetime | None = None,
) -> ExtractedStoryRecord:
    return ExtractedStoryRecord(
        story_cluster_id=cluster_id,
        status=status,  # type: ignore[arg-type]
        category=category,
        extracted_data=data,
        source_urls=urls,
        confidence=0.92,
        needs_review=needs_review,
        review_reasons=review_reasons or [],
        extraction_model="gemini-3.5-flash",
        published_at=published_at,
        verification=VerificationResult(
            verified=verified,
            needs_review=needs_review,
            review_reasons=review_reasons or [],
        ),
        ranking=RankingResult(rank_score=rank_score, recency_score=40.0, signal_quality_score=max(0.0, rank_score - 40.0)),
    )


def test_digest_groups_all_four_categories_excludes_invalid_and_preserves_review_status() -> None:
    now = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    t1 = now - timedelta(hours=2)
    t2 = now - timedelta(hours=5)

    c_fund_high = _cluster(
        "c-fund-1",
        "VectorScale raises $25M Series B",
        "VectorScale raised $25M led by Sequoia Capital.",
        ["https://s1.example.com/vs", "https://s2.example.com/vs"],
        t1,
    )
    c_fund_rev = _cluster(
        "c-fund-2",
        "NovaCompute Series B conflict",
        "NovaCompute raised Series B led by Lightspeed.",
        ["https://s1.example.com/nc"],
        t2,
    )
    c_talent = _cluster(
        "c-talent-1",
        "VectorScale appoints Dr. Elena Vance",
        "VectorScale appointed Dr. Elena Vance as Chief Technology Officer.",
        ["https://s1.example.com/cto"],
        t1,
    )
    c_hiring = _cluster(
        "c-hiring-1",
        "HyperGrid AI hiring engineers",
        "HyperGrid AI is actively hiring ML Compiler Engineers.",
        ["https://s1.example.com/hire"],
        t2,
    )
    c_spot = _cluster(
        "c-spot-1",
        "Anthropic blocks encryption vulnerability probes",
        "Anthropic restricted Claude against encryption research.",
        ["https://s1.example.com/anthro", "https://s2.example.com/anthro"],
        t1,
    )

    records = [
        # Lower rank placed first intentionally to verify ranking sort order
        _record(
            "c-fund-2",
            ExtractionCategory.FUNDRAISING,
            FundraisingData(company="NovaCompute", round="Series B", amount=None, investors=["Lightspeed"], summary="NovaCompute raised Series B."),
            c_fund_rev.source_urls,
            69.0,
            verified=True,
            needs_review=True,
            review_reasons=["Conflicting amounts reported across sources"],
            published_at=t2,
        ),
        _record(
            "c-fund-1",
            ExtractionCategory.FUNDRAISING,
            FundraisingData(company="VectorScale", round="Series B", amount="$25M", investors=["Sequoia Capital"], summary="VectorScale raised $25M Series B."),
            c_fund_high.source_urls,
            91.0,
            verified=True,
            needs_review=False,
            published_at=t1,
        ),
        # Failed factual verification -> MUST be excluded from published edition!
        _record(
            "c-bad-verify",
            ExtractionCategory.FUNDRAISING,
            FundraisingData(company="Thrive", round=None, amount="$35M", investors=["a16z"], summary="Thrive hallucinated."),
            ["https://s1.example.com/thrive"],
            79.0,
            verified=False,
            needs_review=True,
            review_reasons=["Investor-as-company role mismatch"],
            published_at=t1,
        ),
        # Duplicate of c-fund-1 via identical URLs / signature -> MUST be excluded!
        _record(
            "c-fund-dup",
            ExtractionCategory.FUNDRAISING,
            FundraisingData(company="VectorScale", round="Series B", amount="$25M", investors=["Sequoia Capital"], summary="VectorScale raised $25M Series B."),
            ["https://s1.example.com/vs?utm_source=rss", "https://s2.example.com/vs"],
            80.0,
            verified=True,
            needs_review=False,
            published_at=t2,
        ),
        # Irrelevant -> MUST be excluded!
        _record(
            "c-irr",
            ExtractionCategory.IRRELEVANT,
            None,
            ["https://s1.example.com/irr"],
            0.0,
            status="irrelevant",
            verified=True,
            needs_review=False,
        ),
        _record(
            "c-talent-1",
            ExtractionCategory.TALENT_LEADERSHIP_MOVES,
            TalentLeadershipMovesData(
                person="Dr. Elena Vance",
                previous_role="VP at CloudCore",
                new_role="Chief Technology Officer",
                summary="VectorScale appointed Dr. Elena Vance as Chief Technology Officer.",
            ),
            c_talent.source_urls,
            80.0,
            published_at=t1,
        ),
        _record(
            "c-hiring-1",
            ExtractionCategory.STARTUPS_HIRING,
            StartupsHiringData(
                company="HyperGrid AI",
                stage="Seed",
                notable_roles=["ML Compiler Engineer"],
                apply_or_source_url="https://hypergrid.example.com/careers",
            ),
            c_hiring.source_urls,
            78.0,
            published_at=t2,
        ),
        _record(
            "c-spot-1",
            ExtractionCategory.COMPANY_SPOTLIGHT,
            CompanySpotlightData(
                company="Anthropic",
                what_they_do="Develops Claude AI models with safety guardrails.",
                why_it_matters="Protects internet cryptography from automated AI abuse.",
            ),
            c_spot.source_urls,
            85.0,
            published_at=t1,
        ),
    ]

    clusters_map = {c.cluster_id: c for c in [c_fund_high, c_fund_rev, c_talent, c_hiring, c_spot]}
    gen = DigestGenerator()
    edition, markdown, stats = gen.build_edition(
        records,
        edition_id="edition-2026-12-10-001",
        clusters_by_id=clusters_map,
        generated_at=now,
    )

    assert edition.total_stories == 5
    assert edition.section_counts.model_dump() == {
        "fundraising": 2,
        "talent_leadership_moves": 1,
        "startups_hiring": 1,
        "company_spotlight": 1,
    }
    # Higher rank item first in Fundraising, exact URLs retained, review status preserved
    assert [f.company for f in edition.sections.fundraising] == ["VectorScale", "NovaCompute"]
    assert edition.sections.fundraising[0].source_urls == c_fund_high.source_urls
    assert edition.sections.fundraising[0].verification_status == "verified"
    assert edition.sections.fundraising[1].needs_review is True
    assert edition.sections.fundraising[1].verification_status == "needs_review"

    # Company inferred safely from grounded summary/cluster for talent move
    assert edition.sections.talent_leadership_moves[0].company == "VectorScale"
    assert edition.sections.startups_hiring[0].summary.startswith("HyperGrid AI (Seed)")
    assert edition.sections.company_spotlight[0].summary == "Develops Claude AI models with safety guardrails."

    # Bad verification, duplicate, and irrelevant stories excluded cleanly
    assert stats.stories_excluded == 3
    assert stats.excluded_reasons["failed_verification"] == 1
    assert stats.excluded_reasons["duplicate_source_urls"] == 1
    assert stats.excluded_reasons["status_irrelevant"] == 1
    assert "Thrive" not in markdown


def test_digest_handles_zero_stories_empty_sections_and_corrupt_records_safely() -> None:
    now = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    gen = DigestGenerator()

    # Zero stories -> valid edition with all 4 keys empty
    empty_ed, empty_md, empty_stats = gen.build_edition([], edition_id="edition-2026-12-10-001", generated_at=now)
    assert empty_ed.total_stories == 0
    assert empty_ed.section_counts.model_dump() == {
        "fundraising": 0,
        "talent_leadership_moves": 0,
        "startups_hiring": 0,
        "company_spotlight": 0,
    }
    assert empty_stats.stories_selected == 0
    assert "No qualifying stories in this edition." in empty_md

    # Partial category mismatch / incomplete payload does not crash digest assembly
    mismatched = ExtractedStoryRecord(
        story_cluster_id="bad-mismatch",
        status="extracted",
        category=ExtractionCategory.FUNDRAISING,
        # Wrong typed payload for FUNDRAISING
        extracted_data=CompanySpotlightData(company="Foo", what_they_do="Bar", why_it_matters="Baz"),
        source_urls=["https://example.com/foo"],
        confidence=0.9,
        needs_review=False,
        extraction_model="gemini-3.5-flash",
        verification=VerificationResult(verified=True, needs_review=False),
        ranking=RankingResult(rank_score=70.0, recency_score=40.0, signal_quality_score=30.0),
    )
    safe_ed, _, safe_stats = gen.build_edition([mismatched], edition_id="edition-2026-12-10-002", generated_at=now)
    assert safe_ed.total_stories == 0
    assert safe_stats.excluded_reasons["category_payload_mismatch"] == 1
