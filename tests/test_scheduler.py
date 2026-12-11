"""Automated tests for APScheduler integration, concurrency guard, DB history, and API routes."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
import httpx
import pytest
import respx
from sqlalchemy import create_engine, text

from app.core.config import Settings, SourceConfig
from app.main import create_app
from app.pipeline import run_ingestion_pipeline
from app.schemas.story import IngestionRunSummary, SourceFetchStats
from app.scheduler.ingestion_scheduler import IngestionSchedulerService
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository


def _build_settings(tmp_path: Path, **overrides: object) -> Settings:
    db_url = f"sqlite:///{(tmp_path / 'scheduler_test.db').as_posix()}"
    base: dict[str, object] = {
        "_env_file": None,
        "APP_NAME": "AI News Intelligence Scheduler Test",
        "APP_VERSION": "0.1.0-test",
        "DATABASE_URL": db_url,
        "LOG_FILE": str(tmp_path / "scheduler_test.log"),
        "LLM_MOCK_MODE": True,
        "GEMINI_API_KEY": None,
        "INGESTION_SCHEDULER_ENABLED": True,
        "INGESTION_AUTO_START": True,
        "INGESTION_INTERVAL_MINUTES": 60,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def _make_run_summary(
    *,
    run_id: str = "run-sched-test",
    trigger_type: str = "manual",
    execution_status: str = "success",
    valid_articles: int = 4,
    error_details: str | None = None,
) -> IngestionRunSummary:
    started = datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc)
    completed = started + timedelta(seconds=1.5)
    return IngestionRunSummary(
        run_id=run_id,
        trigger_type=trigger_type,  # type: ignore[arg-type]
        execution_status=execution_status,  # type: ignore[arg-type]
        started_at=started,
        completed_at=completed,
        duration_seconds=1.5,
        total_sources_configured=2,
        sources_enabled=2,
        sources_succeeded=1 if execution_status == "partial_success" else 2,
        sources_failed=1 if execution_status == "partial_success" else 0,
        total_items_fetched=5,
        valid_articles=valid_articles,
        invalid_articles=0,
        duplicate_articles_identified=1,
        duplicate_groups_merged=1,
        story_clusters_created=3,
        articles_saved=3,
        clusters_saved=3,
        error_details=error_details,
        source_results=[
            SourceFetchStats(
                source_name="TechCrunch",
                source_url="https://techcrunch.com/feed/",
                source_type="rss",
                status="success",
                items_fetched=5,
                duration_ms=120.0,
            )
        ],
    )


def test_scheduler_auto_starts_on_fastapi_boot_without_immediate_run(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings)

    with patch("app.api.dashboard_routes.run_ingestion_pipeline", new=AsyncMock()) as mocked_pipe:
        before_boot = datetime.now(timezone.utc)
        with TestClient(app) as client:
            resp = client.get("/scheduler/status")
            assert resp.status_code == 200
            data = resp.json()
            assert data["enabled"] is True
            assert data["running"] is True
            assert data["paused"] is False
            assert data["interval_minutes"] == 60
            assert data["auto_start"] is True
            assert data["ingestion_running"] is False
            assert data["next_run_time"] is not None

            next_run = datetime.fromisoformat(data["next_run_time"].replace("Z", "+00:00"))
            delta_minutes = (next_run - before_boot).total_seconds() / 60.0
            assert 59.0 <= delta_minutes <= 61.5
            # Must NOT run an unprompted duplicate ingestion at startup
            assert mocked_pipe.await_count == 0


def test_scheduler_disabled_and_manual_start_when_auto_start_false(tmp_path: Path) -> None:
    disabled_settings = _build_settings(tmp_path, INGESTION_SCHEDULER_ENABLED=False)
    app_disabled = create_app(settings=disabled_settings)
    with TestClient(app_disabled) as client:
        st = client.get("/scheduler/status").json()
        assert st["enabled"] is False
        assert st["running"] is False
        assert st["next_run_time"] is None
        start_resp = client.post("/scheduler/start")
        assert start_resp.status_code == 400

    manual_boot_settings = _build_settings(
        tmp_path / "manual_boot",
        INGESTION_SCHEDULER_ENABLED=True,
        INGESTION_AUTO_START=False,
    )
    app_manual = create_app(settings=manual_boot_settings)
    with TestClient(app_manual) as client:
        st0 = client.get("/scheduler/status").json()
        assert st0["enabled"] is True
        assert st0["auto_start"] is False
        assert st0["running"] is False
        assert st0["next_run_time"] is None

        # Pause/resume fail clearly before start
        assert client.post("/scheduler/pause").status_code == 409
        assert client.post("/scheduler/resume").status_code == 409

        start_ok = client.post("/scheduler/start")
        assert start_ok.status_code == 200
        body = start_ok.json()
        assert body["scheduler"]["running"] is True
        assert body["scheduler"]["next_run_time"] is not None


def test_scheduler_multi_worker_guard_prevents_silent_per_worker_scheduling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        st = client.get("/scheduler/status").json()
        assert st["enabled"] is False
        assert st["running"] is False
        assert "multi-worker" in (st["error_message"] or "").lower()
        assert client.post("/scheduler/start").status_code == 409


def test_scheduler_pause_resume_stop_restart_lifecycle(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        pause_resp = client.post("/scheduler/pause")
        assert pause_resp.status_code == 200
        paused_data = pause_resp.json()["scheduler"]
        assert paused_data["running"] is True
        assert paused_data["paused"] is True
        assert paused_data["next_run_time"] is None

        resume_resp = client.post("/scheduler/resume")
        assert resume_resp.status_code == 200
        resumed_data = resume_resp.json()["scheduler"]
        assert resumed_data["running"] is True
        assert resumed_data["paused"] is False
        assert resumed_data["next_run_time"] is not None

        stop_resp = client.post("/scheduler/stop")
        assert stop_resp.status_code == 200
        stopped_data = stop_resp.json()["scheduler"]
        assert stopped_data["running"] is False
        assert stopped_data["paused"] is False
        assert stopped_data["next_run_time"] is None

        # Stopping twice is safe and idempotent; restarting re-registers the 60m job
        assert client.post("/scheduler/stop").status_code == 200
        restart_resp = client.post("/scheduler/start")
        assert restart_resp.status_code == 200
        assert restart_resp.json()["scheduler"]["running"] is True
        assert restart_resp.json()["scheduler"]["next_run_time"] is not None


async def test_concurrency_prevention_manual_vs_scheduled_and_failure_recovery(
    tmp_path: Path,
) -> None:
    settings = _build_settings(tmp_path)
    db = DatabaseManager(settings.DATABASE_URL)
    db.init_db()

    started_event = asyncio.Event()
    release_event = asyncio.Event()
    calls: list[str] = []

    async def slow_runner(**kwargs: object) -> IngestionRunSummary:
        trigger = str(kwargs.get("trigger_type", "manual"))
        calls.append(trigger)
        started_event.set()
        await release_event.wait()
        return _make_run_summary(run_id=f"run-{len(calls)}", trigger_type=trigger)

    svc = IngestionSchedulerService(settings=settings, db_manager=db, pipeline_runner=slow_runner)
    svc.initialize_on_startup()

    try:
        # 1. Start a scheduled run; while in-flight, manual run-now raises conflict and pause does not kill it
        sched_task = asyncio.create_task(svc.execute_ingestion("scheduled"))
        await started_event.wait()

        assert svc.lock.locked() is True
        assert svc.get_status().ingestion_running is True

        # Pause future intervals while current run stays alive
        svc.pause()
        assert svc.get_status().paused is True
        assert svc.lock.locked() is True

        with pytest.raises(Exception, match="already in progress"):
            await svc.execute_ingestion("manual")

        release_event.set()
        sched_summary = await sched_task
        assert sched_summary is not None
        assert sched_summary.trigger_type == "scheduled"
        assert calls == ["scheduled"]
        assert svc.lock.locked() is False

        # 2. Reverse direction: while manual run is in-flight, scheduled trigger skips safely
        started_event.clear()
        release_event.clear()
        manual_task = asyncio.create_task(svc.execute_ingestion("manual"))
        await started_event.wait()

        skipped = await svc.execute_ingestion("scheduled")
        assert skipped is None
        assert len(calls) == 2

        release_event.set()
        manual_summary = await manual_task
        assert manual_summary is not None and manual_summary.trigger_type == "manual"
        assert svc.lock.locked() is False

        # 3. Failure recovery: scheduled job exception releases lock & keeps scheduler alive for subsequent run
        svc.resume()
        attempt = 0

        async def flaky_runner(**kwargs: object) -> IngestionRunSummary:
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                raise RuntimeError("Transient source outage")
            return _make_run_summary(run_id="run-recovered", trigger_type="scheduled", valid_articles=6)

        svc._default_runner = flaky_runner
        await svc._scheduled_job_wrapper()  # Absorbs error cleanly
        st_err = svc.get_status()
        assert st_err.running is True
        assert st_err.last_run_status == "failed"
        assert "Transient source outage" in (st_err.error_message or "")
        assert svc.lock.locked() is False

        # Subsequent scheduled run succeeds and clears failure error_message
        await svc._scheduled_job_wrapper()
        st_ok = svc.get_status()
        assert st_ok.running is True
        assert st_ok.last_run_status == "success"
        assert st_ok.last_run_articles == 6
        assert st_ok.error_message is None
    finally:
        await svc.shutdown()
        db.dispose()


def test_run_now_api_and_409_conflict_while_active(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    app = create_app(settings=settings)
    summary = _make_run_summary(run_id="run-now-1", trigger_type="manual", valid_articles=9)

    with TestClient(app) as client:
        with patch(
            "app.api.dashboard_routes.run_ingestion_pipeline",
            new=AsyncMock(return_value=summary),
        ):
            ok_resp = client.post("/scheduler/run-now")
            assert ok_resp.status_code == 200
            assert ok_resp.json()["run"]["run_id"] == "run-now-1"
            assert ok_resp.json()["run"]["trigger_type"] == "manual"

        status_after = client.get("/scheduler/status").json()
        assert status_after["last_run_articles"] == 9
        assert status_after["last_run_trigger_type"] == "manual"

        app.state.ingestion_lock._locked = True
        try:
            conflict_resp = client.post("/scheduler/run-now")
            assert conflict_resp.status_code == 409
            assert "already in progress" in conflict_resp.json()["detail"].lower()
        finally:
            app.state.ingestion_lock._locked = False


def test_existing_sqlite_ingestion_runs_table_upgrades_and_deduplicates(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    # Create pre-scheduler ingestion_runs table without new columns
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE ingestion_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id VARCHAR(64) NOT NULL UNIQUE,
                    started_at DATETIME NOT NULL,
                    completed_at DATETIME NOT NULL,
                    total_sources_configured INTEGER NOT NULL,
                    sources_enabled INTEGER NOT NULL,
                    sources_succeeded INTEGER NOT NULL,
                    sources_failed INTEGER NOT NULL,
                    total_items_fetched INTEGER NOT NULL,
                    valid_articles INTEGER NOT NULL,
                    invalid_articles INTEGER NOT NULL,
                    duplicate_articles_identified INTEGER NOT NULL,
                    duplicate_groups_merged INTEGER NOT NULL,
                    story_clusters_created INTEGER NOT NULL,
                    articles_saved INTEGER NOT NULL,
                    clusters_saved INTEGER NOT NULL,
                    source_results_json TEXT NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO ingestion_runs (
                    run_id, started_at, completed_at, total_sources_configured, sources_enabled,
                    sources_succeeded, sources_failed, total_items_fetched, valid_articles,
                    invalid_articles, duplicate_articles_identified, duplicate_groups_merged,
                    story_clusters_created, articles_saved, clusters_saved, source_results_json
                ) VALUES (
                    'legacy-run-1', '2026-12-09 10:00:00', '2026-12-09 10:00:05',
                    2, 2, 2, 0, 5, 5, 0, 0, 0, 5, 5, 5, '[]'
                )
                """
            )
        )
    engine.dispose()

    db = DatabaseManager(db_url)
    db.init_db()
    with db.session_scope() as session:
        repo = NewsRepository(session)
        runs = repo.list_runs(limit=10)
        assert len(runs) == 1
        assert runs[0].run_id == "legacy-run-1"
        assert runs[0].trigger_type == "manual"
        assert runs[0].execution_status == "success"
        assert runs[0].duration_seconds == 5.0

        # Duplicate save_run_summary for same run_id updates idempotently instead of creating 2nd row
        sched_sum = _make_run_summary(run_id="sched-run-unique", trigger_type="scheduled", valid_articles=7)
        repo.save_run_summary(sched_sum)
        repo.save_run_summary(sched_sum)
        assert len(repo.list_runs(limit=10)) == 2
    db.dispose()

    # Re-create app against same DB and confirm hydrated telemetry survives restart
    app = create_app(settings=_build_settings(tmp_path, DATABASE_URL=db_url))
    with TestClient(app) as client:
        st = client.get("/scheduler/status").json()
        assert st["last_run_trigger_type"] == "scheduled"
        assert st["last_run_articles"] == 7
        assert st["running"] is True


