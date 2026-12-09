"""Tests for SQLite database initialization, repository persistence, idempotency, and offline E2E pipeline."""

from __future__ import annotations

from pathlib import Path

import httpx
import respx

from app.core.config import HtmlSelectorConfig, Settings, SourceConfig
from app.pipeline import run_ingestion_pipeline
from app.processing.clustering import StoryClusterer
from app.processing.deduplicator import ArticleDeduplicator
from app.processing.url_normalizer import normalize_url
from app.schemas.article import ArticleRecord, compute_content_hash
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository

FIXTURES_RSS = Path(__file__).resolve().parent / "fixtures" / "rss"
FIXTURES_HTML = Path(__file__).resolve().parent / "fixtures" / "html"


def test_database_initializes_saves_and_prevents_duplicate_inserts(tmp_path: Path) -> None:
    db_file = tmp_path / "nested" / "test_news.db"
    db = DatabaseManager(f"sqlite:///{db_file.as_posix()}")
    db.init_db()

    assert db_file.exists()
    assert db.check_connection() is True

    a1 = ArticleRecord(
        title="VectorScale raises $25 million in Series B funding",
        url="https://techwire.example.com/news/vs?utm_source=rss",
        normalized_url=normalize_url("https://techwire.example.com/news/vs?utm_source=rss").normalized_url,
        published_at="2026-12-09T09:00:00Z",
        source_name="TechWire",
        clean_text="VectorScale raised $25 million in Series B funding led by Sequoia Capital.",
        content_hash=compute_content_hash(
            "VectorScale raises $25 million in Series B funding",
            "VectorScale raised $25 million in Series B funding led by Sequoia Capital.",
        ),
    )
    a2 = ArticleRecord(
        title="VectorScale secures $25M investment led by Sequoia Capital",
        url="https://venturepulse.example.com/deals/vs-25m",
        normalized_url=normalize_url("https://venturepulse.example.com/deals/vs-25m").normalized_url,
        published_at="2026-12-09T10:00:00Z",
        source_name="VenturePulse",
        clean_text="VectorScale secured a $25M Series B investment led by Sequoia Capital.",
        content_hash=compute_content_hash(
            "VectorScale secures $25M investment led by Sequoia Capital",
            "VectorScale secured a $25M Series B investment led by Sequoia Capital.",
        ),
    )

    dedup = ArticleDeduplicator().deduplicate([a1, a2])
    clusters = StoryClusterer().cluster(dedup.articles).clusters

    with db.session_scope() as session:
        repo = NewsRepository(session)
        repo.save_clusters(clusters)
        assert repo.count_articles() == 2
        assert repo.count_clusters() == 1

    # Rerun persistence with identical records -> no unwanted duplicate rows created
    with db.session_scope() as session:
        repo = NewsRepository(session)
        repo.save_clusters(clusters)
        assert repo.count_articles() == 2
        assert repo.count_clusters() == 1

        stored_clusters = repo.list_clusters()
        assert len(stored_clusters) == 1
        assert set(stored_clusters[0].source_urls) == {a1.url, a2.url}
        assert repo.get_article(a1.normalized_url, "TechWire") is not None

    db.dispose()


