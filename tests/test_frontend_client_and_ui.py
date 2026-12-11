"""Automated unit and Streamlit AppTest suite for the frontend dashboard."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
import respx
from streamlit.testing.v1 import AppTest

from frontend.api_client import BackendAPIClient, BackendAPIError
from frontend.components.status_badges import verification_badge_spec
from frontend.config import CONFIG_ERROR_NOTICE, LIVE_MODE_NOTICE, MOCK_MODE_NOTICE
from frontend.utils.cache import clear_all_data_caches
from frontend.utils.formatting import (
    format_category,
    format_compact_timestamp,
    format_optional,
    format_timestamp,
    truncate_text,
)


def _sample_status(
    *,
    mock_mode: bool = True,
    gemini_ok: bool = False,
    status_state: str | None = None,
    api_key_configured: bool = False,
) -> dict[str, Any]:
    state = status_state or ("mock" if mock_mode else ("gemini_live" if gemini_ok else "config_error"))
    label_map = {
        "mock": "Mock Mode",
        "gemini_live": "Gemini Live",
        "config_error": "API Configuration Error",
        "api_error": "Gemini API Error",
    }
    err_msg = None
    if state == "config_error":
        err_msg = "GEMINI_API_KEY is missing or empty."
    elif state == "api_error":
        err_msg = "Gemini API unreachable."

    return {
        "app_name": "AI News Intelligence Platform",
        "app_version": "0.1.0",
        "environment": "development",
        "python_version": "3.11.9",
        "fastapi_status": "healthy",
        "database_connected": True,
        "database_status": "healthy",
        "database_backend": "sqlite",
        "database_target": "data/news_intelligence.db",
        "metrics": {
            "articles_count": 5,
            "clusters_count": 4,
            "extractions_count": 4,
            "extracted_stories_count": 3,
            "verified_count": 1,
            "needs_review_count": 1,
            "failed_verification_count": 1,
            "irrelevant_count": 1,
            "editions_count": 1,
        },
        "llm": {
            "provider": "gemini",
            "configured_model": "gemini-3.5-flash",
            "api_key_configured": api_key_configured or gemini_ok,
            "service_reachable": gemini_ok,
            "model_available": gemini_ok,
            "mock_mode": mock_mode,
            "status_state": state,
            "inference_mode_label": label_map[state],
            "error_message": err_msg,
        },
        "pipeline_state": {"ingestion_running": False, "extraction_running": False},
        "checked_at": "2026-12-10T01:00:00Z",
    }


def _sample_scheduler_status(
    *,
    enabled: bool = True,
    running: bool = True,
    paused: bool = False,
    ingestion_running: bool = False,
    last_run_status: str | None = "success",
    error_message: str | None = None,
) -> dict[str, Any]:
    return {
        "enabled": enabled,
        "running": running,
        "paused": paused,
        "interval_minutes": 60,
        "auto_start": True,
        "next_run_time": "2026-12-10T02:00:00Z" if (running and not paused and enabled) else None,
        "last_run_time": "2026-12-10T00:50:00Z" if last_run_status else None,
        "last_run_status": last_run_status,
        "last_run_duration": 1.8 if last_run_status else None,
        "last_run_articles": 2 if last_run_status else None,
        "last_run_trigger_type": "scheduled" if last_run_status else None,
        "current_run_started_at": "2026-12-10T01:05:00Z" if ingestion_running else None,
        "ingestion_running": ingestion_running,
        "error_message": error_message,
    }


def _sample_sources() -> dict[str, Any]:
    return {
        "total_sources": 2,
        "enabled_sources": 2,
        "rss_atom_sources": 1,
        "html_sources": 1,
        "sources": [
            {
                "name": "TechCrunch Startups",
                "url": "https://techcrunch.com/category/startups/feed/",
                "type": "rss",
                "enabled": True,
                "timeout": 15.0,
                "max_items": 15,
                "category": "startups",
            },
            {
                "name": "Anthropic News",
                "url": "https://www.anthropic.com/news",
                "type": "html",
                "enabled": True,
                "timeout": 15.0,
                "max_items": 15,
                "category": "ai",
            },
        ],
    }


def _sample_articles() -> dict[str, Any]:
    return {
        "total_articles": 2,
        "total_clusters": 2,
        "source_counts": {"TechCrunch Startups": 1, "Anthropic News": 1},
        "articles": [
            {
                "title": "Acme AI closes $25M Series B",
                "url": "https://techcrunch.com/acme-series-b",
                "normalized_url": "https://techcrunch.com/acme-series-b",
                "published_at": "2026-12-10T00:30:00Z",
                "source_name": "TechCrunch Startups",
                "clean_text": "Acme AI closed a $25M Series B funding round.",
                "fetched_at": "2026-12-10T00:45:00Z",
                "content_hash": "a" * 64,
                "extraction_status": "complete",
                "is_duplicate": False,
            },
            {
                "title": "CloudCore expanding ML team",
                "url": "https://www.anthropic.com/news/cloudcore",
                "normalized_url": "https://www.anthropic.com/news/cloudcore",
                "published_at": None,
                "source_name": "Anthropic News",
                "clean_text": "CloudCore is hiring ML Engineers.",
                "fetched_at": "2026-12-10T00:50:00Z",
                "content_hash": "b" * 64,
                "extraction_status": "partial",
                "is_duplicate": False,
            },
        ],
        "latest_ingestion_run": {
            "run_id": "run-test-1",
            "started_at": "2026-12-10T00:44:00Z",
            "completed_at": "2026-12-10T00:50:00Z",
            "total_sources_configured": 2,
            "sources_enabled": 2,
            "sources_succeeded": 2,
            "sources_failed": 0,
            "total_items_fetched": 2,
            "valid_articles": 2,
            "invalid_articles": 0,
            "duplicate_articles_identified": 0,
            "duplicate_groups_merged": 0,
            "story_clusters_created": 2,
            "articles_saved": 2,
            "clusters_saved": 2,
            "source_results": [
                {
                    "source_name": "TechCrunch Startups",
                    "source_url": "https://techcrunch.com/category/startups/feed/",
                    "source_type": "rss",
                    "status": "success",
                    "items_fetched": 1,
                    "error_message": None,
                    "duration_ms": 110.2,
                }
            ],
        },
        "recent_runs": [],
    }


def _sample_extractions(*, mock_mode: bool = True) -> dict[str, Any]:
    return {
        "total_extractions": 3,
        "extracted_count": 3,
        "verified_count": 1,
        "needs_review_count": 1,
        "failed_count": 1,
        "irrelevant_count": 0,
        "verification_rate": 33.3,
        "category_counts": {
            "FUNDRAISING": 2,
            "TALENT_LEADERSHIP_MOVES": 0,
            "STARTUPS_HIRING": 1,
            "COMPANY_SPOTLIGHT": 0,
        },
        "model_name": "gemini-3.5-flash",
        "mock_mode": mock_mode,
        "llm_provider": "gemini",
        "api_key_configured": not mock_mode,
        "latest_run": {
            "run_id": "ext-run-1",
            "started_at": "2026-12-10T00:55:00Z",
            "completed_at": "2026-12-10T00:56:00Z",
            "model_name": "mock:gemini-3.5-flash" if mock_mode else "gemini-3.5-flash",
            "mock_mode": mock_mode,
            "total_clusters_available": 3,
            "clusters_processed": 3,
            "clusters_skipped_cached": 0,
            "irrelevant_clusters_filtered": 0,
            "extracted_count": 3,
            "failed_count": 0,
            "verified_count": 1,
            "needs_review_count": 2,
            "category_counts": {"FUNDRAISING": 2, "STARTUPS_HIRING": 1},
            "llm_calls": 0 if mock_mode else 3,
            "input_tokens": 0 if mock_mode else 1800,
            "output_tokens": 0 if mock_mode else 420,
            "total_tokens": 0 if mock_mode else 2220,
            "thoughts_tokens": 0,
            "cached_tokens": 0,
            "estimated_cost_usd": None if mock_mode else 0.000348,
            "usage_source": "mock_zero" if mock_mode else "api_metadata",
            "duration_seconds": 0.45 if mock_mode else 4.25,
        },
        "recent_runs": [],
        "items": [
            {
                "story_cluster_id": "cl-1",
                "headline": "Acme AI closes $25M Series B",
                "source_names": ["TechCrunch Startups"],
                "article_count": 1,
                "status": "extracted",
                "category": "FUNDRAISING",
                "company": "Acme AI",
                "extracted_data": {
                    "company": "Acme AI",
                    "round": "Series B",
                    "amount": "$25M",
                    "investors": [],
                    "summary": "Acme AI closed $25M Series B.",
                },
                "source_urls": ["https://techcrunch.com/acme-series-b"],
                "confidence": 0.92,
                "needs_review": False,
                "verification_badge": "verified",
                "eligible_for_digest": True,
                "review_reasons": [],
                "extraction_model": "mock:gemini-3.5-flash" if mock_mode else "gemini-3.5-flash",
                "is_mock_result": mock_mode,
                "extraction_timestamp": "2026-12-10T00:56:00Z",
                "published_at": "2026-12-10T00:30:00Z",
                "verification": {
                    "verified": True,
                    "unsupported_facts": [],
                    "verification_warnings": [],
                    "needs_review": False,
                    "review_reasons": [],
                    "checked_claims": {"source_urls": True, "company": True},
                },
                "ranking": {
                    "rank_score": 88.0,
                    "recency_score": 38.0,
                    "signal_quality_score": 50.0,
                    "ranking_reasons": ["Strong recency"],
                },
            },
            {
                "story_cluster_id": "cl-2",
                "headline": "CloudCore expanding ML team",
                "source_names": ["Anthropic News"],
                "article_count": 1,
                "status": "extracted",
                "category": "STARTUPS_HIRING",
                "company": "CloudCore",
                "extracted_data": {
                    "company": "CloudCore",
                    "stage": None,
                    "notable_roles": ["ML Engineer"],
                    "apply_or_source_url": None,
                },
                "source_urls": ["https://www.anthropic.com/news/cloudcore"],
                "confidence": 0.65,
                "needs_review": True,
                "verification_badge": "needs_review",
                "eligible_for_digest": True,
                "review_reasons": ["Low model confidence (0.65 < 0.70)"],
                "extraction_model": "gemini-3.5-flash",
                "is_mock_result": False,
                "extraction_timestamp": "2026-12-10T00:56:00Z",
                "published_at": None,
                "verification": {
                    "verified": True,
                    "unsupported_facts": [],
                    "verification_warnings": [],
                    "needs_review": True,
                    "review_reasons": ["Low model confidence (0.65 < 0.70)"],
                    "checked_claims": {"source_urls": True, "company": True},
                },
                "ranking": {
                    "rank_score": 60.0,
                    "recency_score": 15.0,
                    "signal_quality_score": 45.0,
                    "ranking_reasons": ["Missing published_at"],
                },
            },
            {
                "story_cluster_id": "cl-3",
                "headline": "Thrive backs Formal",
                "source_names": ["TechCrunch Startups"],
                "article_count": 1,
                "status": "extracted",
                "category": "FUNDRAISING",
                "company": "Thrive",
                "extracted_data": {
                    "company": "Thrive",
                    "round": None,
                    "amount": None,
                    "investors": [],
                    "summary": "Thrive backed Formal.",
                },
                "source_urls": ["https://techcrunch.com/formal"],
                "confidence": 0.85,
                "needs_review": True,
                "verification_badge": "failed",
                "eligible_for_digest": False,
                "review_reasons": ["Company misidentified as investor role."],
                "extraction_model": "gemini-3.5-flash",
                "is_mock_result": False,
                "extraction_timestamp": "2026-12-10T00:56:00Z",
                "published_at": "2026-12-10T00:20:00Z",
                "verification": {
                    "verified": False,
                    "unsupported_facts": ["Company misidentified as investor role."],
                    "verification_warnings": [],
                    "needs_review": True,
                    "review_reasons": ["Company misidentified as investor role."],
                    "checked_claims": {"source_urls": True, "company": False},
                },
                "ranking": None,
            },
        ],
    }


def _sample_edition(edition_id: str = "edition-2026-12-10-001") -> dict[str, Any]:
    return {
        "edition_id": edition_id,
        "generated_at": "2026-12-10T01:00:00Z",
        "date": "2026-12-10",
        "title": "AI News Intelligence — Daily Digest",
        "total_stories": 1,
        "section_counts": {
            "fundraising": 1,
            "talent_leadership_moves": 0,
            "startups_hiring": 0,
            "company_spotlight": 0,
        },
        "sections": {
            "fundraising": [
                {
                    "story_cluster_id": "cl-1",
                    "company": "Acme AI",
                    "round": "Series B",
                    "amount": "$25M",
                    "investors": ["Sequoia Capital"],
                    "summary": "Acme AI raised $25M Series B led by Sequoia Capital.",
                    "source_urls": ["https://techcrunch.com/acme-series-b"],
                    "published_at": "2026-12-10T00:30:00Z",
                    "needs_review": False,
                    "verification_status": "verified",
                    "review_reasons": [],
                    "rank_score": 88.0,
                }
            ],
            "talent_leadership_moves": [],
            "startups_hiring": [],
            "company_spotlight": [],
        },
        "markdown": "# AI News Intelligence — Daily Digest\n\n## 1. Fundraising\n- **Acme AI**\n",
    }


def test_formatting_and_badge_utilities() -> None:
    assert format_timestamp(None) == "Date unavailable"
    assert format_timestamp("") == "Date unavailable"
    assert format_timestamp("2026-12-10T05:30:00Z") == "2026-12-10 05:30 UTC"
    assert format_compact_timestamp(None) == "Never"
    assert format_compact_timestamp("2026-12-10T05:30:00Z") == "Dec 10, 05:30 UTC"
    assert format_optional(None) == "Not disclosed"
    assert format_optional([]) == "Not disclosed"
    assert format_optional(["ML Engineer", "Backend Engineer"]) == "ML Engineer, Backend Engineer"
    assert format_category("TALENT_LEADERSHIP_MOVES") == "Talent / Leadership Moves"
    assert truncate_text("Hello world example sentence", max_chars=15).endswith("…")
    assert verification_badge_spec("verified")[0] == "Verified"
    assert verification_badge_spec("needs_review")[1] == "orange"
    assert verification_badge_spec("failed")[1] == "red"


@respx.mock
def test_backend_api_client_success_and_error_handling() -> None:
    base = "http://127.0.0.1:8000"
    respx.get(f"{base}/health").mock(return_value=httpx.Response(200, json={"status": "healthy"}))
    respx.get(f"{base}/editions/latest").mock(
        return_value=httpx.Response(404, json={"detail": "No edition found"})
    )
    respx.post(f"{base}/ingestion/run").mock(
        return_value=httpx.Response(409, json={"detail": "Already running"})
    )
    respx.post(f"{base}/extraction/run").mock(
        return_value=httpx.Response(503, json={"detail": "Gemini API unreachable"})
    )
    respx.get(f"{base}/scheduler/status").mock(
        return_value=httpx.Response(200, json=_sample_scheduler_status())
    )
    respx.post(f"{base}/scheduler/pause").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "success",
                "message": "Scheduler paused.",
                "scheduler": _sample_scheduler_status(paused=True),
            },
        )
    )
    respx.post(f"{base}/scheduler/resume").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "success",
                "message": "Scheduler resumed.",
                "scheduler": _sample_scheduler_status(paused=False),
            },
        )
    )
    respx.post(f"{base}/scheduler/stop").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "success",
                "message": "Scheduler stopped.",
                "scheduler": _sample_scheduler_status(running=False),
            },
        )
    )
    respx.post(f"{base}/scheduler/start").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "success",
                "message": "Scheduler started successfully.",
                "scheduler": _sample_scheduler_status(running=True),
            },
        )
    )
    respx.post(f"{base}/scheduler/run-now").mock(
        return_value=httpx.Response(409, json={"detail": "An ingestion run is already in progress."})
    )

    client = BackendAPIClient(base_url=base)
    ok, payload, latency, err = client.measure_health()
    assert ok is True
    assert payload == {"status": "healthy"}
    assert latency is not None and err is None
    assert client.get_latest_edition() is None

    with pytest.raises(BackendAPIError) as exc_409:
        client.trigger_ingestion()
    assert exc_409.value.status_code == 409

    with pytest.raises(BackendAPIError) as exc_503:
        client.trigger_extraction()
    assert exc_503.value.status_code == 503

    respx.get(f"{base}/system/status").mock(side_effect=httpx.ConnectError("Connection refused"))
    with pytest.raises(BackendAPIError) as exc_conn:
        client.get_system_status()
    assert exc_conn.value.is_connection_error is True

    respx.get(f"{base}/sources").mock(side_effect=httpx.ReadTimeout("Timed out"))
    with pytest.raises(BackendAPIError) as exc_to:
        client.get_sources()
    assert exc_to.value.is_timeout is True

    sched = client.get_scheduler_status()
    assert sched["enabled"] is True
    assert sched["interval_minutes"] == 60
    assert client.pause_scheduler()["scheduler"]["paused"] is True
    assert client.resume_scheduler()["scheduler"]["paused"] is False
    assert client.stop_scheduler()["scheduler"]["running"] is False
    assert client.start_scheduler()["scheduler"]["running"] is True
    with pytest.raises(BackendAPIError) as exc_sched_409:
        client.run_scheduler_now()
    assert exc_sched_409.value.status_code == 409


DASHBOARD_SCRIPT = str(Path(__file__).resolve().parents[1] / "frontend" / "dashboard.py")


def test_streamlit_apptest_offline_backend_handles_disconnect_cleanly() -> None:
    clear_all_data_caches()
    offline_client = MagicMock(spec=BackendAPIClient)
    offline_client.measure_health.return_value = (False, None, 12.0, "Connection refused")
    err = BackendAPIError("Cannot reach FastAPI backend", is_connection_error=True)
    offline_client.get_system_status.side_effect = err
    offline_client.get_scheduler_status.side_effect = err
    offline_client.get_sources.side_effect = err
    offline_client.get_articles.side_effect = err
    offline_client.get_extractions.side_effect = err
    offline_client.list_editions.side_effect = err

    with patch("frontend.utils.cache.get_api_client", return_value=offline_client):
        at = AppTest.from_file(DASHBOARD_SCRIPT, default_timeout=15)
        at.run()
        assert not at.exception
        assert any("FastAPI backend unavailable" in e.value for e in at.error)

        for page_path in (
            "app_pages/news_digest.py",
            "app_pages/settings.py",
        ):
            at.switch_page(page_path).run()
            assert not at.exception
            assert any("FastAPI backend unavailable" in e.value for e in at.error)


def test_streamlit_apptest_all_pages_render_real_data_and_actions() -> None:
    clear_all_data_caches()
    mock_client = MagicMock(spec=BackendAPIClient)
    mock_client.measure_health.return_value = (True, {"status": "healthy"}, 14.5, None)
    mock_client.get_system_status.return_value = _sample_status(mock_mode=True, gemini_ok=False)
    mock_client.get_scheduler_status.return_value = _sample_scheduler_status()
    mock_client.get_sources.return_value = _sample_sources()
    mock_client.get_articles.return_value = _sample_articles()
    mock_client.get_extractions.return_value = _sample_extractions(mock_mode=True)
    mock_client.list_editions.return_value = {
        "total_editions": 1,
        "editions": [
            {
                "edition_id": "edition-2026-12-10-001",
                "generated_at": "2026-12-10T01:00:00Z",
                "date": "2026-12-10",
                "title": "AI News Intelligence — Daily Digest",
                "total_stories": 1,
                "section_counts": {
                    "fundraising": 1,
                    "talent_leadership_moves": 0,
                    "startups_hiring": 0,
                    "company_spotlight": 0,
                },
            }
        ],
    }
    mock_client.get_latest_edition.return_value = _sample_edition("edition-2026-12-10-001")
    mock_client.get_edition_by_id.return_value = _sample_edition("edition-2026-12-10-001")
    mock_client.trigger_ingestion.return_value = {
        "status": "success",
        "message": "Ingested 2 valid articles.",
        "run": _sample_articles()["latest_ingestion_run"],
    }
    mock_client.generate_edition.return_value = {
        "status": "success",
        "message": "Edition generated successfully",
        "edition_id": "edition-2026-12-10-002",
        "total_stories": 1,
        "section_counts": {
            "fundraising": 1,
            "talent_leadership_moves": 0,
            "startups_hiring": 0,
            "company_spotlight": 0,
        },
        "generated_at": "2026-12-10T01:05:00Z",
    }

    with patch("frontend.utils.cache.get_api_client", return_value=mock_client):
        # Workflow 1: Dashboard (exact 6 metrics, no charts/tables, compact Latest News, Generate Edition CTA)
        at = AppTest.from_file(DASHBOARD_SCRIPT, default_timeout=15).run()
        assert not at.exception
        assert at.title[0].value == "Dashboard"
        assert [m.label for m in at.metric] == [
            "Total collected articles",
            "Active news sources",
            "Verified stories",
            "Latest collection",
            "Backend status",
            "Gemini status",
        ]
        assert at.metric[0].value == "5"
        assert at.metric[1].value == "2"
        assert at.metric[2].value == "1"
        assert at.metric[4].value == "Connected"
        assert at.metric[5].value == "Mock Mode"
        assert not at.echarts_chart
        assert not at.dataframe
        dash_md = "\n".join(m.value for m in at.markdown).replace("\\", "")
        assert "Acme AI closes $25M Series B" in dash_md
        assert "TechCrunch Startups" in dash_md
        assert "Fundraising" in dash_md
        assert "Verified" in dash_md

        at.button(key="dashboard_generate_edition_btn").click().run()
        assert not at.exception
        assert mock_client.generate_edition.called

        # Workflow 2: News Digest (4 editorial sections, article cards, Markdown/JSON options, empty states)
        at.switch_page("app_pages/news_digest.py").run()
        assert not at.exception
        subheaders = [s.value for s in at.subheader]
        assert "1. Fundraising" in subheaders[0]
        assert "2. Talent / Leadership Moves" in subheaders[1]
        assert "3. Startups Hiring" in subheaders[2]
        assert "4. Company Spotlight" in subheaders[3]
        assert any("No qualifying stories in this category." in c.value for c in at.caption)
        digest_cards_md = "\n".join(m.value for m in at.markdown).replace("\\", "")
        assert "Acme AI closes $25M Series B" in digest_cards_md
        assert "Acme AI" in digest_cards_md
        assert "Verified" in digest_cards_md
        dl_nodes = at.get("download_button")
        assert len(dl_nodes) == 2

        at.segmented_control(key="digest_view_mode").set_value("Markdown").run()
        assert not at.exception
        assert any("Acme AI" in c.value for c in at.code)

        at.segmented_control(key="digest_view_mode").set_value("JSON").run()
        assert not at.exception
        assert len(at.get("json")) >= 1

        # Workflow 3: Settings default view (sources, Gemini model, scheduler, token usage; advanced diagnostics hidden)
        at.switch_page("app_pages/settings.py").run()
        assert not at.exception
        settings_md = "\n".join(m.value for m in at.markdown)
        assert "TechCrunch Startups" in settings_md
        assert "gemini-3.5-flash" in settings_md
        assert "Token Usage & Cost" in settings_md
        assert "mock_zero" in settings_md
        assert "Unavailable (rate unset)" in settings_md
        assert "FastAPI & SQLite Diagnostics" not in settings_md
        assert any(MOCK_MODE_NOTICE in w.value for w in at.warning)

        # Workflow 4: Settings -> Advanced diagnostics -> AI Extraction
        at.session_state["settings_advanced_expander"] = True
        at.run()
        assert not at.exception
        adv_ai_md = "\n".join(m.value for m in at.markdown)
        assert "Acme AI" in adv_ai_md

        # Workflow 5: Settings -> Advanced -> Fact Verification
        at.segmented_control(key="settings_advanced_tab").set_value("Fact Verification").run()
        assert not at.exception
        at.selectbox(key="verif_filter_status").select("failed").run()
        assert not at.exception
        assert any("Company misidentified as investor role." in e.value for e in at.error)

        # Workflow 6a: Settings -> Advanced -> Ingestion History
        at.segmented_control(key="settings_advanced_tab").set_value("Ingestion History").run()
        assert not at.exception
        assert len(at.dataframe) >= 2

        # Workflow 6b: Settings -> Advanced -> System Diagnostics (zero secrets leaked)
        at.segmented_control(key="settings_advanced_tab").set_value("System Diagnostics").run()
        assert not at.exception
        diag_md = "\n".join(m.value for m in at.markdown)
        assert "data/news_intelligence.db" in diag_md
        assert "GEMINI_API_KEY" not in diag_md

    # Verify Gemini Live mode and API error banners inside Settings + Advanced AI Extraction
    clear_all_data_caches()
    mock_client.get_system_status.return_value = _sample_status(mock_mode=False, gemini_ok=True)
    mock_client.get_extractions.return_value = _sample_extractions(mock_mode=False)
    with patch("frontend.utils.cache.get_api_client", return_value=mock_client):
        at_live = AppTest.from_file(DASHBOARD_SCRIPT, default_timeout=15).run()
        at_live.switch_page("app_pages/settings.py").run()
        assert not at_live.exception
        assert any(LIVE_MODE_NOTICE in info.value for info in at_live.info)

        at_live.session_state["settings_advanced_expander"] = True
        at_live.run()
        live_ai_md = "\n".join(m.value for m in at_live.markdown)
        assert "api_metadata" in live_ai_md
        assert "2,220" in live_ai_md
        assert "$0.000348" in live_ai_md

        mock_client.trigger_extraction.side_effect = BackendAPIError(
            "Gemini API service unavailable",
            status_code=503,
        )
        at_live.button(key="extract_new_stories_btn").click().run()
        assert not at_live.exception
        assert any("Gemini API inference is unavailable" in e.value for e in at_live.error)

        at_live.switch_page("app_pages/news_digest.py").run()
        assert not at_live.exception
        at_live.button(key="generate_new_edition_btn").click().run()
        assert not at_live.exception
        assert mock_client.generate_edition.called

    # Verify explicit API Configuration Error banner when live mode lacks API key
    clear_all_data_caches()
    mock_client.get_system_status.return_value = _sample_status(
        mock_mode=False,
        gemini_ok=False,
        status_state="config_error",
        api_key_configured=False,
    )
    with patch("frontend.utils.cache.get_api_client", return_value=mock_client):
        at_cfg = AppTest.from_file(DASHBOARD_SCRIPT, default_timeout=15).run()
        at_cfg.switch_page("app_pages/settings.py").run()
        assert not at_cfg.exception
        assert any(CONFIG_ERROR_NOTICE in e.value for e in at_cfg.error)


def test_streamlit_apptest_empty_database_and_no_edition_state() -> None:
    clear_all_data_caches()
    empty_client = MagicMock(spec=BackendAPIClient)
    empty_client.measure_health.return_value = (True, {"status": "healthy"}, 8.0, None)
    empty_status = _sample_status(mock_mode=True, gemini_ok=False)
    empty_status["metrics"] = {
        "articles_count": 0,
        "clusters_count": 0,
        "extractions_count": 0,
        "extracted_stories_count": 0,
        "verified_count": 0,
        "needs_review_count": 0,
        "failed_verification_count": 0,
        "irrelevant_count": 0,
        "editions_count": 0,
    }
    empty_client.get_system_status.return_value = empty_status
    empty_client.get_scheduler_status.return_value = _sample_scheduler_status(last_run_status=None)
    empty_client.get_sources.return_value = {
        "total_sources": 0,
        "enabled_sources": 0,
        "rss_atom_sources": 0,
        "html_sources": 0,
        "sources": [],
    }
    empty_client.get_articles.return_value = {
        "total_articles": 0,
        "total_clusters": 0,
        "source_counts": {},
        "articles": [],
        "latest_ingestion_run": None,
        "recent_runs": [],
    }
    empty_client.get_extractions.return_value = {
        "total_extractions": 0,
        "extracted_count": 0,
        "verified_count": 0,
        "needs_review_count": 0,
        "failed_count": 0,
        "irrelevant_count": 0,
        "verification_rate": None,
        "category_counts": {},
        "model_name": "gemini-3.5-flash",
        "mock_mode": True,
        "llm_provider": "gemini",
        "api_key_configured": False,
        "latest_run": None,
        "recent_runs": [],
        "items": [],
    }
    empty_client.list_editions.return_value = {"total_editions": 0, "editions": []}
    empty_client.get_latest_edition.return_value = None

    with patch("frontend.utils.cache.get_api_client", return_value=empty_client):
        at = AppTest.from_file(DASHBOARD_SCRIPT, default_timeout=15).run()
        assert not at.exception
        assert at.metric[0].value == "0"
        assert at.metric[1].value == "0"
        assert at.metric[2].value == "0"
        assert any("No news articles collected yet" in i.value for i in at.info)

        at.switch_page("app_pages/news_digest.py").run()
        assert not at.exception
        assert any("No digest edition is currently stored" in i.value for i in at.info)

        at.switch_page("app_pages/settings.py").run()
        assert not at.exception
        assert any("No news sources configured" in i.value for i in at.info)

        at.session_state["settings_advanced_expander"] = True
        at.run()
        at.segmented_control(key="settings_advanced_tab").set_value("Fact Verification").run()
        assert not at.exception
        assert any(m.value == "N/A" for m in at.metric)


def test_streamlit_apptest_scheduler_controls_and_conflict_handling() -> None:
    clear_all_data_caches()
    state = {"status": _sample_scheduler_status(running=True, paused=False)}

    mock_client = MagicMock(spec=BackendAPIClient)
    mock_client.measure_health.return_value = (True, {"status": "healthy"}, 10.0, None)
    mock_client.get_system_status.return_value = _sample_status(mock_mode=False, gemini_ok=True)
    mock_client.get_sources.return_value = _sample_sources()
    mock_client.get_articles.return_value = _sample_articles()
    mock_client.get_extractions.return_value = _sample_extractions(mock_mode=False)
    mock_client.get_scheduler_status.side_effect = lambda: dict(state["status"])

    def _pause() -> dict[str, Any]:
        state["status"] = _sample_scheduler_status(running=True, paused=True)
        return {"status": "success", "message": "Scheduler paused.", "scheduler": state["status"]}

    def _resume() -> dict[str, Any]:
        state["status"] = _sample_scheduler_status(running=True, paused=False)
        return {"status": "success", "message": "Scheduler resumed.", "scheduler": state["status"]}

    def _stop() -> dict[str, Any]:
        state["status"] = _sample_scheduler_status(running=False, paused=False)
        return {"status": "success", "message": "Scheduler stopped.", "scheduler": state["status"]}

    def _start() -> dict[str, Any]:
        state["status"] = _sample_scheduler_status(running=True, paused=False)
        return {
            "status": "success",
            "message": "Scheduler started successfully.",
            "scheduler": state["status"],
        }

    mock_client.pause_scheduler.side_effect = _pause
    mock_client.resume_scheduler.side_effect = _resume
    mock_client.stop_scheduler.side_effect = _stop
    mock_client.start_scheduler.side_effect = _start
    mock_client.run_scheduler_now.return_value = {
        "status": "success",
        "message": "Ingested 2 valid articles across 2/2 sources.",
        "run": _sample_articles()["latest_ingestion_run"],
    }

    with patch("frontend.utils.cache.get_api_client", return_value=mock_client):
        at = AppTest.from_file(DASHBOARD_SCRIPT, default_timeout=15).run()
        at.switch_page("app_pages/settings.py").run()
        assert not at.exception
        assert any("Collection & Scheduler" in s.value for s in at.subheader)

        # Pause -> Resume -> Stop -> Start -> Run Collection Now
        at.button(key="scheduler_pause_btn").click().run()
        assert not at.exception
        assert any("Scheduler paused." in i.value for i in at.info)

        at.button(key="scheduler_resume_btn").click().run()
        assert not at.exception
        assert any("Scheduler resumed." in s.value for s in at.success)

        at.button(key="scheduler_stop_btn").click().run()
        assert not at.exception
        assert any("Scheduler stopped." in w.value for w in at.warning)

        at.button(key="scheduler_start_btn").click().run()
        assert not at.exception
        assert any("Scheduler started successfully." in s.value for s in at.success)

        at.button(key="scheduler_run_now_btn").click().run()
        assert not at.exception
        assert any("Ingestion completed." in s.value for s in at.success)

        # Verify 409 Conflict when another run is already executing
        mock_client.run_scheduler_now.side_effect = BackendAPIError(
            "An ingestion run is already in progress.",
            status_code=409,
        )
        at.button(key="scheduler_run_now_btn").click().run()
        assert not at.exception
        assert any("Ingestion already running." in w.value for w in at.warning)


def test_streamlit_apptest_gemini_unavailable_and_long_headlines() -> None:
    clear_all_data_caches()
    long_headline = (
        "Global Quantum-AI Infrastructure Startup HyperScaleGrid [Series C] *Announces* "
        "$450,000,000 Expansion Across North America, Europe, and Asia-Pacific Regions "
        "With Multi-Cloud GPU Clusters and Automated Reasoning Verification Systems"
    )
    mock_client = MagicMock(spec=BackendAPIClient)
    mock_client.measure_health.return_value = (True, {"status": "healthy"}, 9.5, None)
    mock_client.get_system_status.return_value = _sample_status(
        mock_mode=False,
        gemini_ok=False,
        status_state="api_error",
        api_key_configured=True,
    )
    mock_client.get_scheduler_status.return_value = _sample_scheduler_status(running=True, paused=True)
    mock_client.get_sources.return_value = _sample_sources()

    long_articles = _sample_articles()
    long_articles["articles"][0]["title"] = long_headline
    mock_client.get_articles.return_value = long_articles

    long_extractions = _sample_extractions(mock_mode=False)
    long_extractions["items"][0]["headline"] = long_headline
    mock_client.get_extractions.return_value = long_extractions

    mock_client.list_editions.return_value = {"total_editions": 1, "editions": [_sample_edition()]}
    mock_client.get_latest_edition.return_value = _sample_edition()

    with patch("frontend.utils.cache.get_api_client", return_value=mock_client):
        at = AppTest.from_file(DASHBOARD_SCRIPT, default_timeout=15).run()
        assert not at.exception
        assert at.metric[5].value == "Gemini API Error"
        dash_md = "\n".join(m.value for m in at.markdown)
        assert "…" in dash_md

        at.switch_page("app_pages/news_digest.py").run()
        assert not at.exception

        at.switch_page("app_pages/settings.py").run()
        assert not at.exception
        assert any("Gemini API Error" in e.value for e in at.error)
        assert any(m.value == "Paused" for m in at.metric)