@respx.mock
async def test_scheduled_pipeline_partial_source_failure_and_gemini_independence(
    tmp_path: Path,
) -> None:
    rss_xml = (
        Path(__file__).resolve().parent / "fixtures" / "rss" / "sample_feed_1.xml"
    ).read_text(encoding="utf-8")

    respx.get("https://rss.example.com/feed.xml").mock(
        return_value=httpx.Response(200, text=rss_xml, headers={"content-type": "application/xml"})
    )
    respx.get("https://broken.example.com/news").mock(return_value=httpx.Response(503))

    settings = _build_settings(tmp_path, GEMINI_API_KEY=None, LLM_MOCK_MODE=False)
    db = DatabaseManager(settings.DATABASE_URL)
    db.init_db()
    sources = [
        SourceConfig(name="Fixture RSS", url="https://rss.example.com/feed.xml", type="rss"),
        SourceConfig(name="Broken HTML", url="https://broken.example.com/news", type="html"),
    ]

    async def runner(**kwargs: object) -> IngestionRunSummary:
        return await run_ingestion_pipeline(
            settings=settings,
            sources=sources,
            db_manager=db,
            trigger_type="scheduled",
        )

    svc = IngestionSchedulerService(settings=settings, db_manager=db, pipeline_runner=runner)
    try:
        summary = await svc.execute_ingestion("scheduled")
        assert summary is not None
        assert summary.trigger_type == "scheduled"
        assert summary.execution_status == "partial_success"
        assert summary.sources_succeeded == 1
        assert summary.sources_failed == 1
        assert summary.valid_articles > 0
        assert "Broken HTML" in (summary.error_details or "")

        with db.session_scope() as session:
            saved_runs = NewsRepository(session).list_runs(limit=5)
            assert len(saved_runs) == 1
            assert saved_runs[0].trigger_type == "scheduled"
            assert saved_runs[0].execution_status == "partial_success"
            assert saved_runs[0].duration_seconds >= 0.0
    finally:
        await svc.shutdown()
        db.dispose()