@respx.mock
async def test_offline_end_to_end_pipeline_with_fixtures(tmp_path: Path) -> None:
    rss_1 = (FIXTURES_RSS / "sample_feed_1.xml").read_text(encoding="utf-8")
    atom_2 = (FIXTURES_RSS / "sample_feed_2.xml").read_text(encoding="utf-8")
    html_index = (FIXTURES_HTML / "sample_news_page.html").read_text(encoding="utf-8")
    html_vs = (FIXTURES_HTML / "article_vectorscale.html").read_text(encoding="utf-8")
    html_qdb = (FIXTURES_HTML / "article_quantumdb.html").read_text(encoding="utf-8")
    html_nops = (FIXTURES_HTML / "article_neuralops.html").read_text(encoding="utf-8")

    respx.get("https://techwire.example.com/feed.xml").mock(return_value=httpx.Response(200, text=rss_1))
    respx.get("https://venturepulse.example.com/atom.xml").mock(return_value=httpx.Response(200, text=atom_2))
    respx.get("https://startupdispatch.example.com/news").mock(return_value=httpx.Response(200, text=html_index))
    respx.get("https://startupdispatch.example.com/articles/vectorscale-series-b-announcement").mock(
        return_value=httpx.Response(200, text=html_vs)
    )
    respx.get("https://startupdispatch.example.com/articles/quantum-db-seed-funding").mock(
        return_value=httpx.Response(200, text=html_qdb)
    )
    respx.get("https://startupdispatch.example.com/articles/neuralops-launches-v2").mock(
        return_value=httpx.Response(200, text=html_nops)
    )

    sources = [
        SourceConfig(name="TechWire Daily", url="https://techwire.example.com/feed.xml", type="rss"),
        SourceConfig(name="VenturePulse", url="https://venturepulse.example.com/atom.xml", type="atom"),
        SourceConfig(
            name="StartupDispatch",
            url="https://startupdispatch.example.com/news",
            type="html",
            selectors=HtmlSelectorConfig(article_link_selectors=["main article a[href]"], follow_links=True),
        ),
    ]

    db_url = f"sqlite:///{(tmp_path / 'offline_e2e.db').as_posix()}"
    settings = Settings(_env_file=None, DATABASE_URL=db_url, MAX_RETRIES=0)
    db = DatabaseManager(db_url)

    async with httpx.AsyncClient() as client:
        summary = await run_ingestion_pipeline(
            settings=settings,
            sources=sources,
            db_manager=db,
            http_client=client,
        )

    assert summary.sources_succeeded == 3
    assert summary.sources_failed == 0
    assert summary.total_items_fetched == 10
    assert summary.valid_articles == 10
    assert summary.invalid_articles == 0
    assert summary.duplicate_articles_identified >= 1
    assert summary.duplicate_groups_merged >= 1

    with db.session_scope() as session:
        repo = NewsRepository(session)
        clusters = repo.list_clusters()
        vs_clusters = [
            c for c in clusters if "VectorScale" in c.representative_title and "Series B" in c.representative_title
        ]
        assert len(vs_clusters) == 1
        assert vs_clusters[0].article_count == 4
        assert set(vs_clusters[0].source_names) == {"TechWire Daily", "VenturePulse", "StartupDispatch"}
        assert len(vs_clusters[0].source_urls) == 4
        runs = repo.list_runs()
        assert len(runs) == 1
        assert runs[0].run_id == summary.run_id

    db.dispose()


@respx.mock
async def test_pipeline_rejects_invalid_items_without_dropping_valid_articles(tmp_path: Path) -> None:
    mixed_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Mixed Feed</title>
      <item>
        <title>Valid Tech Story</title>
        <link>https://mixed.example.com/valid-story</link>
        <pubDate>Wed, 09 Dec 2026 10:00:00 +0000</pubDate>
        <description>Valid story description with meaningful details.</description>
      </item>
      <item>
        <title></title>
        <link>https://mixed.example.com/no-title</link>
      </item>
      <item>
        <title>Missing Link Story</title>
      </item>
    </channel></rss>"""

    respx.get("https://mixed.example.com/feed.xml").mock(return_value=httpx.Response(200, text=mixed_rss))
    sources = [SourceConfig(name="MixedFeed", url="https://mixed.example.com/feed.xml", type="rss")]
    db_url = f"sqlite:///{(tmp_path / 'mixed.db').as_posix()}"
    settings = Settings(_env_file=None, DATABASE_URL=db_url, MAX_RETRIES=0)
    db = DatabaseManager(db_url)

    async with httpx.AsyncClient() as client:
        summary = await run_ingestion_pipeline(
            settings=settings,
            sources=sources,
            db_manager=db,
            http_client=client,
        )

    assert summary.total_items_fetched == 3
    assert summary.valid_articles == 1
    assert summary.invalid_articles == 2
    assert summary.articles_saved == 1
    db.dispose()
