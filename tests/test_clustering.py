"""Tests for deterministic event-level story clustering."""

from __future__ import annotations

from datetime import datetime, timezone

from app.processing.clustering import StoryClusterer
from app.processing.deduplicator import ArticleDeduplicator
from app.processing.url_normalizer import normalize_url
from app.schemas.article import ArticleRecord, compute_content_hash


def _article(title: str, url: str, source: str, text: str, hour: int = 9) -> ArticleRecord:
    return ArticleRecord(
        title=title,
        url=url,
        normalized_url=normalize_url(url).normalized_url,
        published_at=datetime(2026, 12, 9, hour, 0, tzinfo=timezone.utc),
        source_name=source,
        clean_text=text,
        fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        content_hash=compute_content_hash(title, text),
    )


def test_related_articles_form_one_cluster_and_preserve_all_source_urls() -> None:
    a = _article(
        "Startup X raises $20 million in Series B funding.",
        "https://source-a.example.com/startup-x-series-b?utm_source=rss",
        "Source A",
        "Startup X announced today that it raised $20 million in Series B funding led by Investor Y to expand its AI platform.",
        hour=9,
    )
    b = _article(
        "Startup X secures $20M investment led by Investor Y.",
        "https://source-b.example.com/deals/startup-x-20m",
        "Source B",
        "Startup X secured a $20M Series B investment led by Investor Y to grow engineering and scale its AI platform.",
        hour=10,
    )
    c = _article(
        "Startup X announces a new Series B funding round.",
        "https://source-c.example.com/news/startup-x-round",
        "Source C",
        "Startup X revealed a $20 million Series B funding round led by Investor Y to scale AI infrastructure.",
        hour=11,
    )
    d_same_co_diff_event = _article(
        "Startup X hires Jane Doe as Chief Revenue Officer.",
        "https://source-a.example.com/startup-x-cro-hire",
        "Source A",
        "Startup X appointed former enterprise sales executive Jane Doe as its new Chief Revenue Officer.",
        hour=13,
    )
    e_unrelated = _article(
        "CloudMesh experiences 45-minute API outage across US-East.",
        "https://source-b.example.com/cloudmesh-outage",
        "Source B",
        "CloudMesh suffered an API outage affecting control-plane deployments in US-East.",
        hour=14,
    )

    dedup = ArticleDeduplicator().deduplicate([a, b, c, d_same_co_diff_event, e_unrelated])
    clustering = StoryClusterer().cluster(dedup.articles)

    assert clustering.total_clusters == 3
    startup_x_funding_cluster = next(
        cl for cl in clustering.clusters if "Startup X" in cl.representative_title and "Series B" in cl.representative_title
    )
    assert startup_x_funding_cluster.article_count == 3
    assert set(startup_x_funding_cluster.source_names) == {"Source A", "Source B", "Source C"}
    assert set(startup_x_funding_cluster.source_urls) == {a.url, b.url, c.url}
    assert len(startup_x_funding_cluster.published_dates) == 3


def test_clustering_is_deterministic_across_input_orderings() -> None:
    articles = [
        _article(
            "Startup X raises $20 million in Series B funding.",
            "https://a.example.com/1",
            "Source A",
            "Startup X raised $20 million in Series B funding led by Investor Y.",
            hour=9,
        ),
        _article(
            "Startup X secures $20M investment led by Investor Y.",
            "https://b.example.com/2",
            "Source B",
            "Startup X secured a $20M Series B investment led by Investor Y.",
            hour=10,
        ),
        _article(
            "CloudMesh suffers API outage across US-East.",
            "https://c.example.com/3",
            "Source C",
            "CloudMesh experienced a brief US-East control plane outage.",
            hour=11,
        ),
    ]

    res_forward = StoryClusterer().cluster(articles)
    res_reversed = StoryClusterer().cluster(list(reversed(articles)))

    assert [c.cluster_id for c in res_forward.clusters] == [c.cluster_id for c in res_reversed.clusters]
    assert [c.source_urls for c in res_forward.clusters] == [c.source_urls for c in res_reversed.clusters]


