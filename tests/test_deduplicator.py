"""Tests for explainable story deduplication and false-positive guards."""

from __future__ import annotations

from datetime import datetime, timezone

from app.processing.deduplicator import ArticleDeduplicator
from app.processing.url_normalizer import normalize_url
from app.schemas.article import ArticleRecord, compute_content_hash


def _make_article(
    *,
    title: str,
    url: str,
    source_name: str,
    clean_text: str,
    published_at: datetime | None = None,
) -> ArticleRecord:
    norm = normalize_url(url).normalized_url
    return ArticleRecord(
        title=title,
        url=url,
        normalized_url=norm,
        published_at=published_at or datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc),
        source_name=source_name,
        clean_text=clean_text,
        fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        content_hash=compute_content_hash(title, clean_text),
    )


def test_identifies_identical_and_tracking_variant_urls_as_duplicates() -> None:
    a1 = _make_article(
        title="VectorScale raises $25 million in Series B funding",
        url="https://techwire.example.com/news/vectorscale-series-b?utm_source=rss",
        source_name="TechWire Daily",
        clean_text="VectorScale announced a $25 million Series B funding round led by Sequoia Capital.",
    )
    a2 = _make_article(
        title="VectorScale raises $25 million in Series B funding",
        url="https://techwire.example.com/news/vectorscale-series-b/?fbclid=IwAR999&utm_source=social",
        source_name="VenturePulse",
        clean_text="VectorScale announced a $25 million Series B funding round led by Sequoia Capital.",
    )

    dedup = ArticleDeduplicator()
    result = dedup.deduplicate([a1, a2])

    assert result.duplicate_articles_identified == 1
    assert result.duplicate_groups_merged == 1
    assert len(result.canonical_articles) == 1
    assert len(result.articles) == 2
    assert any(a.is_duplicate and "Exact normalized URL match" in (a.duplicate_reason or "") for a in result.articles)
    # Source attribution must never be silently discarded
    assert {a.source_name for a in result.articles} == {"TechWire Daily", "VenturePulse"}


def test_identifies_near_duplicate_cross_domain_reprint() -> None:
    a1 = _make_article(
        title="CloudMesh suffers 45-minute API outage across US-East region",
        url="https://techwire.example.com/news/cloudmesh-outage",
        source_name="TechWire",
        clean_text=(
            "CloudMesh suffered a 45-minute control-plane API outage across the US-East region on Tuesday "
            "after a routing configuration deployment broke edge proxy tables before engineers rolled back."
        ),
        published_at=datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc),
    )
    a2 = _make_article(
        title="CloudMesh suffers 45 minute API outage across US East region",
        url="https://syndicated.example.com/wire/cloudmesh-api-outage",
        source_name="SyndicatedWire",
        clean_text=(
            "CloudMesh experienced a 45-minute control-plane API outage across the US-East region on Tuesday "
            "after a routing configuration deployment broke edge proxy tables before engineers rolled back."
        ),
        published_at=datetime(2026, 12, 9, 9, 30, tzinfo=timezone.utc),
    )

    dedup = ArticleDeduplicator()
    result = dedup.deduplicate([a1, a2])

    assert result.duplicate_articles_identified == 1
    assert result.duplicate_groups_merged == 1
    dup_item = next(a for a in result.articles if a.is_duplicate)
    assert dup_item.similarity_score is not None and dup_item.similarity_score >= 80.0
    assert dup_item.canonical_article_url == a1.url


