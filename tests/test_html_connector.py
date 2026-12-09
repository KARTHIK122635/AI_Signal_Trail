"""Tests for HTML news/blog connector extraction, noise exclusion, and error handling."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from app.core.config import HtmlSelectorConfig, SourceConfig
from app.core.exceptions import ConnectorError
from app.ingestion.html_connector import HTMLConnector
from app.pipeline import convert_raw_item_to_article
from app.processing.text_cleaner import clean_article_text

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "html"


@respx.mock
async def test_html_connector_extracts_articles_and_excludes_nav_and_ads() -> None:
    index_html = (FIXTURES_DIR / "sample_news_page.html").read_text(encoding="utf-8")
    detail_vs = (FIXTURES_DIR / "article_vectorscale.html").read_text(encoding="utf-8")
    detail_qdb = (FIXTURES_DIR / "article_quantumdb.html").read_text(encoding="utf-8")
    detail_nops = (FIXTURES_DIR / "article_neuralops.html").read_text(encoding="utf-8")

    base = "https://startupdispatch.example.com"
    respx.get(f"{base}/news").mock(return_value=httpx.Response(200, text=index_html))
    respx.get(f"{base}/articles/vectorscale-series-b-announcement").mock(
        return_value=httpx.Response(200, text=detail_vs)
    )
    respx.get(f"{base}/articles/quantum-db-seed-funding").mock(
        return_value=httpx.Response(200, text=detail_qdb)
    )
    respx.get(f"{base}/articles/neuralops-launches-v2").mock(
        return_value=httpx.Response(200, text=detail_nops)
    )

    source = SourceConfig(
        name="StartupDispatch",
        url=f"{base}/news",
        type="html",
        selectors=HtmlSelectorConfig(
            article_link_selectors=["main article a[href]"],
            follow_links=True,
        ),
    )

    async with httpx.AsyncClient() as client:
        connector = HTMLConnector(source, client, max_retries=0)
        items = await connector.fetch_articles()

    assert len(items) == 3
    urls = [item.url for item in items]
    assert f"{base}/login" not in urls
    assert f"{base}/subscribe" not in urls
    assert f"{base}/privacy" not in urls
    assert f"{base}/terms" not in urls

    vs_item = items[0]
    assert vs_item.title == "VectorScale announces a new Series B funding round"
    assert vs_item.published_at == "2026-12-09T11:30:00Z"
    cleaned = clean_article_text(vs_item.raw_content, fallback_summary=vs_item.summary)
    assert "Sequoia Capital" in cleaned.clean_text
    assert "Sponsored Banner" not in cleaned.clean_text
    assert "Subscribe now" not in cleaned.clean_text
    assert "ad tracker" not in cleaned.clean_text

    # QuantumDB fixture omits dates; connector must return None rather than inventing one
    qdb_item = items[1]
    assert qdb_item.title == "QuantumDB closes $8M seed round for serverless vector storage"
    assert qdb_item.published_at is None


@respx.mock
async def test_html_connector_handles_malformed_html_gracefully() -> None:
    malformed_html = """
    <html><body>
      <nav><a href="/home">Home</a></nav>
      <main>
        <article>
          <h2><a href="/blog/unclosed-tag-story">EdgeAI raises $12M for on-device inference</h2>
          <p>EdgeAI announced funding without closing tags cleanly.
        </article>
    """
    base = "https://malformed.example.com"
    respx.get(f"{base}/blog").mock(return_value=httpx.Response(200, text=malformed_html))

    source = SourceConfig(
        name="Malformed Blog",
        url=f"{base}/blog",
        type="html",
        selectors=HtmlSelectorConfig(follow_links=False),
    )

    async with httpx.AsyncClient() as client:
        connector = HTMLConnector(source, client, max_retries=0)
        items = await connector.fetch_articles()

    assert len(items) == 1
    assert items[0].url == f"{base}/blog/unclosed-tag-story"
    assert "EdgeAI raises $12M" in (items[0].title or "")


@respx.mock
async def test_html_connector_reports_unparseable_empty_page() -> None:
    url = "https://empty.example.com/news"
    respx.get(url).mock(return_value=httpx.Response(200, text="<html><body><nav><a href='/'>Home</a></nav></body></html>"))

    source = SourceConfig(name="Empty News", url=url, type="html")
    async with httpx.AsyncClient() as client:
        connector = HTMLConnector(source, client, max_retries=0)
        with pytest.raises(ConnectorError):
            await connector.fetch_articles()


@respx.mock
async def test_html_connector_prefers_full_content_and_marks_partial_and_fallback() -> None:
    index_html = """
    <html><body>
      <nav><a href="/login">Login</a></nav>
      <main>
        <article>
          <h2><a href="/post/full-story">Full Story Headline Covering Enterprise AI Rollout</a></h2>
          <p>Short index teaser summary for full story.</p>
        </article>
        <article>
          <h2><a href="/post/summary-only">Summary Only Story Where Detail Page Returns 404</a></h2>
          <p>This index summary paragraph has enough context to serve as a partial fallback snippet.</p>
        </article>
        <article>
          <h2><a href="/post/title-only">Title Only Story Headline Without Any Body Content Available</a></h2>
        </article>
      </main>
    </body></html>
    """
    full_detail_html = """
    <html><body>
      <nav><a href="/">Home</a></nav>
      <div class="advertisement">Buy Cloud Credits Now</div>
      <main>
        <article>
          <h1>Full Story Headline Covering Enterprise AI Rollout</h1>
          <p>Full article body paragraph one provides complete verified reporting directly from the detail page.</p>
          <p>Full article body paragraph two confirms architectural metrics and customer deployment timelines.</p>
        </article>
      </main>
      <footer>Footer Copyright 2026</footer>
    </body></html>
    """
    title_only_detail_html = """
    <html><body>
      <nav><a href="/">Home</a></nav>
      <main><article><h1>Title Only Story Headline Without Any Body Content Available</h1></article></main>
    </body></html>
    """

    base = "https://quality.example.com"
    respx.get(f"{base}/news").mock(return_value=httpx.Response(200, text=index_html))
    respx.get(f"{base}/post/full-story").mock(return_value=httpx.Response(200, text=full_detail_html))
    respx.get(f"{base}/post/summary-only").mock(return_value=httpx.Response(404, text="Not Found"))
    respx.get(f"{base}/post/title-only").mock(return_value=httpx.Response(200, text=title_only_detail_html))

    source = SourceConfig(
        name="QualityNews",
        url=f"{base}/news",
        type="html",
        selectors=HtmlSelectorConfig(article_link_selectors=["main article a[href]"], follow_links=True),
    )

    async with httpx.AsyncClient() as client:
        items = await HTMLConnector(source, client, max_retries=0).fetch_articles()

    assert len(items) == 3
    records = [convert_raw_item_to_article(item) for item in items]

    # 1. Full detail content preferred over index teaser summary -> marked "complete"
    assert records[0].extraction_status == "complete"
    assert "Full article body paragraph one" in records[0].clean_text
    assert "Short index teaser" not in records[0].clean_text
    assert "Buy Cloud Credits" not in records[0].clean_text

    # 2. Detail 404 -> falls back to summary snippet and marked "partial" (never "complete")
    assert records[1].extraction_status == "partial"
    assert "partial fallback snippet" in records[1].clean_text

    # 3. Detail page with only <h1> title and no summary -> marked "fallback", zero fabricated content
    assert records[2].extraction_status == "fallback"
    assert records[2].clean_text == "Title Only Story Headline Without Any Body Content Available"
