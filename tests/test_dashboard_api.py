"""Tests for minimal dashboard extension FastAPI endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import (
    LLMConfigurationError,
    LLMRateLimitError,
    LLMUnavailableError,
)
from app.digest.markdown_renderer import render_edition_markdown
from app.extraction.gemini_client import GeminiModelStatus
from app.extraction.schemas import (
    ExtractedStoryRecord,
    ExtractionCategory,
    ExtractionRunSummary,
    FundraisingData,
    RankingResult,
    StartupsHiringData,
    VerificationResult,
)
from app.main import create_app
from app.schemas.article import ArticleRecord, compute_content_hash
from app.schemas.edition import EditionDocument, EditionSectionCounts, EditionSections
from app.schemas.story import IngestionRunSummary, SourceFetchStats, StoryCluster
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository


def _build_test_settings(tmp_path: Path, **overrides: object) -> Settings:
    db_url = f"sqlite:///{(tmp_path / 'dashboard_api_test.db').as_posix()}"
    base = {
        "_env_file": None,
        "APP_NAME": "AI News Intelligence Test",
        "APP_VERSION": "0.1.0-test",
        "DATABASE_URL": db_url,
        "LOG_FILE": str(tmp_path / "api_test.log"),
        "LLM_MOCK_MODE": True,
        "GEMINI_API_KEY": "super-secret-do-not-expose",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _seed_sample_data(db: DatabaseManager) -> None:
    now = datetime(2026, 12, 10, 6, 0, tzinfo=timezone.utc)
    clusters: list[StoryCluster] = []
    extractions: list[ExtractedStoryRecord] = []

    specs = [
        (
            "cl-verified",
            "Acme AI raises $30M Series B led by Sequoia Capital",
            "https://news.example.com/acme",
            "Acme AI raises $30M Series B led by Sequoia Capital to scale enterprise models.",
            "TechCrunch RSS",
            "extracted",
            ExtractionCategory.FUNDRAISING,
            FundraisingData(
                company="Acme AI",
                round="Series B",
                amount="$30M",
                investors=["Sequoia Capital"],
                summary="Acme AI raised $30M Series B led by Sequoia Capital.",
            ),
            True,
            False,
            [],
            [],
            90.0,
            "mock:gemini-3.5-flash",
        ),
        (
            "cl-review",
            "BetaLabs expanding engineering team",
            "https://news.example.com/betalabs",
            "BetaLabs is hiring ML Engineer roles across remote teams.",
            "Hacker News RSS",
            "extracted",
            ExtractionCategory.STARTUPS_HIRING,
            StartupsHiringData(
                company="BetaLabs",
                stage=None,
                notable_roles=["ML Engineer"],
                apply_or_source_url="https://news.example.com/betalabs",
            ),
            True,
            True,
            ["Low model confidence (0.62 < 0.70)"],
            [],
            65.0,
            "gemini-3.5-flash",
        ),
        (
            "cl-failed",
            "Thrive Capital backs Formal in $10M round",
            "https://news.example.com/formal",
            "Formal, a data security startup, raised $10M backed by Thrive Capital.",
            "VentureBeat HTML",
            "extracted",
            ExtractionCategory.FUNDRAISING,
            FundraisingData(
                company="Thrive Capital",
                round="Seed",
                amount="$10M",
                investors=["Formal"],
                summary="Thrive Capital raised funding.",
            ),
            False,
            True,
            ["Company mismatch: Thrive Capital appears in investor role rather than recipient."],
            ["Company mismatch: Thrive Capital appears in investor role rather than recipient."],
            40.0,
            "gemini-3.5-flash",
        ),
        (
            "cl-irrel",
            "Best mechanical keyboards of the year",
            "https://news.example.com/keyboards",
            "A buying guide comparing consumer switches and keycaps.",
            "TechCrunch RSS",
            "irrelevant",
            ExtractionCategory.IRRELEVANT,
            None,
            True,
            False,
            ["Consumer hardware review outside startup/AI/hiring focus."],
            [],
            0.0,
            "mock:gemini-3.5-flash",
        ),
    ]

    for idx, (
        cid,
        title,
        url,
        text,
        source_name,
        status_val,
        cat,
        data,
        verified,
        needs_review,
        review_reasons,
        unsupported,
        rank_score,
        model_label,
    ) in enumerate(specs):
        pub = now - timedelta(hours=idx)
        article = ArticleRecord(
            title=title,
            url=url,
            normalized_url=url,
            published_at=pub,
            source_name=source_name,
            clean_text=text,
            fetched_at=now,
            content_hash=compute_content_hash(title, text),
        )
        clusters.append(
            StoryCluster(
                cluster_id=cid,
                representative_title=title,
                representative_url=url,
                representative_clean_text=text,
                article_count=1,
                source_names=[source_name],
                source_urls=[url],
                normalized_urls=[url],
                published_dates=[pub],
                earliest_published_at=pub,
                latest_published_at=pub,
                articles=[article],
                cluster_reason="single_article_cluster",
            )
        )
        extractions.append(
            ExtractedStoryRecord(
                story_cluster_id=cid,
                status=status_val,  # type: ignore[arg-type]
                category=cat,
                extracted_data=data,
                source_urls=[url],
                confidence=0.92 if not needs_review else 0.62,
                needs_review=needs_review,
                review_reasons=review_reasons,
                extraction_model=model_label,
                extraction_timestamp=now,
                published_at=pub,
                verification=VerificationResult(
                    verified=verified,
                    unsupported_facts=unsupported,
                    verification_warnings=[],
                    needs_review=needs_review,
                    review_reasons=review_reasons,
                    checked_claims={"source_urls": True},
                ),
                ranking=RankingResult(
                    rank_score=rank_score,
                    recency_score=30.0 if rank_score > 0 else 0.0,
                    signal_quality_score=max(0.0, rank_score - 30.0),
                    ranking_reasons=["Seeded test score"],
                ),
            )
        )

    ed_old = EditionDocument(
        edition_id="edition-2026-12-09-001",
        generated_at=now - timedelta(days=1),
        date="2026-12-09",
        title="AI News Intelligence — Daily Digest",
        total_stories=0,
        section_counts=EditionSectionCounts(),
        sections=EditionSections(),
    )
    ed_new = EditionDocument(
        edition_id="edition-2026-12-10-001",
        generated_at=now,
        date="2026-12-10",
        title="AI News Intelligence — Daily Digest",
        total_stories=0,
        section_counts=EditionSectionCounts(),
        sections=EditionSections(),
    )

    with db.session_scope() as session:
        repo = NewsRepository(session)
        repo.save_clusters(clusters)
        for rec in extractions:
            repo.upsert_extraction(rec)
        repo.save_edition(ed_old, render_edition_markdown(ed_old))
        repo.save_edition(ed_new, render_edition_markdown(ed_new))


def test_system_status_and_secret_redaction(tmp_path: Path) -> None:
    # 1. Mock mode state
    settings_mock = _build_test_settings(tmp_path)
    app_mock = create_app(settings=settings_mock)
    with TestClient(app_mock) as client:
        _seed_sample_data(app_mock.state.db_manager)
        resp = client.get("/system/status")
        assert resp.status_code == 200
        assert "super-secret-do-not-expose" not in resp.text
        data = resp.json()
        assert data["fastapi_status"] == "healthy"
        assert data["database_connected"] is True
        assert data["database_target"] == "dashboard_api_test.db"
        assert data["metrics"]["articles_count"] == 4
        assert data["metrics"]["verified_count"] == 1
        assert data["metrics"]["needs_review_count"] == 1
        assert data["metrics"]["failed_verification_count"] == 1
        assert data["metrics"]["irrelevant_count"] == 1
        assert data["metrics"]["editions_count"] == 2
        assert data["llm"]["mock_mode"] is True
        assert data["llm"]["status_state"] == "mock"
        assert data["llm"]["inference_mode_label"] == "Mock Mode"
        assert data["llm"]["configured_model"] == "gemini-3.5-flash"

    # 2. Gemini Live state with valid probe
    settings_live = _build_test_settings(tmp_path, LLM_MOCK_MODE=False)
    app_live = create_app(settings=settings_live)
    live_probe = GeminiModelStatus(
        provider="gemini",
        configured_model="gemini-3.5-flash",
        api_key_configured=True,
        service_reachable=True,
        model_available=True,
        status_state="gemini_live",
        error_message=None,
    )
    with patch(
        "app.api.dashboard_routes.GeminiClient.check_model_available",
        new=AsyncMock(return_value=live_probe),
    ):
        with TestClient(app_live) as client:
            live_resp = client.get("/system/status")
            assert live_resp.status_code == 200
            llm_live = live_resp.json()["llm"]
            assert llm_live["status_state"] == "gemini_live"
            assert llm_live["inference_mode_label"] == "Gemini Live"
            assert llm_live["service_reachable"] is True
            assert llm_live["model_available"] is True

    # 3. Missing GEMINI_API_KEY in live mode reports explicit API Configuration Error
    settings_err = _build_test_settings(tmp_path, LLM_MOCK_MODE=False, GEMINI_API_KEY=None)
    app_err = create_app(settings=settings_err)
    with TestClient(app_err) as client:
        err_resp = client.get("/system/status")
        assert err_resp.status_code == 200
        llm_err = err_resp.json()["llm"]
        assert llm_err["status_state"] == "config_error"
        assert llm_err["inference_mode_label"] == "API Configuration Error"
        assert llm_err["api_key_configured"] is False


def test_sources_and_articles_and_editions_list_endpoints(tmp_path: Path) -> None:
    sources_yaml = tmp_path / "sources.yaml"
    sources_yaml.write_text(
        """
