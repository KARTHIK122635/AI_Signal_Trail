"""Pydantic models for raw ingested items and validated common article records."""

from __future__ import annotations

import calendar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import time
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator


def parse_datetime_to_utc(value: Any) -> Optional[datetime]:
    """Parse a date/time input into a timezone-aware UTC datetime without inventing missing dates."""
    if value is None:
        return None

    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    if isinstance(value, time.struct_time):
        timestamp = calendar.timegm(value)
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)

    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None

        # ISO-8601 (handles trailing Z and numeric offsets)
        iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.fromisoformat(iso_candidate)
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except ValueError:
            pass

        # RFC 2822 (common in RSS <pubDate>)
        try:
            dt = parsedate_to_datetime(text)
            if dt is not None:
                return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        except (TypeError, ValueError):
            pass

        # Common human-readable date formats on news/blog HTML pages
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y/%m/%d",
            "%b %d, %Y",
            "%B %d, %Y",
            "%d %b %Y",
            "%d %B %Y",
        ):
            try:
                dt = datetime.strptime(text, fmt)
                return dt.replace(tzinfo=timezone.utc)
            except ValueError:
                continue

    return None


def compute_content_hash(title: str, clean_text: str) -> str:
    """Compute a deterministic SHA-256 hash for normalized article title and body text."""
    payload = f"{title.strip().lower()}\n{clean_text.strip()}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class RawArticleItem(BaseModel):
    """Unnormalized item produced directly by an RSS, Atom, or HTML connector."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    title: Optional[str] = None
    url: Optional[str] = None
    published_at: Optional[Any] = None
    source_name: str
    raw_content: Optional[str] = None
    summary: Optional[str] = None
    author: Optional[str] = None
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    extraction_status: str = "raw"


class ArticleRecord(BaseModel):
    """Validated common article data model shared across processing and storage."""

    title: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    published_at: Optional[datetime] = None
    source_name: str = Field(..., min_length=1)
    clean_text: str = Field(..., min_length=1)

    normalized_url: str = Field(..., min_length=1)
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    content_hash: str = Field(..., min_length=16)
    extraction_status: Literal["complete", "partial", "fallback"] = "complete"
    author: Optional[str] = None

    # Populated during deduplication
    duplicate_group: Optional[str] = None
    similarity_score: Optional[float] = None
    duplicate_reason: Optional[str] = None
    is_duplicate: bool = False
    canonical_article_url: Optional[str] = None

    @field_validator("title", "source_name", "clean_text")
    @classmethod
    def require_non_blank_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must contain non-empty text.")
        return cleaned

    @field_validator("url", "normalized_url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        cleaned = value.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"URL must be a valid http/https URL: {value!r}")
        return cleaned

    @field_validator("published_at", mode="before")
    @classmethod
    def normalize_published_at(cls, value: Any) -> Optional[datetime]:
        if value is None or value == "":
            return None
        parsed = parse_datetime_to_utc(value)
        if parsed is None:
            raise ValueError(f"Unable to parse published_at timestamp: {value!r}")
        return parsed

    @field_validator("fetched_at", mode="before")
    @classmethod
    def normalize_fetched_at(cls, value: Any) -> datetime:
        parsed = parse_datetime_to_utc(value)
        if parsed is None:
            raise ValueError(f"Unable to parse fetched_at timestamp: {value!r}")
        return parsed
