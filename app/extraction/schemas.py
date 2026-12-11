"""Strict Pydantic schemas for Phase 2 category extraction, verification, and ranking."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
from typing import Any, Literal, Optional, Union
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.article import parse_datetime_to_utc
from app.schemas.story import StoryCluster


class ExtractionCategory(str, Enum):
    """Supported Phase 2 editorial classification categories plus internal IRRELEVANT."""

    FUNDRAISING = "FUNDRAISING"
    TALENT_LEADERSHIP_MOVES = "TALENT_LEADERSHIP_MOVES"
    STARTUPS_HIRING = "STARTUPS_HIRING"
    COMPANY_SPOTLIGHT = "COMPANY_SPOTLIGHT"
    IRRELEVANT = "IRRELEVANT"


EDITORIAL_CATEGORIES: frozenset[ExtractionCategory] = frozenset(
    {
        ExtractionCategory.FUNDRAISING,
        ExtractionCategory.TALENT_LEADERSHIP_MOVES,
        ExtractionCategory.STARTUPS_HIRING,
        ExtractionCategory.COMPANY_SPOTLIGHT,
    }
)


_NULL_PLACEHOLDERS: frozenset[str] = frozenset(
    {"none", "null", "n/a", "na", "not specified", "unspecified", "unknown", "undisclosed", "not disclosed"}
)


def _clean_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = " ".join(str(value).split()).strip()
    if not text or text.casefold() in _NULL_PLACEHOLDERS:
        return None
    return text


def _clean_required_str(value: Any, field_name: str) -> str:
    cleaned = _clean_optional_str(value)
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string.")
    return cleaned


def _clean_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("Expected a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError("List items must be strings.")
        norm = " ".join(item.split()).strip()
        if norm and norm.casefold() not in seen:
            seen.add(norm.casefold())
            cleaned.append(norm)
    return cleaned


class FundraisingData(BaseModel):
    """Structured extraction schema for Fundraising stories."""

    model_config = ConfigDict(extra="forbid")

    company: str = Field(..., min_length=1)
    round: Optional[str] = None
    amount: Optional[str] = None
    investors: list[str] = Field(default_factory=list)
    summary: str = Field(..., min_length=1)

    @field_validator("company", "summary", mode="before")
    @classmethod
    def validate_required(cls, value: Any, info: Any) -> str:
        return _clean_required_str(value, info.field_name)

    @field_validator("round", "amount", mode="before")
    @classmethod
    def validate_optional(cls, value: Any) -> Optional[str]:
        return _clean_optional_str(value)

    @field_validator("investors", mode="before")
    @classmethod
    def validate_investors(cls, value: Any) -> list[str]:
        return _clean_str_list(value)


class TalentLeadershipMovesData(BaseModel):
    """Structured extraction schema for Talent / Leadership Moves stories."""

    model_config = ConfigDict(extra="forbid")

    person: str = Field(..., min_length=1)
    previous_role: Optional[str] = None
    new_role: Optional[str] = None
    summary: str = Field(..., min_length=1)

    @field_validator("person", "summary", mode="before")
    @classmethod
    def validate_required(cls, value: Any, info: Any) -> str:
        return _clean_required_str(value, info.field_name)

    @field_validator("previous_role", "new_role", mode="before")
    @classmethod
    def validate_optional(cls, value: Any) -> Optional[str]:
        return _clean_optional_str(value)


class StartupsHiringData(BaseModel):
    """Structured extraction schema for Startups Hiring stories."""

    model_config = ConfigDict(extra="forbid")

    company: str = Field(..., min_length=1)
    stage: Optional[str] = None
    notable_roles: list[str] = Field(default_factory=list)
    apply_or_source_url: Optional[str] = None

    @field_validator("company", mode="before")
    @classmethod
    def validate_company(cls, value: Any) -> str:
        return _clean_required_str(value, "company")

    @field_validator("stage", mode="before")
    @classmethod
    def validate_stage(cls, value: Any) -> Optional[str]:
        return _clean_optional_str(value)

    @field_validator("notable_roles", mode="before")
    @classmethod
    def validate_roles(cls, value: Any) -> list[str]:
        return _clean_str_list(value)

    @field_validator("apply_or_source_url", mode="before")
    @classmethod
    def validate_url(cls, value: Any) -> Optional[str]:
        cleaned = _clean_optional_str(value)
        if cleaned is None:
            return None
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"apply_or_source_url must be a valid http/https URL: {value!r}")
        return cleaned


class CompanySpotlightData(BaseModel):
    """Structured extraction schema for rich multi-source Company Spotlight stories."""

    model_config = ConfigDict(extra="forbid")

    company: str = Field(..., min_length=1)
    what_they_do: str = Field(..., min_length=1)
    why_it_matters: str = Field(..., min_length=1)

    @field_validator("company", "what_they_do", "why_it_matters", mode="before")
    @classmethod
    def validate_required(cls, value: Any, info: Any) -> str:
        return _clean_required_str(value, info.field_name)


ExtractedDataUnion = Union[
    FundraisingData,
    TalentLeadershipMovesData,
    StartupsHiringData,
    CompanySpotlightData,
]

CATEGORY_SCHEMA_MAP: dict[ExtractionCategory, type[BaseModel]] = {
    ExtractionCategory.FUNDRAISING: FundraisingData,
    ExtractionCategory.TALENT_LEADERSHIP_MOVES: TalentLeadershipMovesData,
    ExtractionCategory.STARTUPS_HIRING: StartupsHiringData,
    ExtractionCategory.COMPANY_SPOTLIGHT: CompanySpotlightData,
}


class RawLLMExtractionPayload(BaseModel):
    """Raw structured JSON payload expected from Google Gemini."""

    model_config = ConfigDict(extra="forbid")

    category: ExtractionCategory
    confidence: float = Field(..., ge=0.0, le=1.0)
    reasoning: Optional[str] = None
    extracted_data: Optional[dict[str, Any]] = None

    def validate_typed_data(self) -> Optional[ExtractedDataUnion]:
        """Validate extracted_data against the category-specific Pydantic schema."""
        if self.category == ExtractionCategory.IRRELEVANT:
            return None
        if not isinstance(self.extracted_data, dict):
            raise ValueError(
                f"extracted_data must be an object for category {self.category.value}"
            )
        model_cls = CATEGORY_SCHEMA_MAP[self.category]
        return model_cls.model_validate(self.extracted_data)  # type: ignore[return-value]


class GeminiStructuredOutputSchema(BaseModel):
    """Typed Pydantic schema passed to Gemini structured JSON output."""

    model_config = ConfigDict(extra="forbid")

    category: ExtractionCategory
    confidence: float = Field(..., ge=0.0, le=1.0)
    reasoning: Optional[str] = None
    extracted_data: Optional[ExtractedDataUnion] = None


class VerificationResult(BaseModel):
    """Independent deterministic fact verification output."""

    verified: bool
    unsupported_facts: list[str] = Field(default_factory=list)
    verification_warnings: list[str] = Field(default_factory=list)
    needs_review: bool
    review_reasons: list[str] = Field(default_factory=list)
    checked_claims: dict[str, bool] = Field(default_factory=dict)


class RankingResult(BaseModel):
    """Explainable deterministic ranking scores based on Phase 1 recency and signal quality."""

    rank_score: float = Field(..., ge=0.0, le=100.0)
    recency_score: float = Field(..., ge=0.0, le=40.0)
    signal_quality_score: float = Field(..., ge=0.0, le=60.0)
    ranking_reasons: list[str] = Field(default_factory=list)


class RelevanceDecision(BaseModel):
    """Pre-extraction or post-extraction relevance classification decision."""

    is_relevant: bool
    reason: str
    matched_signals: list[str] = Field(default_factory=list)


class ExtractedStoryRecord(BaseModel):
    """Common Phase 2 extraction output linking cluster, structured data, verification, and rank."""

    story_cluster_id: str = Field(..., min_length=1)
    status: Literal["extracted", "irrelevant", "failed"] = "extracted"
    category: ExtractionCategory
    extracted_data: Optional[ExtractedDataUnion] = None
    source_urls: list[str] = Field(..., min_length=1)
    confidence: float = Field(..., ge=0.0, le=1.0)
    needs_review: bool
    review_reasons: list[str] = Field(default_factory=list)
    extraction_model: str = Field(..., min_length=1)
    extraction_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    published_at: Optional[datetime] = None

    verification: Optional[VerificationResult] = None
    ranking: Optional[RankingResult] = None
    cluster_content_hash: Optional[str] = None
    raw_model_response: Optional[str] = None
    error_message: Optional[str] = None

    @field_validator("source_urls")
    @classmethod
    def require_valid_urls(cls, urls: list[str]) -> list[str]:
        if not urls:
            raise ValueError("source_urls must preserve at least one source URL.")
        for url in urls:
            parsed = urlparse(url.strip())
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError(f"Invalid URL in source_urls: {url!r}")
        return urls

    @field_validator("extraction_timestamp", "published_at", mode="before")
    @classmethod
    def normalize_timestamps(cls, value: Any) -> Optional[datetime]:
        if value is None or value == "":
            return None
        parsed = parse_datetime_to_utc(value)
        if parsed is None:
            raise ValueError(f"Unable to parse datetime: {value!r}")
        return parsed


UsageSource = Literal["api_metadata", "estimated", "mock_zero", "unavailable"]


class ExtractionRunSummary(BaseModel):
    """Execution summary produced by the Phase 2 extraction, verification, and ranking pipeline."""

    run_id: str
    started_at: datetime
    completed_at: datetime
    model_name: str
    mock_mode: bool
    total_clusters_available: int
    clusters_processed: int
    clusters_skipped_cached: int
    irrelevant_clusters_filtered: int
    extracted_count: int
    failed_count: int
    verified_count: int
    needs_review_count: int
    category_counts: dict[str, int] = Field(default_factory=dict)
    llm_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    thoughts_tokens: int = Field(default=0, ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: Optional[float] = Field(default=None, ge=0.0)
    usage_source: UsageSource = "unavailable"
    duration_seconds: float = Field(default=0.0, ge=0.0)


def compute_cluster_content_hash(cluster: StoryCluster) -> str:
    """Compute a deterministic hash representing a StoryCluster's member URLs and clean text."""
    parts = [cluster.cluster_id, *sorted(cluster.source_urls)]
    for article in sorted(cluster.articles, key=lambda a: (a.normalized_url, a.source_name)):
        parts.append(f"{article.normalized_url}|{article.content_hash}")
    payload = "\n".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
