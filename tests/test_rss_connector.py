"""Tests for RSS and Atom feed connectors and source-level error isolation."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from app.core.config import Settings, SourceConfig
from app.core.exceptions import ConnectorError
from app.ingestion.ingestion_service import IngestionService
from app.ingestion.rss_connector import RSSConnector

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "rss"


@respx.mock
async def test_rss_feed_parsing() -> None:
    xml_content = (FIXTURES_DIR / "sample_feed_1.xml").read_text(encoding="utf-8")
    url = "https://techwire.example.com/feed.xml"
    respx.get(url).mock(return_value=httpx.Response(200, text=xml_content))

    source = SourceConfig(name="TechWire Daily", url=url, type="rss")
    async with httpx.AsyncClient() as client:
        connector = RSSConnector(source, client, max_retries=0)
        items = await connector.fetch_articles()

    assert len(items) == 4
    assert items[0].title == "VectorScale raises $25 million in Series B funding"
    assert items[0].source_name == "TechWire Daily"
    assert "utm_source=rss" in (items[0].url or "")
    assert items[0].published_at is not None
    # Item 4 intentionally omits pubDate
    assert items[3].title == "StealthOps launches open-source Kubernetes security scanner"
    assert items[3].published_at is None


@respx.mock
async def test_atom_feed_parsing() -> None:
    xml_content = (FIXTURES_DIR / "sample_feed_2.xml").read_text(encoding="utf-8")
    url = "https://venturepulse.example.com/atom.xml"
    respx.get(url).mock(return_value=httpx.Response(200, text=xml_content))

    source = SourceConfig(name="VenturePulse", url=url, type="atom")
    async with httpx.AsyncClient() as client:
        connector = RSSConnector(source, client, max_retries=0)
        items = await connector.fetch_articles()

    assert len(items) == 3
    assert items[0].source_name == "VenturePulse"
    assert "fbclid=IwAR999" in (items[0].url or "")
    assert items[1].title == "VectorScale secures $25M investment led by Sequoia Capital"
    assert items[2].published_at == "2026-12-09T07:30:00-05:00" or items[2].published_at is not None


@respx.mock
async def test_missing_feed_fields_handled_gracefully() -> None:
    minimal_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Minimal</title>
      <item>
        <title>Minimal Item</title>
        <link>https://minimal.example.com/post-1</link>
      </item>
    </channel></rss>"""
    url = "https://minimal.example.com/rss"
    respx.get(url).mock(return_value=httpx.Response(200, text=minimal_rss))

    source = SourceConfig(name="Minimal Feed", url=url, type="rss")
    async with httpx.AsyncClient() as client:
        connector = RSSConnector(source, client, max_retries=0)
        items = await connector.fetch_articles()

    assert len(items) == 1
    assert items[0].title == "Minimal Item"
    assert items[0].published_at is None
    assert items[0].raw_content is None


@respx.mock
async def test_invalid_feed_response_raises_connector_error() -> None:
    url = "https://broken.example.com/feed.xml"
    respx.get(url).mock(return_value=httpx.Response(200, text="<html><body>Not XML RSS</body></html>"))

    source = SourceConfig(name="Broken Feed", url=url, type="rss")
    async with httpx.AsyncClient() as client:
        connector = RSSConnector(source, client, max_retries=0)
        with pytest.raises(ConnectorError):
            await connector.fetch_articles()


@respx.mock
async def test_http_error_and_source_isolation() -> None:
    good_xml = (FIXTURES_DIR / "sample_feed_1.xml").read_text(encoding="utf-8")
    good_url = "https://techwire.example.com/feed.xml"
    bad_url = "https://failing.example.com/feed.xml"

    respx.get(good_url).mock(return_value=httpx.Response(200, text=good_xml))
    respx.get(bad_url).mock(return_value=httpx.Response(503, text="Service Unavailable"))

    sources = [
        SourceConfig(name="TechWire Daily", url=good_url, type="rss"),
        SourceConfig(name="Failing Feed", url=bad_url, type="rss"),
    ]
    settings = Settings(_env_file=None, MAX_RETRIES=0)

    async with httpx.AsyncClient() as client:
        service = IngestionService(settings=settings, sources=sources, http_client=client)
        batch = await service.ingest_all()

    assert batch.total_sources_configured == 2
    assert batch.sources_succeeded == 1
    assert batch.sources_failed == 1
    assert len(batch.items) == 4


@respx.mock
async def test_network_timeout_raises_connector_error() -> None:
    url = "https://slow.example.com/feed.xml"
    respx.get(url).mock(side_effect=httpx.ReadTimeout("Timed out"))

    source = SourceConfig(name="Slow Feed", url=url, type="rss", timeout=1.0)
    async with httpx.AsyncClient() as client:
        connector = RSSConnector(source, client, max_retries=0)
        with pytest.raises(ConnectorError, match="Request failed"):
            await connector.fetch_articles()
