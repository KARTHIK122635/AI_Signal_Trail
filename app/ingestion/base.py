"""Common connector interface and shared HTTP retry helper."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
from typing import Optional

import httpx

from app.core.config import SourceConfig
from app.core.exceptions import ConnectorError
from app.core.logging import get_logger
from app.schemas.article import RawArticleItem

logger = get_logger(__name__)

_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class BaseConnector(ABC):
    """Abstract base class implemented by all RSS, Atom, and HTML news connectors."""

    def __init__(
        self,
        source: SourceConfig,
        http_client: httpx.AsyncClient,
        *,
        default_timeout: float = 15.0,
        max_retries: int = 2,
    ) -> None:
        self.source = source
        self.http_client = http_client
        self.timeout = source.timeout or default_timeout
        self.max_retries = max_retries

    @abstractmethod
    async def fetch_articles(self) -> list[RawArticleItem]:
        """Fetch and extract raw article records from the configured source."""

    async def _fetch_text(self, url: str) -> str:
        """Perform an async HTTP GET with bounded retries for transient network errors."""
        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                response = await self.http_client.get(
                    url,
                    timeout=self.timeout,
                    follow_redirects=True,
                )
                if response.status_code in _RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                    backoff = 0.5 * (2**attempt)
                    logger.warning(
                        "Transient HTTP %s for %s (%s); retrying in %.1fs",
                        response.status_code,
                        self.source.name,
                        url,
                        backoff,
                    )
                    await asyncio.sleep(backoff)
                    continue

                if response.status_code >= 400:
                    raise ConnectorError(
                        f"HTTP {response.status_code} while fetching {url}",
                        source_name=self.source.name,
                        source_url=url,
                    )

                return response.text
            except ConnectorError:
                raise
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    backoff = 0.5 * (2**attempt)
                    logger.warning(
                        "Network error (%s) for %s (%s); retrying in %.1fs",
                        type(exc).__name__,
                        self.source.name,
                        url,
                        backoff,
                    )
                    await asyncio.sleep(backoff)
                    continue
                raise ConnectorError(
                    f"Request failed for {url}: {exc}",
                    source_name=self.source.name,
                    source_url=url,
                ) from exc

        raise ConnectorError(
            f"Exhausted retries fetching {url}: {last_error}",
            source_name=self.source.name,
            source_url=url,
        )
