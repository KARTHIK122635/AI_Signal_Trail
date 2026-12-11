"""Strict Pydantic schemas for Phase 3 daily digest editions and API payloads."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.article import parse_datetime_to_utc

VerificationStatus = Literal["verified", "needs_review"]


def _validate_urls_non_empty(urls: list[str]) -> list[str]:
    if not urls:
        raise ValueError("source_urls must include at least one valid URL.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for url in urls:
        val = url.strip()
        parsed = urlparse(val)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid URL in source_urls: {url!r}")
        if val not in seen:
            seen.add(val)
            cleaned.append(val)
    return cleaned


class _BaseEditionItem(BaseModel):
    """Shared provenance and verification attributes required on all digest items."""

    model_config = ConfigDict(extra="forbid")

    story_cluster_id: Optional[str] = None
    summary: str = Field(..., min_length=1)
    source_urls: list[str] = Field(..., min_length=1)
    published_at: Optional[datetime] = None
    needs_review: bool
    verification_status: VerificationStatus
    review_reasons: list[str] = Field(default_factory=list)
    rank_score: float = Field(default=0.0, ge=0.0, le=100.0)

    @field_validator("source_urls")
    @classmethod
    def check_source_urls(cls, value: list[str]) -> list[str]:
        return _validate_urls_non_empty(value)

    @field_validator("published_at", mode="before")
    @classmethod
    def parse_published(cls, value: Any) -> Optional[datetime]:
        if value is None or value == "":
            return None
        parsed = parse_datetime_to_utc(value)
        if parsed is None:
            raise ValueError(f"Invalid published_at timestamp: {value!r}")
        return parsed


class FundraisingEditionItem(_BaseEditionItem):
    """Structured Fundraising story entry inside an edition."""

    company: str = Field(..., min_length=1)
    round: Optional[str] = None
    amount: Optional[str] = None
    investors: list[str] = Field(default_factory=list)


class TalentLeadershipMoveEditionItem(_BaseEditionItem):
    """Structured Talent / Leadership Moves entry inside an edition."""

    person: str = Field(..., min_length=1)
    previous_role: Optional[str] = None
    new_role: Optional[str] = None
    company: Optional[str] = None


class StartupsHiringEditionItem(_BaseEditionItem):
    """Structured Startups Hiring entry inside an edition."""

    company: str = Field(..., min_length=1)
    stage: Optional[str] = None
    notable_roles: list[str] = Field(default_factory=list)
    apply_or_source_url: Optional[str] = None

    @field_validator("apply_or_source_url", mode="before")
    @classmethod
    def validate_apply_url(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        val = str(value).strip()
        if not val:
            return None
        parsed = urlparse(val)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid apply_or_source_url: {value!r}")
        return val


class CompanySpotlightEditionItem(_BaseEditionItem):
    """Structured Company Spotlight entry inside an edition."""

    company: str = Field(..., min_length=1)
    what_they_do: str = Field(..., min_length=1)
    why_it_matters: str = Field(..., min_length=1)


class EditionSectionCounts(BaseModel):
    """Story counts across the four fixed editorial sections."""

    model_config = ConfigDict(extra="forbid")

    fundraising: int = Field(default=0, ge=0)
    talent_leadership_moves: int = Field(default=0, ge=0)
    startups_hiring: int = Field(default=0, ge=0)
    company_spotlight: int = Field(default=0, ge=0)


class EditionSections(BaseModel):
    """Editorial section arrays — all four keys are always present."""

    model_config = ConfigDict(extra="forbid")

    fundraising: list[FundraisingEditionItem] = Field(default_factory=list)
    talent_leadership_moves: list[TalentLeadershipMoveEditionItem] = Field(default_factory=list)
    startups_hiring: list[StartupsHiringEditionItem] = Field(default_factory=list)
    company_spotlight: list[CompanySpotlightEditionItem] = Field(default_factory=list)


class EditionDocument(BaseModel):
    """Complete validated edition.json document schema."""

    model_config = ConfigDict(extra="forbid")

    edition_id: str = Field(..., min_length=1)
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    title: str = Field(default="AI News Intelligence — Daily Digest", min_length=1)
    total_stories: int = Field(..., ge=0)
    section_counts: EditionSectionCounts
    sections: EditionSections

    @field_validator("generated_at", mode="before")
    @classmethod
    def ensure_utc_generated(cls, value: Any) -> datetime:
        parsed = parse_datetime_to_utc(value)
        if parsed is None:
            raise ValueError(f"Invalid generated_at timestamp: {value!r}")
        return parsed

    @model_validator(mode="after")
    def verify_counts_match_sections(self) -> "EditionDocument":
        expected_counts = {
            "fundraising": len(self.sections.fundraising),
            "talent_leadership_moves": len(self.sections.talent_leadership_moves),
            "startups_hiring": len(self.sections.startups_hiring),
            "company_spotlight": len(self.sections.company_spotlight),
        }
        actual_counts = self.section_counts.model_dump()
        if actual_counts != expected_counts:
            raise ValueError(
                f"section_counts {actual_counts} does not match sections lengths {expected_counts}"
            )
        expected_total = sum(expected_counts.values())
        if self.total_stories != expected_total:
            raise ValueError(
                f"total_stories ({self.total_stories}) must equal sum of section counts ({expected_total})"
            )
        return self


class PersistedEdition(BaseModel):
    """Hydrated stored edition combining validated JSON document and Markdown text."""

    edition: EditionDocument
    markdown: str


class EditionGenerateRequest(BaseModel):
    """Optional request parameters for POST /editions/generate."""

    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, min_length=1, max_length=256)
    include_needs_review: bool = True


class EditionGenerateResponse(BaseModel):
    """API response returned by POST /editions/generate."""

    status: str = "success"
    message: str = "Edition generated successfully"
    edition_id: str
    total_stories: int
    section_counts: EditionSectionCounts
    generated_at: datetime


class EditionDetailResponse(BaseModel):
    """Full API payload returned by GET /editions/latest and GET /editions/{edition_id}."""

    edition_id: str
    generated_at: datetime
    date: str
    title: str
    total_stories: int
    section_counts: EditionSectionCounts
    sections: EditionSections
    markdown: str


class EditionSummary(BaseModel):
    """Lightweight edition metadata for listing historical editions."""

    edition_id: str
    generated_at: datetime
    date: str
    title: str
    total_stories: int
    section_counts: EditionSectionCounts
