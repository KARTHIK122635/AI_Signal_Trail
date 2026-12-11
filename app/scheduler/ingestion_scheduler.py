"""APScheduler-based automated ingestion coordinator with shared concurrency protection."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import inspect
import os
from typing import Any, Awaitable, Callable, Literal, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.core.config import Settings
from app.core.exceptions import (
    ConfigurationError,
    IngestionAlreadyRunningError,
    SchedulerStateError,
)
from app.core.logging import get_logger
from app.pipeline import run_ingestion_pipeline
from app.schemas.scheduler import SchedulerStatusResponse
from app.schemas.story import IngestionRunSummary
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository

logger = get_logger(__name__)

PipelineRunner = Callable[..., Awaitable[IngestionRunSummary]]


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _detect_worker_count() -> int:
    """Inspect common multi-worker environment variables to prevent duplicate per-worker schedules."""
    for env_key in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        raw = os.getenv(env_key, "").strip()
        if raw.isdigit():
            val = int(raw)
            if val > 1:
                return val
    return 1


class IngestionSchedulerService:
    """Manages periodic Phase 1 ingestion using APScheduler AsyncIOScheduler.

    Note for multi-worker deployments:
    This scheduler executes in-process using an asyncio.Lock concurrency guard.
    In deployments using multiple worker processes (--workers > 1), only ONE dedicated
    scheduler process (or an external distributed lock) should enable automatic scheduling
    to prevent duplicate concurrent feeds across worker processes.
    """

    JOB_ID = "automated_news_ingestion"

    def __init__(
        self,
        *,
        settings: Settings,
        db_manager: Optional[DatabaseManager],
        lock: Optional[asyncio.Lock] = None,
        pipeline_runner: Optional[PipelineRunner] = None,
    ) -> None:
        self.settings = settings
        self.db_manager = db_manager
        self.lock = lock if lock is not None else asyncio.Lock()
        self._default_runner: PipelineRunner = pipeline_runner or run_ingestion_pipeline

        self.enabled: bool = bool(settings.INGESTION_SCHEDULER_ENABLED)
        self.auto_start: bool = bool(settings.INGESTION_AUTO_START)
        self.interval_minutes: int = int(settings.INGESTION_INTERVAL_MINUTES)

        self.multi_worker_blocked: bool = False
        self._scheduler: Optional[AsyncIOScheduler] = None
        self._running: bool = False
        self._paused: bool = False

        self._last_run_time: Optional[datetime] = None
        self._last_run_status: Optional[str] = None
        self._last_run_duration: Optional[float] = None
        self._last_run_articles: Optional[int] = None
        self._last_run_trigger_type: Optional[str] = None
        self._current_run_started_at: Optional[datetime] = None
        self._current_trigger_type: Optional[Literal["manual", "scheduled"]] = None
        self._active_task: Optional[asyncio.Task[Any]] = None
        self._error_message: Optional[str] = None
        self._db_hydrated: bool = False

    def hydrate_from_database(self) -> None:
        """Load the latest persisted IngestionRunSummary so restarts retain run telemetry."""
        if self._db_hydrated or self.db_manager is None:
            return
        try:
            if not self.db_manager.check_connection():
                return
            with self.db_manager.session_scope() as session:
                repo = NewsRepository(session)
                runs = repo.list_runs(limit=1)
            self._db_hydrated = True
            if runs and self._last_run_time is None:
                latest = runs[0]
                self._last_run_time = _ensure_utc(latest.completed_at)
                self._last_run_status = latest.execution_status
                self._last_run_duration = latest.duration_seconds
                self._last_run_articles = latest.valid_articles
                self._last_run_trigger_type = latest.trigger_type
                if latest.execution_status == "failed" and latest.error_details:
                    self._error_message = latest.error_details
        except Exception as exc:
            logger.warning("Could not hydrate scheduler telemetry from SQLite: %s", exc)

    def _build_scheduler(self) -> AsyncIOScheduler:
        return AsyncIOScheduler(timezone=timezone.utc)

    async def _scheduled_job_wrapper(self) -> None:
        """APScheduler entrypoint catching failures cleanly so future intervals remain healthy."""
        try:
            await self.execute_ingestion("scheduled")
        except Exception as exc:
            # execute_ingestion logs and records failure telemetry; absorb here to protect scheduler loop
            logger.error(
                "Scheduled ingestion run failed safely (scheduler remains active): %s",
                exc,
            )

    def _register_job(self, scheduler: AsyncIOScheduler, *, first_run_delay: bool = True) -> None:
        next_run: Optional[datetime] = None
        if first_run_delay:
            next_run = datetime.now(timezone.utc) + timedelta(minutes=self.interval_minutes)

        scheduler.add_job(
            self._scheduled_job_wrapper,
            trigger=IntervalTrigger(minutes=self.interval_minutes, timezone=timezone.utc),
            id=self.JOB_ID,
            name="Automated Multi-Source News Ingestion",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
            next_run_time=next_run,
        )

    def initialize_on_startup(self) -> None:
        """Initialize telemetry and optionally auto-start periodic ingestion during FastAPI boot."""
        self.hydrate_from_database()

        if not self.enabled:
            logger.info("Automated ingestion scheduler is disabled by configuration.")
            return

        worker_count = _detect_worker_count()
        if worker_count > 1:
            self.multi_worker_blocked = True
            self._error_message = (
                f"Scheduler disabled in multi-worker process mode ({worker_count} workers configured); "
                "run with 1 worker or a dedicated scheduler process."
            )
            logger.warning(self._error_message)
            return

        if not self.auto_start:
            logger.info(
                "Automated ingestion scheduler initialized (auto_start=false, interval=%dm).",
                self.interval_minutes,
            )
            return

        try:
            self.start()
        except Exception as exc:
            self._error_message = f"Scheduler startup failed: {exc}"
            logger.error("Automated ingestion scheduler failed during startup: %s", exc)

    def start(self) -> str:
        """Start the periodic ingestion job, registering the first run after interval_minutes."""
        if not self.enabled:
            raise ConfigurationError(
                "Automated ingestion scheduler is disabled (INGESTION_SCHEDULER_ENABLED=false)."
            )
        if self.multi_worker_blocked:
            raise SchedulerStateError(
                "Scheduler cannot run inside multiple worker processes without an external distributed lock."
            )

        if self._running and self._scheduler is not None:
            if self._paused:
                return self.resume()
            return "Scheduler is already active."

        scheduler = self._build_scheduler()
        self._register_job(scheduler, first_run_delay=True)
        scheduler.start()
        self._scheduler = scheduler
        self._running = True
        self._paused = False
        if self._error_message and "startup failed" in self._error_message.lower():
            self._error_message = None

        next_dt = self.get_next_run_time()
        logger.info(
            "Automated ingestion scheduler started (interval=%dm, next_run=%s)",
            self.interval_minutes,
            next_dt.isoformat() if next_dt else "unknown",
        )
        return "Scheduler started successfully."

    def pause(self) -> str:
        """Pause future scheduled runs without interrupting any currently active ingestion."""
        if not self._running or self._scheduler is None:
            raise SchedulerStateError("Scheduler is not running.")
        if self._paused:
            return "Scheduler is already paused."

        job = self._scheduler.get_job(self.JOB_ID)
        if job is not None:
            job.pause()
        self._paused = True
        logger.info("Automated ingestion scheduler paused.")
        return "Scheduler paused."

    def resume(self) -> str:
        """Resume scheduled ingestion after a pause and compute the next interval fire time."""
        if not self._running or self._scheduler is None:
            raise SchedulerStateError("Scheduler is not running.")
        if not self._paused:
            return "Scheduler is already active."

        next_fire = datetime.now(timezone.utc) + timedelta(minutes=self.interval_minutes)
        job = self._scheduler.get_job(self.JOB_ID)
        if job is not None:
            job.modify(next_run_time=next_fire)
            job.resume()
        self._paused = False
        next_dt = self.get_next_run_time()
        logger.info(
            "Automated ingestion scheduler resumed (next_run=%s).",
            next_dt.isoformat() if next_dt else "unknown",
        )
        return "Scheduler resumed."

    async def stop(self, *, wait_for_active: bool = False) -> str:
        """Stop future scheduled runs gracefully without cancelling a running ingestion."""
        if not self._running or self._scheduler is None:
            self._running = False
            self._paused = False
            return "Scheduler is already stopped."

        scheduler = self._scheduler
        self._scheduler = None
        self._running = False
        self._paused = False

        try:
            job = scheduler.get_job(self.JOB_ID)
            if job is not None:
                scheduler.remove_job(self.JOB_ID)
        except Exception:
            pass

        try:
            scheduler.shutdown(wait=False)
            await asyncio.sleep(0)
        except Exception as exc:
            logger.warning("Warning during scheduler shutdown: %s", exc)

        if wait_for_active and self._active_task is not None and not self._active_task.done():
            logger.info("Waiting briefly for in-flight ingestion task during shutdown...")
            try:
                await asyncio.wait_for(asyncio.shield(self._active_task), timeout=5.0)
            except asyncio.TimeoutError:
                logger.warning("In-flight ingestion exceeded shutdown grace window.")
            except Exception:
                pass

        logger.info("Automated ingestion scheduler stopped cleanly.")
        return "Scheduler stopped."

    async def shutdown(self) -> None:
        """FastAPI lifespan shutdown hook stopping APScheduler safely."""
        await self.stop(wait_for_active=True)

    async def execute_ingestion(
        self,
        trigger_type: Literal["manual", "scheduled"],
        *,
        pipeline_runner: Optional[PipelineRunner] = None,
    ) -> Optional[IngestionRunSummary]:
        """Run Phase 1 ingestion under the shared concurrency lock.

        - If an ingestion run is already active:
          - Scheduled trigger skips cleanly and returns None.
          - Manual trigger raises IngestionAlreadyRunningError (mapped to HTTP 409).
        """
        if self.lock.locked():
            if trigger_type == "scheduled":
                logger.warning(
                    "Skipping scheduled ingestion because an ingestion run is already active."
                )
                return None
            raise IngestionAlreadyRunningError(
                "An ingestion run is already in progress. Please wait for completion."
            )

        runner = pipeline_runner or self._default_runner
        async with self.lock:
            started_at = datetime.now(timezone.utc)
            self._current_run_started_at = started_at
            self._current_trigger_type = trigger_type
            self._active_task = asyncio.current_task()
            try:
                kwargs: dict[str, Any] = {
                    "settings": self.settings,
                    "db_manager": self.db_manager,
                }
                # Forward trigger_type cleanly while keeping compatibility with patched 2-arg mocks
                try:
                    sig = inspect.signature(runner)
                    params = sig.parameters
                    has_var_kw = any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                    )
                    if "trigger_type" in params or has_var_kw:
                        kwargs["trigger_type"] = trigger_type
                except (TypeError, ValueError):
                    pass

                summary = await runner(**kwargs)
                completed = _ensure_utc(summary.completed_at) or datetime.now(timezone.utc)
                self._last_run_time = completed
                self._last_run_status = summary.execution_status
                self._last_run_duration = (
                    summary.duration_seconds
                    if summary.duration_seconds > 0
                    else round(max(0.0, (completed - started_at).total_seconds()), 3)
                )
                self._last_run_articles = summary.valid_articles
                self._last_run_trigger_type = getattr(summary, "trigger_type", trigger_type)
                self._error_message = summary.error_details
                return summary
            except Exception as exc:
                completed = datetime.now(timezone.utc)
                self._last_run_time = completed
                self._last_run_status = "failed"
                self._last_run_duration = round(max(0.0, (completed - started_at).total_seconds()), 3)
                self._last_run_articles = 0
                self._last_run_trigger_type = trigger_type
                self._error_message = f"{type(exc).__name__}: {str(exc)[:500]}"
                raise
            finally:
                self._current_run_started_at = None
                self._current_trigger_type = None
                self._active_task = None

    def get_next_run_time(self) -> Optional[datetime]:
        """Return the next UTC fire time when running and unpaused, else None."""
        if not self._running or self._paused or self._scheduler is None:
            return None
        job = self._scheduler.get_job(self.JOB_ID)
        if job is None:
            return None
        return _ensure_utc(getattr(job, "next_run_time", None))

    def get_status(self) -> SchedulerStatusResponse:
        """Return live non-secret scheduler state and run telemetry."""
        self.hydrate_from_database()
        return SchedulerStatusResponse(
            enabled=self.enabled and not self.multi_worker_blocked,
            running=self._running,
            paused=self._paused,
            interval_minutes=self.interval_minutes,
            auto_start=self.auto_start,
            next_run_time=self.get_next_run_time(),
            last_run_time=self._last_run_time,
            last_run_status=self._last_run_status,
            last_run_duration=self._last_run_duration,
            last_run_articles=self._last_run_articles,
            last_run_trigger_type=self._last_run_trigger_type,
            current_run_started_at=self._current_run_started_at,
            ingestion_running=self.lock.locked(),
            error_message=self._error_message,
        )