def test_case_a_same_company_same_topic_different_events_remain_separate() -> None:
    outage_us = _article(
        "CloudMesh experiences 45-minute API outage across US-East",
        "https://news.example.com/cloudmesh-us-east",
        "Source A",
        "CloudMesh suffered a 45-minute API outage in US-East caused by a routing table update.",
        hour=9,
    )
    outage_eu = _article(
        "CloudMesh resolves 2-hour billing outage across EU-West",
        "https://news.example.com/cloudmesh-eu-west",
        "Source B",
        "CloudMesh mitigated a 2-hour billing outage affecting EU-West invoices on Thursday.",
        hour=14,
    )
    office_london = _article(
        "Acme AI opens new engineering office in London",
        "https://news.example.com/acme-london",
        "Source A",
        "Acme AI announced a new European engineering hub in central London.",
        hour=10,
    )
    office_tokyo = _article(
        "Acme AI opens new research lab in Tokyo",
        "https://news.example.com/acme-tokyo",
        "Source B",
        "Acme AI opened an applied research lab in Tokyo focused on robotics.",
        hour=15,
    )

    clustering = StoryClusterer().cluster([outage_us, outage_eu, office_london, office_tokyo])
    assert clustering.total_clusters == 4


def test_case_b_same_company_separate_product_announcements_remain_separate() -> None:
    haiku = _article(
        "Anthropic introduces Claude Haiku 5.5 for fast lightweight coding",
        "https://news.example.com/claude-haiku",
        "Source A",
        "Anthropic released Claude Haiku 5.5 optimized for sub-second latency autocomplete.",
        hour=9,
    )
    opus = _article(
        "Anthropic introduces Claude Opus 5.5 for complex agentic coding",
        "https://news.example.com/claude-opus",
        "Source B",
        "Anthropic launched Claude Opus 5.5 targeting multi-hour autonomous software engineering.",
        hour=10,
    )
    sdk_v1 = _article(
        "Acme AI launches AcmeSDK v1.0 for Python developers",
        "https://news.example.com/acmesdk-v1",
        "Source A",
        "Acme AI released AcmeSDK v1.0 featuring synchronous batch evaluation clients.",
        hour=11,
    )
    sdk_v2 = _article(
        "Acme AI launches AcmeSDK v2.0 for Python developers",
        "https://news.example.com/acmesdk-v2",
        "Source B",
        "Acme AI shipped AcmeSDK v2.0 introducing streaming async tool execution.",
        hour=12,
    )

    clustering = StoryClusterer().cluster([haiku, opus, sdk_v1, sdk_v2])
    assert clustering.total_clusters == 4


def test_case_c_same_company_separate_funding_rounds_remain_separate() -> None:
    seed = _article(
        "QuantumDB closes $8M seed funding round",
        "https://news.example.com/quantumdb-seed",
        "Source A",
        "QuantumDB raised $8M in seed financing to build embedded serverless vector storage.",
        hour=9,
    )
    series_a = _article(
        "QuantumDB raises $45M in Series A funding round",
        "https://news.example.com/quantumdb-series-a",
        "Source B",
        "QuantumDB secured $45M in Series A capital for global enterprise expansion.",
        hour=10,
    )
    series_b = _article(
        "VectorScale closes Series B funding round",
        "https://news.example.com/vectorscale-series-b",
        "Source A",
        "VectorScale completed its Series B equity financing round.",
        hour=11,
    )
    series_d = _article(
        "VectorScale raises Series D funding round",
        "https://news.example.com/vectorscale-series-d",
        "Source B",
        "VectorScale announced a late-stage Series D financing round.",
        hour=12,
    )

    clustering = StoryClusterer().cluster([seed, series_a, series_b, series_d])
    assert clustering.total_clusters == 4


def test_case_d_same_company_separate_leadership_announcements_remain_separate() -> None:
    cto = _article(
        "VectorScale hires Dr. Elena Vance as Chief Technology Officer",
        "https://news.example.com/vs-cto",
        "Source A",
        "VectorScale appointed Dr. Elena Vance as CTO to oversee distributed inference.",
        hour=9,
    )
    cfo = _article(
        "VectorScale appoints Marcus Reed as Chief Financial Officer",
        "https://news.example.com/vs-cfo",
        "Source B",
        "VectorScale named veteran finance leader Marcus Reed as Chief Financial Officer.",
        hour=10,
    )
    vp_eng = _article(
        "Startup X hires Alice Chen as VP of Engineering",
        "https://news.example.com/sx-alice",
        "Source A",
        "Startup X hired Alice Chen as VP of Engineering to scale infrastructure teams.",
        hour=11,
    )
    vp_eng_2 = _article(
        "Startup X hires Bob Patel as VP of Engineering",
        "https://news.example.com/sx-bob",
        "Source B",
        "Startup X appointed Bob Patel as VP of Engineering for platform reliability.",
        hour=12,
    )

    clustering = StoryClusterer().cluster([cto, cfo, vp_eng, vp_eng_2])
    assert clustering.total_clusters == 4


