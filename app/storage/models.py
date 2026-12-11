"""SQLAlchemy ORM models for articles, story clusters, and ingestion runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class StoryClusterORM(Base):
    """Persisted group of articles covering the same event."""

    __tablename__ = "story_clusters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cluster_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    representative_title: Mapped[str] = mapped_column(String(512), nullable=False)
    representative_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    representative_clean_text: Mapped[str] = mapped_column(Text, nullable=False)
    article_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_names_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    source_urls_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    normalized_urls_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    published_dates_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    earliest_published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    latest_published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cluster_reason: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    articles: Mapped[list["ArticleORM"]] = relationship(
        "ArticleORM",
        back_populates="cluster",
        cascade="save-update, merge",
    )
    extraction: Mapped[Optional["StoryExtractionORM"]] = relationship(
        "StoryExtractionORM",
        back_populates="cluster",
        uselist=False,
    )


class ArticleORM(Base):
    """Persisted normalized article record."""

    __tablename__ = "articles"
    __table_args__ = (
        UniqueConstraint("normalized_url", "source_name", name="uq_article_normalized_url_source"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(2048), index=True, nullable=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    source_name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    clean_text: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(32), nullable=False, default="complete")
    author: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    duplicate_group: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    similarity_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    duplicate_reason: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    canonical_article_url: Mapped[Optional[str]] = mapped_column(String(2048), nullable=True)

    cluster_id: Mapped[Optional[str]] = mapped_column(
        String(64),
        ForeignKey("story_clusters.cluster_id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    cluster: Mapped[Optional["StoryClusterORM"]] = relationship("StoryClusterORM", back_populates="articles")


class IngestionRunORM(Base):
    """Persisted Phase 1 ingestion pipeline execution statistics."""

    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    trigger_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual", server_default="manual"
    )
    execution_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="success", server_default="success"
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_seconds: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0.0"
    )
    total_sources_configured: Mapped[int] = mapped_column(Integer, nullable=False)
    sources_enabled: Mapped[int] = mapped_column(Integer, nullable=False)
    sources_succeeded: Mapped[int] = mapped_column(Integer, nullable=False)
    sources_failed: Mapped[int] = mapped_column(Integer, nullable=False)
    total_items_fetched: Mapped[int] = mapped_column(Integer, nullable=False)
    valid_articles: Mapped[int] = mapped_column(Integer, nullable=False)
    invalid_articles: Mapped[int] = mapped_column(Integer, nullable=False)
    duplicate_articles_identified: Mapped[int] = mapped_column(Integer, nullable=False)
    duplicate_groups_merged: Mapped[int] = mapped_column(Integer, nullable=False)
    story_clusters_created: Mapped[int] = mapped_column(Integer, nullable=False)
    articles_saved: Mapped[int] = mapped_column(Integer, nullable=False)
    clusters_saved: Mapped[int] = mapped_column(Integer, nullable=False)
    error_details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source_results_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")


class StoryExtractionORM(Base):
    """Persisted Phase 2 structured extraction, verification, and ranking for a StoryCluster."""

    __tablename__ = "story_extractions"
    __table_args__ = (
        UniqueConstraint("story_cluster_id", name="uq_story_extraction_cluster_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    story_cluster_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("story_clusters.cluster_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False, default="extracted")
    category: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    extracted_data_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source_urls_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    review_reasons_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    unsupported_facts_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    verification_warnings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    checked_claims_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    rank_score: Mapped[float] = mapped_column(Float, index=True, nullable=False, default=0.0)
    recency_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    signal_quality_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ranking_reasons_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    extraction_model: Mapped[str] = mapped_column(String(128), nullable=False)
    extraction_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cluster_content_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    raw_model_response: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    cluster: Mapped["StoryClusterORM"] = relationship("StoryClusterORM", back_populates="extraction")


class ExtractionRunORM(Base):
    """Persisted Phase 2 extraction pipeline execution summary."""

    __tablename__ = "extraction_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    mock_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    total_clusters_available: Mapped[int] = mapped_column(Integer, nullable=False)
    clusters_processed: Mapped[int] = mapped_column(Integer, nullable=False)
    clusters_skipped_cached: Mapped[int] = mapped_column(Integer, nullable=False)
    irrelevant_clusters_filtered: Mapped[int] = mapped_column(Integer, nullable=False)
    extracted_count: Mapped[int] = mapped_column(Integer, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False)
    verified_count: Mapped[int] = mapped_column(Integer, nullable=False)
    needs_review_count: Mapped[int] = mapped_column(Integer, nullable=False)
    category_counts_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    thoughts_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    estimated_cost_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    usage_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unavailable", server_default="unavailable"
    )
    duration_seconds: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0.0"
    )


class EditionORM(Base):
    """Persisted Phase 3 generated news digest edition (JSON and Markdown)."""

    __tablename__ = "editions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    edition_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    edition_date: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    edition_json: Mapped[str] = mapped_column(Text, nullable=False)
    edition_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    total_stories: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    section_counts_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
