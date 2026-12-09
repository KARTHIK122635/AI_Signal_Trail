"""Internal data models for text cleaning, URL normalization, deduplication, and clustering."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.article import ArticleRecord
from app.schemas.story import StoryCluster


class CleanedTextResult(BaseModel):
    """Output of HTML/text extraction and whitespace normalization."""

    clean_text: str
    paragraphs: list[str] = Field(default_factory=list)
    extraction_method: str
    extraction_status: Literal["complete", "partial", "fallback"]
    word_count: int = 0


class NormalizedURLResult(BaseModel):
    """Output of URL canonicalization preserving original and normalized URLs."""

    original_url: str
    normalized_url: str
    removed_params: list[str] = Field(default_factory=list)
    preserved_params: list[str] = Field(default_factory=list)
    scheme: str
    host: str
    path: str


class DuplicateEvaluation(BaseModel):
    """Explainable decision record for comparing a candidate article against a canonical group."""

    is_duplicate: bool
    duplicate_group: str
    canonical_article_url: str
    similarity_score: float = Field(..., ge=0.0, le=100.0)
    title_similarity: float = Field(..., ge=0.0, le=100.0)
    text_similarity: float = Field(..., ge=0.0, le=100.0)
    duplicate_reason: str


class DeduplicationResult(BaseModel):
    """Result of running deduplication across a batch of validated articles."""

    articles: list[ArticleRecord] = Field(default_factory=list)
    canonical_articles: list[ArticleRecord] = Field(default_factory=list)
    duplicate_groups: dict[str, list[str]] = Field(default_factory=dict)
    duplicate_articles_identified: int = 0
    duplicate_groups_merged: int = 0


class ClusteringResult(BaseModel):
    """Result of deterministic event-level story clustering."""

    clusters: list[StoryCluster] = Field(default_factory=list)
    total_clusters: int = 0
    multi_source_clusters: int = 0
