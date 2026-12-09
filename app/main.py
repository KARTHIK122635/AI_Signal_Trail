"""FastAPI application factory and lifespan lifecycle."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import FastAPI

from app.api.routes import router as system_router
from app.core.config import Settings, get_settings
from app.core.exceptions import DatabaseConnectionError
from app.core.logging import get_logger, setup_logging
from app.storage.database import DatabaseManager


def create_app(
    *,
    settings: Optional[Settings] = None,
    db_manager: Optional[DatabaseManager] = None,
) -> FastAPI:
    """Create and configure the Phase 1 FastAPI application instance."""
    active_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        setup_logging(
            log_level=active_settings.LOG_LEVEL,
            log_file=active_settings.LOG_FILE,
            secrets=active_settings.get_secret_values(),
        )
        logger = get_logger(__name__)
        logger.info("Application startup: %s", active_settings.safe_summary())

        owns_db = db_manager is None
        active_db: Optional[DatabaseManager] = db_manager
        if active_db is None:
            try:
                active_db = DatabaseManager(active_settings.DATABASE_URL)
            except DatabaseConnectionError as exc:
                logger.error("Failed to create DatabaseManager during startup: %s", exc)
                active_db = None

        if active_db is not None:
            try:
                active_db.init_db()
            except DatabaseConnectionError as exc:
                logger.error("Database initialization failed during startup: %s", exc)

        app.state.settings = active_settings
        app.state.db_manager = active_db
        yield
        if owns_db and active_db is not None:
            active_db.dispose()

    application = FastAPI(
        title=active_settings.APP_NAME,
        version=active_settings.APP_VERSION,
        description="Phases 1-3: multi-source news ingestion, local Qwen fact-grounded extraction, and daily digest edition API.",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    application.state.settings = active_settings
    application.state.db_manager = db_manager
    application.include_router(system_router)
    return application


app = create_app()
