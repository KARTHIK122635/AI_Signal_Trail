"""Multi-source ingestion service orchestrating RSS, Atom, and HTML connectors."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import time
from typing import Optional

import httpx

from app.core.config import Settings, SourceConfig, get_settings, load_sources_config
from app.core.exceptions import ConnectorError
from app.core.logging import get_logger
from app.ingestion.base import BaseConnector
from app.ingestion.html_connector import HTMLConnector
from app.ingestion.rss_connector import RSSConnector
from app.schemas.article import RawArticleItem
from app.schemas.story import SourceFetchStats

logger = get_logger(__name__)


@dataclass
class IngestionBatchResult:
    """Combined raw articles and per-source execution statistics from ingestion."""

    items: list[RawArticleItem] = field(default_factory=list)
    source_results: list[SourceFetchStats] = field(default_factory=list)
    total_sources_configured: int = 0
    sources_enabled: int = 0
    sources_succeeded: int = 0
    sources_failed: int = 0


def build_connector(
    source: SourceConfig,
    http_client: httpx.AsyncClient,
    settings: Settings,
) -> BaseConnector:
    """Factory returning the appropriate connector implementation for a SourceConfig."""
    if source.type in {"rss", "atom"}:
        return RSSConnector(
            source,
            http_client,
            default_timeout=settings.HTTP_TIMEOUT,
            max_retries=settings.MAX_RETRIES,
        )
    if source.type == "html":
        return HTMLConnector(
            source,
            http_client,
            default_timeout=settings.HTTP_TIMEOUT,
            max_retries=settings.MAX_RETRIES,
        )
    raise ConnectorError(
        f"Unsupported source type {source.type!r}",
        source_name=source.name,
        source_url=source.url,
    )


class IngestionService:
    """Loads configured sources, dispatches connectors, and isolates source-level failures."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        sources_config_path: Optional[str | Path] = None,
        sources: Optional[list[SourceConfig]] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.sources_config_path = sources_config_path or self.settings.SOURCES_CONFIG_PATH
        self._explicit_sources = sources
        self._external_http_client = http_client

    def load_sources(self) -> list[SourceConfig]:
        """Return configured sources from override list or YAML file."""
        if self._explicit_sources is not None:
            return list(self._explicit_sources)
        return load_sources_config(self.sources_config_path)

    async def _fetch_single_source(
        self,
        source: SourceConfig,
        http_client: httpx.AsyncClient,
    ) -> tuple[list[RawArticleItem], SourceFetchStats]:
        if not source.enabled:
            logger.info("Skipping disabled source: %s (%s)", source.name, source.url)
            return [], SourceFetchStats(
                source_name=source.name,
                source_url=source.url,
                source_type=source.type,
                status="skipped",
                items_fetched=0,
            )

        logger.info("Fetching source started: %s [%s] (%s)", source.name, source.type, source.url)
        started = time.perf_counter()
        try:
            connector = build_connector(source, http_client, self.settings)
            items = await connector.fetch_articles()
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "Fetching source completed: %s fetched=%d duration_ms=%.2f",
                source.name,
                len(items),
                elapsed_ms,
            )
            return items, SourceFetchStats(
                source_name=source.name,
                source_url=source.url,
                source_type=source.type,
                status="success",
                items_fetched=len(items),
                duration_ms=elapsed_ms,
            )
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.error(
                "Source fetch failed: %s (%s) -> %s",
                source.name,
                source.url,
                exc,
            )
            return [], SourceFetchStats(
                source_name=source.name,
                source_url=source.url,
                source_type=source.type,
                status="failed",
                items_fetched=0,
                error_message=str(exc),
                duration_ms=elapsed_ms,
            )

    async def ingest_all(self) -> IngestionBatchResult:
        """Fetch articles from all enabled sources concurrently with independent error handling."""
        sources = self.load_sources()
        enabled_sources = [s for s in sources if s.enabled]
        logger.info(
            "Source configuration loaded: total=%d enabled=%d",
            len(sources),
            len(enabled_sources),
        )

        headers = {
            "User-Agent": self.settings.USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/html;q=0.9, */*;q=0.8",
        }

        if self._external_http_client is not None:
            results = await asyncio.gather(
                *(self._fetch_single_source(src, self._external_http_client) for src in sources)
            )
        else:
            async with httpx.AsyncClient(headers=headers, follow_redirects=True) as client:
                results = await asyncio.gather(
                    *(self._fetch_single_source(src, client) for src in sources)
                )

        combined_items: list[RawArticleItem] = []
        source_stats: list[SourceFetchStats] = []
        succeeded = 0
        failed = 0

        for items, stat in results:
            source_stats.append(stat)
            combined_items.extend(items)
            if stat.status == "success":
                succeeded += 1
            elif stat.status == "failed":
                failed += 1

        logger.info(
            "Ingestion batch complete: articles_fetched=%d sources_succeeded=%d sources_failed=%d",
            len(combined_items),
            succeeded,
            failed,
        )

        return IngestionBatchResult(
            items=combined_items,
            source_results=source_stats,
            total_sources_configured=len(sources),
            sources_enabled=len(enabled_sources),
            sources_succeeded=succeeded,
            sources_failed=failed,
        )
