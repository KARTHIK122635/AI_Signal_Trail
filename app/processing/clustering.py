"""Deterministic event-level story clustering preserving all source attributions."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from typing import Iterable, Optional

from app.processing.deduplicator import (
    compute_article_similarity,
    has_conflicting_event_facts,
)
from app.processing.models import ClusteringResult
from app.schemas.article import ArticleRecord
from app.schemas.story import StoryCluster


def _cluster_sort_key(article: ArticleRecord) -> tuple:
    max_dt = datetime.max.replace(tzinfo=timezone.utc)
    return (
        article.published_at or max_dt,
        -len(article.clean_text),
        article.normalized_url,
        article.source_name,
    )


def _deterministic_cluster_id(members: list[ArticleRecord]) -> str:
    keys = sorted({f"{m.normalized_url}|{m.source_name}" for m in members})
    digest = hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()[:16]
    return f"cluster-{digest}"


def _unique_preserving_order(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for val in values:
        if val not in seen:
            seen.add(val)
            ordered.append(val)
    return ordered


class StoryClusterer:
    """Groups articles covering the same real-world event into deterministic StoryClusters."""

    def __init__(
        self,
        *,
        title_threshold: float = 58.0,
        combined_threshold: float = 56.0,
        max_time_gap_days: float = 14.0,
        same_source_max_gap_hours: float = 12.0,
        same_source_min_combined: float = 78.0,
    ) -> None:
        self.title_threshold = title_threshold
        self.combined_threshold = combined_threshold
        self.max_time_gap_days = max_time_gap_days
        self.same_source_max_gap_hours = same_source_max_gap_hours
        self.same_source_min_combined = same_source_min_combined

    def _can_join_cluster(
        self,
        candidate: ArticleRecord,
        cluster_members: list[ArticleRecord],
    ) -> tuple[bool, str]:
        """Determine whether candidate describes the same event as an existing cluster."""
        # If deduplicator already linked them to the same duplicate group, always cluster together
        if candidate.duplicate_group and any(
            m.duplicate_group == candidate.duplicate_group for m in cluster_members
        ):
            return True, f"Shared duplicate group ({candidate.duplicate_group})"

        # Guard against transitive drift by verifying no factual conflict with cluster anchor
        if cluster_members and has_conflicting_event_facts(candidate, cluster_members[0]) is not None:
            return False, "Conflicting event facts with cluster representative"

        # Single-outlet separation policy: distinct URLs from the same publisher on different
        # dates/cycles are kept separate unless they are duplicates or very high similarity.
        same_source_only = bool(cluster_members) and all(
            m.source_name == candidate.source_name for m in cluster_members
        )

        best_reason: Optional[str] = None
        best_score = -1.0

        for member in cluster_members:
            if candidate.normalized_url == member.normalized_url:
                return True, "Identical normalized URL"

            # Guard against grouping articles separated by weeks
            if candidate.published_at is not None and member.published_at is not None:
                gap_seconds = abs((candidate.published_at - member.published_at).total_seconds())
                gap_days = gap_seconds / 86400.0
                if gap_days > self.max_time_gap_days:
                    continue
                if same_source_only and (gap_seconds / 3600.0) > self.same_source_max_gap_hours:
                    continue

            # Guard against merging distinct events involving the same company
            if has_conflicting_event_facts(candidate, member) is not None:
                continue

            combined_score, title_sim, text_sim = compute_article_similarity(candidate, member)

            if same_source_only and combined_score < self.same_source_min_combined:
                continue

            both_have_body = (
                len(candidate.clean_text.split()) >= 8 and len(member.clean_text.split()) >= 8
            )
            body_ok = text_sim >= 35.0 if both_have_body else (text_sim >= 35.0 or title_sim >= 78.0)
            title_match = title_sim >= self.title_threshold and body_ok
            combined_match = combined_score >= self.combined_threshold and text_sim >= 35.0

            if combined_match or title_match:
                if combined_score > best_score:
                    best_score = combined_score
                    best_reason = (
                        f"Event similarity with '{member.title[:60]}' "
                        f"(combined={combined_score:.1f}, title={title_sim:.1f}, text={text_sim:.1f})"
                    )

        if best_reason is not None:
            return True, best_reason
        return False, "Distinct event"

    def cluster(self, articles: Iterable[ArticleRecord]) -> ClusteringResult:
        """Group articles into deterministic StoryClusters preserving every source link."""
        ordered = sorted(articles, key=_cluster_sort_key)
        raw_clusters: list[tuple[list[ArticleRecord], list[str]]] = []

        for article in ordered:
            best_cluster_idx: Optional[int] = None
            best_match_reason = ""
            best_match_score = -1.0

            for idx, (members, _) in enumerate(raw_clusters):
                matches, reason = self._can_join_cluster(article, members)
                if matches:
                    # Prefer cluster with highest similarity to representative
                    rep_combined, rep_title, _ = compute_article_similarity(article, members[0])
                    score = max(rep_combined, rep_title)
                    if article.normalized_url == members[0].normalized_url or (
                        article.duplicate_group and article.duplicate_group == members[0].duplicate_group
                    ):
                        score = 100.0
                    if score > best_match_score:
                        best_match_score = score
                        best_cluster_idx = idx
                        best_match_reason = reason

            if best_cluster_idx is not None:
                raw_clusters[best_cluster_idx][0].append(article)
                raw_clusters[best_cluster_idx][1].append(best_match_reason)
            else:
                raw_clusters.append(([article], ["Primary event cluster"]))

        story_clusters: list[StoryCluster] = []
        for members, reasons in raw_clusters:
            # Pick richest canonical/earliest article as representative
            representative = sorted(
                members,
                key=lambda a: (
                    a.is_duplicate,
                    -len(a.clean_text),
                    a.published_at or datetime.max.replace(tzinfo=timezone.utc),
                    a.normalized_url,
                ),
            )[0]

            valid_dates = [m.published_at for m in members if m.published_at is not None]
            earliest = min(valid_dates) if valid_dates else None
            latest = max(valid_dates) if valid_dates else None

            cluster_reason = (
                reasons[-1]
                if len(members) > 1
                else "Single-article event cluster"
            )

            story_clusters.append(
                StoryCluster(
                    cluster_id=_deterministic_cluster_id(members),
                    representative_title=representative.title,
                    representative_url=representative.url,
                    representative_clean_text=representative.clean_text,
                    article_count=len(members),
                    source_names=_unique_preserving_order(m.source_name for m in members),
                    source_urls=_unique_preserving_order(m.url for m in members),
                    normalized_urls=_unique_preserving_order(m.normalized_url for m in members),
                    published_dates=[m.published_at for m in members],
                    earliest_published_at=earliest,
                    latest_published_at=latest,
                    articles=members,
                    cluster_reason=cluster_reason,
                )
            )

        # Sort clusters deterministically by latest publication date desc, then cluster_id
        min_dt = datetime.min.replace(tzinfo=timezone.utc)
        story_clusters.sort(
            key=lambda c: (c.latest_published_at or min_dt, c.cluster_id),
            reverse=True,
        )

        multi_source = sum(1 for c in story_clusters if len(c.source_names) > 1 or c.article_count > 1)
        return ClusteringResult(
            clusters=story_clusters,
            total_clusters=len(story_clusters),
            multi_source_clusters=multi_source,
        )