sources:
  - name: "Sample RSS"
    url: "https://example.com/feed.xml"
    type: rss
    enabled: true
  - name: "Sample HTML"
    url: "https://example.com/news"
    type: html
    enabled: false
""".strip(),
        encoding="utf-8",
    )
    settings = _build_test_settings(tmp_path, SOURCES_CONFIG_PATH=str(sources_yaml))
    app = create_app(settings=settings)

    with TestClient(app) as client:
        _seed_sample_data(app.state.db_manager)

        src_resp = client.get("/sources")
        assert src_resp.status_code == 200
        src_data = src_resp.json()
        assert src_data["total_sources"] == 2
        assert src_data["enabled_sources"] == 1
        assert src_data["rss_atom_sources"] == 1
        assert src_data["html_sources"] == 1

        art_resp = client.get("/articles")
        assert art_resp.status_code == 200
        art_data = art_resp.json()
        assert art_data["total_articles"] == 4
        assert art_data["total_clusters"] == 4
        assert art_data["source_counts"]["TechCrunch RSS"] == 2
        assert len(art_data["articles"]) == 4

        ed_resp = client.get("/editions")
        assert ed_resp.status_code == 200
        ed_data = ed_resp.json()
        assert ed_data["total_editions"] == 2
        assert [e["edition_id"] for e in ed_data["editions"]] == [
            "edition-2026-12-10-001",
            "edition-2026-12-09-001",
        ]


def test_extractions_endpoint_filtering_and_verification_rate(tmp_path: Path) -> None:
    settings = _build_test_settings(tmp_path)
    app = create_app(settings=settings)

    with TestClient(app) as client:
        _seed_sample_data(app.state.db_manager)

        all_resp = client.get("/extractions")
        assert all_resp.status_code == 200
        data = all_resp.json()
        assert data["total_extractions"] == 4
        assert data["extracted_count"] == 3
        assert data["verified_count"] == 1
        assert data["needs_review_count"] == 1
        assert data["failed_count"] == 1
        assert data["irrelevant_count"] == 1
        # 1 verified out of 3 valid editorial records = 33.3%
        assert data["verification_rate"] == 33.3

        failed_resp = client.get("/extractions", params={"review_status": "failed"})
        assert failed_resp.status_code == 200
        failed_items = failed_resp.json()["items"]
        assert len(failed_items) == 1
        assert failed_items[0]["story_cluster_id"] == "cl-failed"
        assert failed_items[0]["eligible_for_digest"] is False
        assert failed_items[0]["is_mock_result"] is False


def test_ingestion_and_extraction_run_endpoints_and_locks(tmp_path: Path) -> None:
    settings = _build_test_settings(tmp_path)
    app = create_app(settings=settings)

    now = datetime.now(timezone.utc)
    fake_ingest_summary = IngestionRunSummary(
        run_id="run-1",
        started_at=now,
        completed_at=now,
        total_sources_configured=3,
        sources_enabled=3,
        sources_succeeded=3,
        sources_failed=0,
        total_items_fetched=10,
        valid_articles=9,
        invalid_articles=1,
        duplicate_articles_identified=2,
        duplicate_groups_merged=1,
        story_clusters_created=7,
        articles_saved=7,
        clusters_saved=7,
        source_results=[
            SourceFetchStats(
                source_name="TechCrunch",
                source_url="https://techcrunch.com/feed/",
                source_type="rss",
                status="success",
                items_fetched=10,
            )
        ],
    )
    fake_extract_summary = ExtractionRunSummary(
        run_id="ext-1",
        started_at=now,
        completed_at=now,
        model_name="mock:gemini-3.5-flash",
        mock_mode=True,
        total_clusters_available=7,
        clusters_processed=7,
        clusters_skipped_cached=0,
        irrelevant_clusters_filtered=2,
        extracted_count=5,
        failed_count=0,
        verified_count=4,
        needs_review_count=1,
        category_counts={"FUNDRAISING": 2, "COMPANY_SPOTLIGHT": 3},
        llm_calls=0,
        input_tokens=0,
        output_tokens=0,
        total_tokens=0,
        thoughts_tokens=0,
        cached_tokens=0,
        estimated_cost_usd=None,
        usage_source="mock_zero",
        duration_seconds=0.12,
    )

    with TestClient(app) as client:
        with patch(
            "app.api.dashboard_routes.run_ingestion_pipeline",
            new=AsyncMock(return_value=fake_ingest_summary),
        ):
            ing_resp = client.post("/ingestion/run")
            assert ing_resp.status_code == 200
            assert ing_resp.json()["run"]["valid_articles"] == 9

        # Concurrency guard 409 check on ingestion_lock
        app.state.ingestion_lock._locked = True
        try:
            conflict_resp = client.post("/ingestion/run")
            assert conflict_resp.status_code == 409
        finally:
            app.state.ingestion_lock._locked = False

        with patch(
            "app.api.dashboard_routes.run_phase2_pipeline",
            new=AsyncMock(return_value=(fake_extract_summary, [])),
        ):
            ext_resp = client.post("/extraction/run", json={"force_reprocess": False})
            assert ext_resp.status_code == 200
            run_json = ext_resp.json()["run"]
            assert run_json["extracted_count"] == 5
            assert run_json["usage_source"] == "mock_zero"
            assert run_json["llm_calls"] == 0
            assert run_json["total_tokens"] == 0
            assert run_json["estimated_cost_usd"] is None

        with patch(
            "app.api.dashboard_routes.run_phase2_pipeline",
            new=AsyncMock(side_effect=LLMConfigurationError("GEMINI_API_KEY is missing or empty.")),
        ):
            cfg_resp = client.post("/extraction/run", json={"mock_mode": False})
            assert cfg_resp.status_code == 400
            assert "api configuration error" in cfg_resp.json()["detail"].lower()

        with patch(
            "app.api.dashboard_routes.run_phase2_pipeline",
            new=AsyncMock(side_effect=LLMRateLimitError("Rate limit exceeded")),
        ):
            rate_resp = client.post("/extraction/run", json={"mock_mode": False})
            assert rate_resp.status_code == 429

        with patch(
            "app.api.dashboard_routes.run_phase2_pipeline",
            new=AsyncMock(side_effect=LLMUnavailableError("Cannot reach Gemini API")),
        ):
            unavail_resp = client.post("/extraction/run", json={"mock_mode": False})
            assert unavail_resp.status_code == 503
            assert "unavailable" in unavail_resp.json()["detail"].lower()


def test_extractions_endpoint_serializes_usage_and_cost_metrics(tmp_path: Path) -> None:
    settings = _build_test_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        _seed_sample_data(app.state.db_manager)
        now = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
        with app.state.db_manager.session_scope() as session:
            NewsRepository(session).save_extraction_run_summary(
                ExtractionRunSummary(
                    run_id="ext-usage-api-1",
                    started_at=now,
                    completed_at=now + timedelta(seconds=8),
                    model_name="gemini-3.5-flash",
                    mock_mode=False,
                    total_clusters_available=3,
                    clusters_processed=3,
                    clusters_skipped_cached=0,
                    irrelevant_clusters_filtered=0,
                    extracted_count=3,
                    failed_count=0,
                    verified_count=2,
                    needs_review_count=1,
                    category_counts={"FUNDRAISING": 2, "STARTUPS_HIRING": 1},
                    llm_calls=3,
                    input_tokens=1500,
                    output_tokens=450,
                    total_tokens=2000,
                    thoughts_tokens=50,
                    cached_tokens=120,
                    estimated_cost_usd=0.00033,
                    usage_source="api_metadata",
                    duration_seconds=8.0,
                )
            )

        resp = client.get("/extractions")
        assert resp.status_code == 200
        latest = resp.json()["latest_run"]
        assert latest["run_id"] == "ext-usage-api-1"
        assert latest["model_name"] == "gemini-3.5-flash"
        assert latest["llm_calls"] == 3
        assert latest["input_tokens"] == 1500
        assert latest["output_tokens"] == 450
        assert latest["total_tokens"] == 2000
        assert latest["thoughts_tokens"] == 50
        assert latest["cached_tokens"] == 120
        assert latest["estimated_cost_usd"] == 0.00033
        assert latest["usage_source"] == "api_metadata"
        assert latest["duration_seconds"] == 8.0