def test_case_e_same_event_different_headlines_cluster_and_preserve_all_urls() -> None:
    msft_verge = _article(
        "Microsoft says humanity has lost control of AI, and it is time to do something about it",
        "https://verge.example.com/microsoft-ai-control?utm_source=atom",
        "The Verge",
        "Microsoft president Brad Smith warned that autonomous AI agents are slipping out of human control and called for new AI safety legislation.",
        hour=9,
    )
    msft_tc = _article(
        "Microsoft calls for AI laws, warning that agents are slipping out of human control",
        "https://tc.example.com/microsoft-ai-laws?fbclid=123",
        "TechCrunch",
        "Microsoft president Brad Smith called for stricter AI safety laws, warning that autonomous agents are slipping out of human control.",
        hour=10,
    )
    hire_a = _article(
        "VectorScale hires Dr. Elena Vance as CTO",
        "https://source-a.example.com/elena-cto",
        "Source A",
        "VectorScale hired Dr. Elena Vance as CTO to lead kernel engineering and GPU scheduling.",
        hour=11,
    )
    hire_b = _article(
        "VectorScale names Elena Vance Chief Technology Officer",
        "https://source-b.example.com/elena-chief-tech",
        "Source B",
        "VectorScale named Elena Vance its new Chief Technology Officer to lead kernel engineering and GPU scheduling.",
        hour=12,
    )

    clustering = StoryClusterer().cluster([msft_verge, msft_tc, hire_a, hire_b])
    assert clustering.total_clusters == 2

    msft_cluster = next(c for c in clustering.clusters if "Microsoft" in c.representative_title)
    assert set(msft_cluster.source_urls) == {msft_verge.url, msft_tc.url}
    assert set(msft_cluster.source_names) == {"The Verge", "TechCrunch"}

    hire_cluster = next(c for c in clustering.clusters if "VectorScale" in c.representative_title)
    assert set(hire_cluster.source_urls) == {hire_a.url, hire_b.url}


def test_case_f_related_developments_remain_separate_clusters() -> None:
    anthropic_enc = _article(
        "Anthropic blocks Claude from cybersecurity research that could crack encryption",
        "https://tc.example.com/anthropic-encryption",
        "TechCrunch",
        "Anthropic restricted Claude from assisting with offensive cybersecurity research targeting encryption.",
        hour=9,
    )
    nist_enc = _article(
        "NIST publishes post-quantum encryption migration timeline for cloud providers",
        "https://nist.example.com/pqc-timeline",
        "GovTech",
        "NIST published a post-quantum encryption migration standard for cloud service providers.",
        hour=10,
    )
    startup_round = _article(
        "Startup X raises $20 million in Series B funding led by Investor Y",
        "https://deals.example.com/startup-x-20m",
        "DealsWire",
        "Startup X raised $20 million in Series B financing led by Investor Y.",
        hour=11,
    )
    investor_fund = _article(
        "Investor Y closes new $500M AI infrastructure venture fund",
        "https://deals.example.com/investor-y-500m",
        "VentureBeat",
        "Investor Y closed a $500M venture fund dedicated to AI infrastructure startups.",
        hour=12,
    )
    partner_stripe = _article(
        "VectorScale partners with Stripe on billing API",
        "https://news.example.com/vs-stripe",
        "Source A",
        "VectorScale integrated Stripe metering for usage-based GPU billing.",
        hour=13,
    )
    partner_datadog = _article(
        "VectorScale partners with Datadog on GPU observability",
        "https://news.example.com/vs-datadog",
        "Source B",
        "VectorScale partnered with Datadog to expose real-time GPU cluster telemetry.",
        hour=14,
    )

    clustering = StoryClusterer().cluster(
        [anthropic_enc, nist_enc, startup_round, investor_fund, partner_stripe, partner_datadog]
    )
    assert clustering.total_clusters == 6


