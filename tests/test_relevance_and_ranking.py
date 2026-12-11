"""Tests for off-topic relevance filtering and deterministic recency/signal ranking."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.extraction.relevance_filter import evaluate_cluster_relevance
from app.extraction.schemas import (
    ExtractedStoryRecord,
    ExtractionCategory,
    FundraisingData,
    StartupsHiringData,
    VerificationResult,
)
from app.ranking.ranker import rank_extractions
from app.schemas.article import ArticleRecord, compute_content_hash
from app.schemas.story import StoryCluster


def _cluster(
    cluster_id: str,
    title: str,
    text: str,
    published_at: datetime | None,
    source_count: int = 1,
) -> StoryCluster:
    articles = []
    for idx in range(source_count):
        url = f"https://source{idx + 1}.example.com/{cluster_id}"
        articles.append(
            ArticleRecord(
                title=title,
                url=url,
                normalized_url=url,
                published_at=published_at,
                source_name=f"Source {idx + 1}",
                clean_text=text,
                fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
                content_hash=compute_content_hash(title, text),
            )
        )
    return StoryCluster(
        cluster_id=cluster_id,
        representative_title=title,
        representative_url=articles[0].url,
        representative_clean_text=text,
        article_count=len(articles),
        source_names=[a.source_name for a in articles],
        source_urls=[a.url for a in articles],
        normalized_urls=[a.normalized_url for a in articles],
        published_dates=[a.published_at for a in articles],
        earliest_published_at=published_at,
        latest_published_at=published_at,
        articles=articles,
        cluster_reason="Test",
    )


def test_relevance_filter_retains_startup_stories_and_drops_off_topic() -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    funding = _cluster("c1", "Startup X raises $20M Series B", "Startup X raised $20M in funding.", now)
    leadership = _cluster("c2", "Startup X appoints new CTO", "Startup X hired Jane Doe as CTO.", now)
    hiring = _cluster("c3", "Startup X hiring Backend Engineers", "Startup X has open software engineer roles.", now)
    gossip = _cluster(
        "c4",
        "Celebrity red carpet fashion steals film festival box office",
        "Fans watched celebrity stars at the movie review premiere and Grammy party.",
        now,
    )

    assert evaluate_cluster_relevance(funding).is_relevant is True
    assert evaluate_cluster_relevance(leadership).is_relevant is True
    assert evaluate_cluster_relevance(hiring).is_relevant is True
    gossip_res = evaluate_cluster_relevance(gossip)
    assert gossip_res.is_relevant is False
    assert "Off-topic" in gossip_res.reason


def test_ranking_is_deterministic_favors_recency_and_signal_and_handles_missing_dates() -> None:
    ref = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)

    c_new_fund = _cluster("c_new", "Acme raises $25M Series B", "Acme raised $25M led by Sequoia.", ref - timedelta(hours=4), source_count=2)
    c_old_fund = _cluster("c_old", "Beta raises $25M Series B", "Beta raised $25M led by Sequoia.", ref - timedelta(days=10), source_count=2)
    c_missing_date = _cluster("c_nodate", "Gamma hiring ML Engineers", "Gamma is hiring ML Engineers.", None, source_count=1)

    rec_new = ExtractedStoryRecord(
        story_cluster_id="c_new",
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(company="Acme", round="Series B", amount="$25M", investors=["Sequoia"], summary="Acme raised $25M."),
        source_urls=c_new_fund.source_urls,
        confidence=0.92,
        needs_review=False,
        extraction_model="gemini-3.5-flash",
        published_at=c_new_fund.latest_published_at,
        verification=VerificationResult(verified=True, needs_review=False),
    )
    rec_old = rec_new.model_copy(
        update={
            "story_cluster_id": "c_old",
            "source_urls": c_old_fund.source_urls,
            "published_at": c_old_fund.latest_published_at,
        }
    )
    rec_nodate = ExtractedStoryRecord(
        story_cluster_id="c_nodate",
        category=ExtractionCategory.STARTUPS_HIRING,
        extracted_data=StartupsHiringData(company="Gamma", stage=None, notable_roles=["ML Engineer"], apply_or_source_url=c_missing_date.source_urls[0]),
        source_urls=c_missing_date.source_urls,
        confidence=0.88,
        needs_review=False,
        extraction_model="gemini-3.5-flash",
        published_at=None,
        verification=VerificationResult(verified=True, needs_review=False),
    )

    clusters_map = {c_new_fund.cluster_id: c_new_fund, c_old_fund.cluster_id: c_old_fund, c_missing_date.cluster_id: c_missing_date}

    ranked_forward = rank_extractions([rec_old, rec_nodate, rec_new], clusters_map, reference_time=ref)
    ranked_reverse = rank_extractions([rec_new, rec_nodate, rec_old], clusters_map, reference_time=ref)

    assert [r.story_cluster_id for r in ranked_forward] == ["c_new", "c_old", "c_nodate"]
    assert [r.story_cluster_id for r in ranked_reverse] == ["c_new", "c_old", "c_nodate"]
    assert ranked_forward[0].ranking.rank_score > ranked_forward[1].ranking.rank_score
    assert ranked_forward[2].ranking.recency_score == 10.0
