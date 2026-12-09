"""Deterministic recency and signal-quality ranking for extracted Phase 2 stories."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional

from app.extraction.schemas import (
    CompanySpotlightData,
    ExtractedStoryRecord,
    ExtractionCategory,
    FundraisingData,
    RankingResult,
    StartupsHiringData,
    TalentLeadershipMovesData,
)
from app.schemas.story import StoryCluster

_CATEGORY_BASE_SIGNAL: dict[ExtractionCategory, float] = {
    ExtractionCategory.FUNDRAISING: 24.0,
    ExtractionCategory.TALENT_LEADERSHIP_MOVES: 22.0,
    ExtractionCategory.STARTUPS_HIRING: 20.0,
    ExtractionCategory.COMPANY_SPOTLIGHT: 18.0,
    ExtractionCategory.IRRELEVANT: 0.0,
}


def resolve_cluster_published_at(cluster: StoryCluster) -> Optional[datetime]:
    """Resolve the authoritative Phase 1 publication timestamp without inventing missing dates."""
    if cluster.latest_published_at is not None:
        return cluster.latest_published_at
    if cluster.earliest_published_at is not None:
        return cluster.earliest_published_at
    valid = [a.published_at for a in cluster.articles if a.published_at is not None]
    return max(valid) if valid else None


def compute_recency_score(
    published_at: Optional[datetime],
    *,
    reference_time: Optional[datetime] = None,
) -> tuple[float, str]:
    """Compute a 0-40 recency score strictly from Phase 1 publication timestamps."""
    if published_at is None:
        return 10.0, "Missing publication date; conservative recency score (10.0/40)"

    now = reference_time or datetime.now(timezone.utc)
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=timezone.utc)
    age_hours = max(0.0, (now - published_at).total_seconds() / 3600.0)

    if age_hours <= 24.0:
        return 40.0, f"Published within 24h ({age_hours:.1f}h ago -> 40.0/40)"
    if age_hours <= 48.0:
        return 34.0, f"Published within 48h ({age_hours:.1f}h ago -> 34.0/40)"
    if age_hours <= 72.0:
        return 28.0, f"Published within 72h ({age_hours:.1f}h ago -> 28.0/40)"
    if age_hours <= 168.0:
        return 20.0, f"Published within 7 days ({age_hours / 24.0:.1f}d ago -> 20.0/40)"
    if age_hours <= 336.0:
        return 12.0, f"Published within 14 days ({age_hours / 24.0:.1f}d ago -> 12.0/40)"
    return 5.0, f"Older than 14 days ({age_hours / 24.0:.1f}d ago -> 5.0/40)"


def score_extraction(
    record: ExtractedStoryRecord,
    cluster: StoryCluster,
    *,
    reference_time: Optional[datetime] = None,
) -> RankingResult:
    """Compute deterministic explainable ranking metrics for a single extracted story."""
    if record.status != "extracted" or record.category == ExtractionCategory.IRRELEVANT:
        return RankingResult(
            rank_score=0.0,
            recency_score=0.0,
            signal_quality_score=0.0,
            ranking_reasons=[f"Excluded from editorial ranking (status={record.status})"],
        )

    published_at = record.published_at or resolve_cluster_published_at(cluster)
    recency_score, recency_reason = compute_recency_score(
        published_at, reference_time=reference_time
    )

    reasons: list[str] = [recency_reason]
    signal_score = _CATEGORY_BASE_SIGNAL.get(record.category, 15.0)
    reasons.append(f"Category base signal ({record.category.value}: +{signal_score:.1f})")

    # Multi-source corroboration bonus
    distinct_sources = max(1, len(cluster.source_names))
    if distinct_sources > 1:
        source_bonus = min(12.0, (distinct_sources - 1) * 6.0)
        signal_score += source_bonus
        reasons.append(f"Multi-source corroboration ({distinct_sources} sources: +{source_bonus:.1f})")

    if cluster.article_count > 1:
        article_bonus = min(6.0, (cluster.article_count - 1) * 3.0)
        signal_score += article_bonus
        reasons.append(f"Cluster article coverage ({cluster.article_count} articles: +{article_bonus:.1f})")

    # Field completeness score (up to +10.0)
    completeness_bonus = 0.0
    data = record.extracted_data
    if isinstance(data, FundraisingData):
        if data.amount:
            completeness_bonus += 4.0
        if data.round:
            completeness_bonus += 3.0
        if data.investors:
            completeness_bonus += 3.0
    elif isinstance(data, TalentLeadershipMovesData):
        if data.new_role:
            completeness_bonus += 5.0
        if data.previous_role:
            completeness_bonus += 5.0
    elif isinstance(data, StartupsHiringData):
        if data.notable_roles:
            completeness_bonus += 5.0
        if data.stage:
            completeness_bonus += 2.5
        if data.apply_or_source_url:
            completeness_bonus += 2.5
    elif isinstance(data, CompanySpotlightData):
        if len(data.what_they_do.split()) >= 8 and len(data.why_it_matters.split()) >= 8:
            completeness_bonus += 10.0
        else:
            completeness_bonus += 5.0

    signal_score += completeness_bonus
    reasons.append(f"Evidence completeness (+{completeness_bonus:.1f})")

    # Independent verification & review status adjustment
    verified = record.verification.verified if record.verification else False
    if verified and not record.needs_review:
        signal_score += 8.0
        reasons.append("Verified grounded extraction (+8.0)")
    elif not verified:
        signal_score -= 18.0
        reasons.append("Failed independent fact verification (-18.0)")
    elif record.needs_review:
        signal_score -= 10.0
        reasons.append("Flagged needs_review (-10.0)")

    clamped_signal = round(max(0.0, min(60.0, signal_score)), 2)
    total_rank = round(max(0.0, min(100.0, recency_score + clamped_signal)), 2)

    return RankingResult(
        rank_score=total_rank,
        recency_score=round(recency_score, 2),
        signal_quality_score=clamped_signal,
        ranking_reasons=reasons,
    )


def rank_extractions(
    records: Iterable[ExtractedStoryRecord],
    clusters_by_id: dict[str, StoryCluster],
    *,
    reference_time: Optional[datetime] = None,
) -> list[ExtractedStoryRecord]:
    """Score and deterministically sort extracted records by rank_score descending."""
    now = reference_time or datetime.now(timezone.utc)
    ranked: list[ExtractedStoryRecord] = []

    for record in records:
        cluster = clusters_by_id.get(record.story_cluster_id)
        if cluster is None:
            ranked.append(record)
            continue
        ranking = score_extraction(record, cluster, reference_time=now)
        ranked.append(record.model_copy(update={"ranking": ranking}))

    ranked.sort(
        key=lambda r: (
            -(r.ranking.rank_score if r.ranking else 0.0),
            -(r.published_at.timestamp() if r.published_at else 0.0),
            r.story_cluster_id,
        )
    )
    return ranked