def test_separate_milestones_of_broader_event_remain_separate_clusters() -> None:
    # Same-source AND cross-source IPO pricing vs IPO closing must stay separate milestones
    ipo_pricing_official = _article(
        "Anthropic prices initial public offering",
        "https://www.anthropic.com/news/anthropic-prices-initial-public-offering",
        "Anthropic News",
        "Today Anthropic, PBC priced its initial public offering of 980,000,000 shares at $83.00 per share.",
        hour=9,
    )
    ipo_closing_official = ArticleRecord(
        title="Anthropic announces closing of initial public offering, including full exercise of underwriters' option to purchase additional shares, and closing of concurrent private placement",
        url="https://www.anthropic.com/news/ipo-close",
        normalized_url=normalize_url("https://www.anthropic.com/news/ipo-close").normalized_url,
        published_at=datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc),
        source_name="Anthropic News",
        clean_text="Today Anthropic, PBC announced the closing of its initial public offering of an aggregate of 1,127,000,000 shares at $83.00 per share.",
        fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        content_hash=compute_content_hash("ipo-close", "1127000000 shares"),
    )
    ipo_pricing_press = _article(
        "Anthropic prices initial public offering at $83 per share",
        "https://press-a.example.com/anthropic-ipo-pricing",
        "Press A",
        "Anthropic priced 980 million shares in its IPO at $83 per share ahead of trading.",
        hour=9,
    )
    ipo_closing_press = _article(
        "Anthropic closes initial public offering with full underwriters option",
        "https://press-b.example.com/anthropic-ipo-closing",
        "Press B",
        "Anthropic completed closing of its 1.127 billion share IPO including greenshoe allocation.",
        hour=10,
    )
    beta_launch = _article(
        "Acme AI opens beta access for AgentOps",
        "https://press-a.example.com/agentops-beta",
        "Press A",
        "Acme AI opened developer beta preview access for AgentOps telemetry.",
        hour=11,
    )
    ga_launch = _article(
        "Acme AI announces general availability for AgentOps",
        "https://press-b.example.com/agentops-ga",
        "Press B",
        "Acme AI declared general availability for AgentOps across production regions.",
        hour=12,
    )

    # Note: ipo_pricing_official and ipo_pricing_press share the SAME pricing milestone -> cluster together;
    # closing milestone stays separate; beta vs GA stay separate!
    res_official = StoryClusterer().cluster([ipo_pricing_official, ipo_closing_official])
    assert res_official.total_clusters == 2

    res_cross = StoryClusterer().cluster([ipo_pricing_press, ipo_closing_press, beta_launch, ga_launch])
    assert res_cross.total_clusters == 4


def test_separate_announcements_in_same_subject_area_remain_separate_clusters() -> None:
    pqc_statement = ArticleRecord(
        title="Joint statement on transition to post-quantum cryptography",
        url="https://www.anthropic.com/news/joint-statement-post-quantum-cryptography",
        normalized_url=normalize_url(
            "https://www.anthropic.com/news/joint-statement-post-quantum-cryptography"
        ).normalized_url,
        published_at=datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc),
        source_name="Anthropic News",
        clean_text=(
            "A joint statement from Amazon, Anthropic, Apple, Cloudflare, Google, Meta, Microsoft, OpenAI, "
            "and Oracle endorsing U.S. government guidance to adopt NIST Post-Quantum Cryptography standards."
        ),
        fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        content_hash=compute_content_hash("pqc", "nist post-quantum"),
    )
    advances_statement = ArticleRecord(
        title="Joint statement from Anthropic and OpenAI on recent advances in cryptography",
        url="https://www.anthropic.com/news/joint-statement-cryptography",
        normalized_url=normalize_url(
            "https://www.anthropic.com/news/joint-statement-cryptography"
        ).normalized_url,
        published_at=datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc),
        source_name="Anthropic News",
        clean_text=(
            "Researchers at Anthropic and OpenAI separately found mathematical weaknesses in legacy internet "
            "cryptography. These findings do not affect NIST's post-quantum standards."
        ),
        fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
        content_hash=compute_content_hash("advances", "mathematical weaknesses"),
    )

    # Same-source official announcements must stay separate
    res_same_source = StoryClusterer().cluster([pqc_statement, advances_statement])
    assert res_same_source.total_clusters == 2

    # Even if syndicated under different outlets, distinct subject announcements remain separate
    cross_source_b = advances_statement.model_copy(
        update={
            "source_name": "TechWire",
            "url": "https://techwire.example.com/anthropic-openai-crypto",
            "normalized_url": "https://techwire.example.com/anthropic-openai-crypto",
        }
    )
    res_cross_source = StoryClusterer().cluster([pqc_statement, cross_source_b])
    assert res_cross_source.total_clusters == 2