def test_same_company_different_events_remain_separate() -> None:
    funding = _make_article(
        title="VectorScale raises $25 million in Series B funding",
        url="https://techwire.example.com/news/vectorscale-series-b",
        source_name="TechWire",
        clean_text="VectorScale raised $25 million in Series B capital led by Sequoia Capital to grow GPU infrastructure.",
    )
    hiring = _make_article(
        title="VectorScale hires Dr. Elena Vance as Chief Technology Officer",
        url="https://techwire.example.com/news/vectorscale-cto-hire",
        source_name="TechWire",
        clean_text="VectorScale appointed Dr. Elena Vance as its new CTO to lead distributed systems kernel engineering.",
    )
    different_round = _make_article(
        title="VectorScale raises $120 million in Series D funding",
        url="https://techwire.example.com/news/vectorscale-series-d",
        source_name="TechWire",
        clean_text="VectorScale announced a $120 million Series D growth financing two years later.",
    )
    unrelated = _make_article(
        title="HyperGrid AI opens 18 engineering roles after seed round",
        url="https://venturepulse.example.com/hiring/hypergrid",
        source_name="VenturePulse",
        clean_text="HyperGrid AI is hiring 18 systems and ML compiler engineers across New York and San Francisco.",
    )

    dedup = ArticleDeduplicator()
    result = dedup.deduplicate([funding, hiring, different_round, unrelated])

    assert result.duplicate_articles_identified == 0
    assert result.duplicate_groups_merged == 0
    assert len(result.canonical_articles) == 4


def test_version_round_and_leadership_conflicts_prevent_false_dedup() -> None:
    sdk_v1 = _make_article(
        title="Acme AI launches AcmeSDK v1.0 for Python developers",
        url="https://news.example.com/acmesdk-v1",
        source_name="Source A",
        clean_text="Acme AI released AcmeSDK v1.0 for Python developers with synchronous batch evaluation support.",
    )
    sdk_v2 = _make_article(
        title="Acme AI launches AcmeSDK v2.0 for Python developers",
        url="https://news.example.com/acmesdk-v2",
        source_name="Source A",
        clean_text="Acme AI released AcmeSDK v2.0 for Python developers with streaming async execution support.",
    )
    cto = _make_article(
        title="VectorScale hires Dr. Elena Vance as CTO",
        url="https://news.example.com/vs-cto",
        source_name="Source A",
        clean_text="VectorScale appointed Dr. Elena Vance as CTO to lead kernel engineering.",
    )
    cfo = _make_article(
        title="VectorScale hires Marcus Reed as CFO",
        url="https://news.example.com/vs-cfo",
        source_name="Source A",
        clean_text="VectorScale appointed Marcus Reed as CFO to lead financial operations.",
    )

    dedup = ArticleDeduplicator()
    result = dedup.deduplicate([sdk_v1, sdk_v2, cto, cfo])

    assert result.duplicate_articles_identified == 0
    assert len(result.canonical_articles) == 4


def test_ipo_milestones_and_cryptography_announcements_not_deduplicated() -> None:
    ipo_pricing = _make_article(
        title="Anthropic prices initial public offering",
        url="https://www.anthropic.com/news/anthropic-prices-initial-public-offering",
        source_name="Anthropic News",
        clean_text="Anthropic priced 980,000,000 shares of Class A common stock at $83.00 per share.",
    )
    ipo_closing = _make_article(
        title="Anthropic announces closing of initial public offering",
        url="https://www.anthropic.com/news/ipo-close",
        source_name="Anthropic News",
        clean_text="Anthropic announced the closing of its initial public offering of 1,127,000,000 shares at $83.00 per share.",
    )
    pqc = _make_article(
        title="Joint statement on transition to post-quantum cryptography",
        url="https://www.anthropic.com/news/joint-statement-post-quantum-cryptography",
        source_name="Anthropic News",
        clean_text="Coalition endorses NIST Post-Quantum Cryptography transition timeline.",
    )
    crypto_adv = _make_article(
        title="Joint statement from Anthropic and OpenAI on recent advances in cryptography",
        url="https://www.anthropic.com/news/joint-statement-cryptography",
        source_name="Anthropic News",
        clean_text="Anthropic and OpenAI disclosed mathematical weaknesses in classical cryptography.",
    )

    result = ArticleDeduplicator().deduplicate([ipo_pricing, ipo_closing, pqc, crypto_adv])
    assert result.duplicate_articles_identified == 0
    assert len(result.canonical_articles) == 4
