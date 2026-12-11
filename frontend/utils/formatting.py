"""Deterministic formatting and safe display utilities for the Streamlit UI."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Optional

from frontend.config import CATEGORY_LABELS


def format_timestamp(value: Optional[str | datetime], *, include_time: bool = True) -> str:
    """Format an ISO timestamp or datetime cleanly in UTC without fabricating dates."""
    if value is None or value == "":
        return "Date unavailable"
    dt: Optional[datetime] = None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return "Date unavailable"
        candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        try:
            dt = datetime.fromisoformat(candidate)
        except ValueError:
            return raw
    if dt is None:
        return "Date unavailable"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M UTC" if include_time else "%Y-%m-%d")


def format_compact_timestamp(value: Optional[str | datetime]) -> str:
    """Format a compact UTC timestamp suitable for narrow KPI metric cards without truncation."""
    if value is None or value == "":
        return "Never"
    formatted = format_timestamp(value, include_time=True)
    if formatted == "Date unavailable":
        return "Never"
    try:
        dt = datetime.strptime(formatted, "%Y-%m-%d %H:%M UTC")
        return dt.strftime("%b %d, %H:%M UTC")
    except ValueError:
        return formatted


def format_date_day(value: Optional[str | datetime]) -> str:
    """Return YYYY-MM-DD UTC date string for grouping/filtering, or empty string."""
    if value is None or value == "":
        return ""
    formatted = format_timestamp(value, include_time=False)
    return "" if formatted == "Date unavailable" else formatted


def format_category(category: Optional[str]) -> str:
    """Convert backend category enum name into editorial section display title."""
    if not category:
        return "Uncategorized"
    return CATEGORY_LABELS.get(category, category.replace("_", " ").title())


def truncate_text(text: Optional[str], max_chars: int = 240) -> str:
    """Normalize whitespace and truncate long text safely at word boundary."""
    if not text:
        return ""
    cleaned = " ".join(str(text).split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max(0, max_chars - 1)].rsplit(" ", 1)[0] + "…"


def escape_markdown(text: Optional[str]) -> str:
    """Escape characters that could break Streamlit Markdown formatting in untrusted news copy."""
    if not text:
        return ""
    cleaned = " ".join(str(text).split())
    return re.sub(r"([\\`*_{}\[\]<>|$])", r"\\\1", cleaned)


def format_percentage(value: Optional[float]) -> str:
    """Format an optional percentage cleanly without inventing numbers when absent."""
    if value is None:
        return "N/A"
    return f"{float(value):.1f}%"


def format_optional(value: Any, fallback: str = "Not disclosed") -> str:
    """Format an optional field safely without inventing values."""
    if value is None:
        return fallback
    if isinstance(value, list):
        items = [str(item).strip() for item in value if str(item).strip()]
        return ", ".join(items) if items else fallback
    text = str(value).strip()
    return text or fallback
