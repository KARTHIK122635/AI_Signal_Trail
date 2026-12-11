"""Pydantic schemas for story clusters and ingestion run summaries."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.article import ArticleRecord


class StoryCluster(BaseModel):
    """A group of articles covering the same underlying real-world event."""

    cluster_id: str = Field(..., min_length=1)
    representative_title: str = Field(..., min_length=1)
    representative_url: str = Field(..., min_length=1)
    representative_clean_text: str = Field(..., min_length=1)
    article_count: int = Field(..., ge=1)
    source_names: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    normalized_urls: list[str] = Field(default_factory=list)
    published_dates: list[Optional[datetime]] = Field(default_factory=list)
    earliest_published_at: Optional[datetime] = None
    latest_published_at: Optional[datetime] = None
    articles: list[ArticleRecord] = Field(default_factory=list)
    cluster_reason: str = Field(..., min_length=1)


class SourceFetchStats(BaseModel):
    """Execution outcome for a single configured news source."""

    source_name: str
    source_url: str
    source_type: str
    status: Literal["success", "failed", "skipped"]
    items_fetched: int = 0
    error_message: Optional[str] = None
    duration_ms: float = 0.0


class IngestionRunSummary(BaseModel):
    """Comprehensive execution summary for an end-to-end Phase 1 pipeline run."""

    run_id: str
    trigger_type: Literal["manual", "scheduled"] = "manual"
    execution_status: Literal["running", "success", "partial_success", "failed"] = "success"
    started_at: datetime
    completed_at: datetime
    duration_seconds: float = 0.0
    total_sources_configured: int
    sources_enabled: int
    sources_succeeded: int
    sources_failed: int
    total_items_fetched: int
    valid_articles: int
    invalid_articles: int
    duplicate_articles_identified: int
    duplicate_groups_merged: int
    story_clusters_created: int
    articles_saved: int
    clusters_saved: int
    error_details: Optional[str] = None
    source_results: list[SourceFetchStats] = Field(default_factory=list)
