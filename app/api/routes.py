"""FastAPI endpoints for system health and Phase 3 edition generation and retrieval."""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, Body, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.core.config import Settings, resolve_project_path
from app.core.exceptions import AppBaseError, DatabaseConnectionError
from app.core.logging import get_logger
from app.digest.generator import DigestGenerator, write_edition_files
from app.schemas.edition import (
    EditionDetailResponse,
    EditionGenerateRequest,
    EditionGenerateResponse,
)
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository

logger = get_logger(__name__)

router = APIRouter()


def _get_db_manager_or_503(request: Request) -> DatabaseManager:
    db_manager: Optional[DatabaseManager] = getattr(request.app.state, "db_manager", None)
    if db_manager is None or not db_manager.check_connection():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection is unavailable.",
        )
    return db_manager


@router.get("/", summary="Application metadata", tags=["system"])
async def get_root(request: Request) -> dict[str, str]:
    """Return basic application metadata."""
    settings: Settings = request.app.state.settings
    return {
        "app_name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.APP_ENV,
        "phase": "phase-3-digest-generation",
        "status": "running",
        "docs_url": "/docs",
    }


@router.get("/health", summary="Health and database connectivity check", tags=["system"])
async def get_health(request: Request) -> JSONResponse:
    """Verify application readiness and live SQLite database connectivity."""
    settings: Settings = request.app.state.settings
    db_manager: DatabaseManager | None = getattr(request.app.state, "db_manager", None)

    db_connected = False
    if db_manager is not None:
        db_connected = db_manager.check_connection()

    if db_connected:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "status": "healthy",
                "database_status": "healthy",
                "database_connected": True,
                "version": settings.APP_VERSION,
                "app_name": settings.APP_NAME,
            },
        )

    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "status": "unhealthy",
            "database_status": "unhealthy",
            "database_connected": False,
            "version": settings.APP_VERSION,
            "app_name": settings.APP_NAME,
        },
    )


@router.post(
    "/editions/generate",
    response_model=EditionGenerateResponse,
    summary="Generate and persist a daily news digest edition",
    tags=["editions"],
)
async def generate_edition(
    request: Request,
    payload: Optional[EditionGenerateRequest] = Body(default=None),
) -> EditionGenerateResponse:
    """Generate a validated Phase 3 edition (JSON + Markdown) from Phase 2 SQLite extractions."""
    settings: Settings = request.app.state.settings
    db_manager = _get_db_manager_or_503(request)
    opts = payload or EditionGenerateRequest()

    try:
        edition_lock: Optional[asyncio.Lock] = getattr(request.app.state, "edition_lock", None)
        if edition_lock is None:
            edition_lock = asyncio.Lock()
            request.app.state.edition_lock = edition_lock

        async with edition_lock:
            with db_manager.session_scope() as session:
                repo = NewsRepository(session)
                generator = DigestGenerator()
                persisted, _ = generator.generate_and_persist(
                    repo,
                    title=opts.title,
                    include_needs_review=opts.include_needs_review,
                    exclude_mock=not settings.is_mock_mode,
                )

            if settings.EDITION_OUTPUT_DIR:
                out_dir = resolve_project_path(settings.EDITION_OUTPUT_DIR)
                write_edition_files(persisted.edition, persisted.markdown, out_dir)

    except DatabaseConnectionError as exc:
        logger.error("Database failure during edition generation: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database operation failed while generating edition.",
        ) from None
    except AppBaseError as exc:
        logger.error("Application error during edition generation: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate digest edition.",
        ) from None
    except Exception as exc:
        logger.error("Unexpected error during edition generation: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected internal error occurred while generating the edition.",
        ) from None

    ed = persisted.edition
    return EditionGenerateResponse(
        status="success",
        message="Edition generated successfully",
        edition_id=ed.edition_id,
        total_stories=ed.total_stories,
        section_counts=ed.section_counts,
        generated_at=ed.generated_at,
    )


@router.get(
    "/editions/latest",
    response_model=EditionDetailResponse,
    summary="Retrieve the latest generated edition",
    tags=["editions"],
)
async def get_latest_edition(request: Request) -> EditionDetailResponse:
    """Return the most recently generated edition, or HTTP 404 if none exists."""
    db_manager = _get_db_manager_or_503(request)

    try:
        with db_manager.session_scope() as session:
            repo = NewsRepository(session)
            persisted = repo.get_latest_edition()
    except DatabaseConnectionError as exc:
        logger.error("Database failure retrieving latest edition: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database operation failed while retrieving latest edition.",
        ) from None

    if persisted is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No editions have been generated yet.",
        )

    ed = persisted.edition
    return EditionDetailResponse(
        edition_id=ed.edition_id,
        generated_at=ed.generated_at,
        date=ed.date,
        title=ed.title,
        total_stories=ed.total_stories,
        section_counts=ed.section_counts,
        sections=ed.sections,
        markdown=persisted.markdown,
    )


@router.get(
    "/editions/{edition_id}",
    response_model=EditionDetailResponse,
    summary="Retrieve a specific generated edition by ID",
    tags=["editions"],
)
async def get_edition_by_id(edition_id: str, request: Request) -> EditionDetailResponse:
    """Return a stored edition matching edition_id, or HTTP 404 if unknown."""
    db_manager = _get_db_manager_or_503(request)

    try:
        with db_manager.session_scope() as session:
            repo = NewsRepository(session)
            persisted = repo.get_edition_by_id(edition_id)
    except DatabaseConnectionError as exc:
        logger.error("Database failure retrieving edition %s: %s", edition_id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database operation failed while retrieving edition.",
        ) from None

    if persisted is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Edition {edition_id!r} was not found.",
        )

    ed = persisted.edition
    return EditionDetailResponse(
        edition_id=ed.edition_id,
        generated_at=ed.generated_at,
        date=ed.date,
        title=ed.title,
        total_stories=ed.total_stories,
        section_counts=ed.section_counts,
        sections=ed.sections,
        markdown=persisted.markdown,
    )
