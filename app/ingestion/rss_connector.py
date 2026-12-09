"""RSS and Atom feed connector using HTTPX and Feedparser."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import feedparser

from app.core.exceptions import ConnectorError
from app.core.logging import get_logger
from app.ingestion.base import BaseConnector
from app.schemas.article import RawArticleItem

logger = get_logger(__name__)


def _extract_entry_url(entry: dict[str, Any]) -> Optional[str]:
    """Extract the best candidate article URL from a feedparser entry."""
    link = entry.get("link")
    if isinstance(link, str) and link.strip():
        return link.strip()

    for candidate in entry.get("links", []) or []:
        if isinstance(candidate, dict):
            href = candidate.get("href")
            rel = candidate.get("rel", "alternate")
            if isinstance(href, str) and href.strip() and rel in {"alternate", ""}:
                return href.strip()
    return None


def _extract_entry_published(entry: dict[str, Any]) -> Any:
    """Return raw publication timestamp or struct_time without inventing missing dates."""
    for field in ("published_parsed", "updated_parsed", "created_parsed"):
        val = entry.get(field)
        if val is not None:
            return val
    for field in ("published", "updated", "created"):
        val = entry.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _extract_entry_content(entry: dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    """Return (raw_content, summary) preferring full body content when available."""
    raw_content: Optional[str] = None
    contents = entry.get("content")
    if isinstance(contents, list) and contents:
        parts = [
            item.get("value", "")
            for item in contents
            if isinstance(item, dict) and isinstance(item.get("value"), str) and item.get("value").strip()
        ]
        if parts:
            raw_content = "\n".join(parts)

    summary: Optional[str] = None
    summary_detail = entry.get("summary_detail")
    if isinstance(summary_detail, dict) and isinstance(summary_detail.get("value"), str):
        summary = summary_detail["value"].strip() or None
    elif isinstance(entry.get("summary"), str):
        summary = entry["summary"].strip() or None
    elif isinstance(entry.get("description"), str):
        summary = entry["description"].strip() or None

    return raw_content, summary


class RSSConnector(BaseConnector):
    """Connector that fetches and parses RSS 2.0 and Atom 1.0 feeds."""

    async def fetch_articles(self) -> list[RawArticleItem]:
        feed_xml = await self._fetch_text(self.source.url)
        if not feed_xml or not feed_xml.strip():
            raise ConnectorError(
                f"Empty feed response from {self.source.url}",
                source_name=self.source.name,
                source_url=self.source.url,
            )

        parsed = feedparser.parse(feed_xml)
        entries = list(parsed.get("entries") or [])

        if parsed.get("bozo") and not entries:
            bozo_exc = parsed.get("bozo_exception")
            raise ConnectorError(
                f"Malformed {self.source.type.upper()} feed from {self.source.url}: {bozo_exc}",
                source_name=self.source.name,
                source_url=self.source.url,
            )

        if not parsed.get("version") and not entries:
            raise ConnectorError(
                f"Unrecognized feed format from {self.source.url}",
                source_name=self.source.name,
                source_url=self.source.url,
            )

        fetched_at = datetime.now(timezone.utc)
        items: list[RawArticleItem] = []

        for entry in entries[: self.source.max_items]:
            title = entry.get("title")
            url = _extract_entry_url(entry)
            published_at = _extract_entry_published(entry)
            raw_content, summary = _extract_entry_content(entry)
            author = entry.get("author") if isinstance(entry.get("author"), str) else None

            items.append(
                RawArticleItem(
                    title=title.strip() if isinstance(title, str) else None,
                    url=url,
                    published_at=published_at,
                    source_name=self.source.name,
                    raw_content=raw_content,
                    summary=summary,
                    author=author.strip() if author else None,
                    fetched_at=fetched_at,
                    extraction_status="rss_parsed",
                )
            )

        logger.info(
            "Parsed %d items from %s (%s)",
            len(items),
            self.source.name,
            self.source.type,
        )
        return items
