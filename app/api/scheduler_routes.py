"""FastAPI routes for managing automated multi-source ingestion scheduling."""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, status

from app.api.dashboard_routes import (
    IngestionRunResponse,
    _get_db_manager,
    _get_settings,
    execute_guarded_manual_ingestion,
)
from app.core.exceptions import ConfigurationError, SchedulerStateError
from app.schemas.scheduler import SchedulerControlResponse, SchedulerStatusResponse
from app.scheduler.ingestion_scheduler import IngestionSchedulerService

scheduler_router = APIRouter(prefix="/scheduler", tags=["Scheduler"])


def _get_or_init_scheduler(request: Request) -> IngestionSchedulerService:
    scheduler: Optional[IngestionSchedulerService] = getattr(
        request.app.state, "ingestion_scheduler", None
    )
    if scheduler is not None:
        return scheduler

    settings = _get_settings(request)
    db_manager = _get_db_manager(request)
    lock: Optional[asyncio.Lock] = getattr(request.app.state, "ingestion_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.ingestion_lock = lock

    scheduler = IngestionSchedulerService(
        settings=settings,
        db_manager=db_manager,
        lock=lock,
    )
    request.app.state.ingestion_scheduler = scheduler
    return scheduler


@scheduler_router.get(
    "/status",
    response_model=SchedulerStatusResponse,
    summary="Inspect automated ingestion scheduler status and execution telemetry",
)
async def get_scheduler_status(request: Request) -> SchedulerStatusResponse:
    """Return live enabled/running/paused state, interval, next run, and recent history."""
    scheduler = _get_or_init_scheduler(request)
    return scheduler.get_status()


@scheduler_router.post(
    "/start",
    response_model=SchedulerControlResponse,
    summary="Start the automated ingestion scheduler",
)
async def start_scheduler(request: Request) -> SchedulerControlResponse:
    """Start periodic ingestion if enabled and not already running."""
    scheduler = _get_or_init_scheduler(request)
    try:
        message = scheduler.start()
    except ConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except SchedulerStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return SchedulerControlResponse(message=message, scheduler=scheduler.get_status())


@scheduler_router.post(
    "/pause",
    response_model=SchedulerControlResponse,
    summary="Pause future scheduled ingestion runs",
)
async def pause_scheduler(request: Request) -> SchedulerControlResponse:
    """Pause future scheduled ticks without cancelling an in-flight ingestion."""
    scheduler = _get_or_init_scheduler(request)
    try:
        message = scheduler.pause()
    except SchedulerStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return SchedulerControlResponse(message=message, scheduler=scheduler.get_status())


@scheduler_router.post(
    "/resume",
    response_model=SchedulerControlResponse,
    summary="Resume paused scheduled ingestion runs",
)
async def resume_scheduler(request: Request) -> SchedulerControlResponse:
    """Resume periodic scheduled ingestion after a pause."""
    scheduler = _get_or_init_scheduler(request)
    try:
        message = scheduler.resume()
    except SchedulerStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    return SchedulerControlResponse(message=message, scheduler=scheduler.get_status())


@scheduler_router.post(
    "/stop",
    response_model=SchedulerControlResponse,
    summary="Stop the automated ingestion scheduler gracefully",
)
async def stop_scheduler(request: Request) -> SchedulerControlResponse:
    """Stop future scheduled runs cleanly without aborting an active run."""
    scheduler = _get_or_init_scheduler(request)
    message = await scheduler.stop(wait_for_active=False)
    return SchedulerControlResponse(message=message, scheduler=scheduler.get_status())


@scheduler_router.post(
    "/run-now",
    response_model=IngestionRunResponse,
    summary="Trigger an immediate manual ingestion run under the shared execution lock",
)
async def run_ingestion_now(request: Request) -> IngestionRunResponse:
    """Run manual Phase 1 ingestion immediately through the shared guarded service."""
    return await execute_guarded_manual_ingestion(request)
