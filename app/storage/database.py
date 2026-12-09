"""SQLAlchemy database engine, session management, and initialization."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import DatabaseConnectionError
from app.core.logging import get_logger
from app.storage.models import Base

logger = get_logger(__name__)


def _ensure_sqlite_directory(database_url: str) -> None:
    """Create the parent directory for file-backed SQLite databases if missing."""
    if not database_url.startswith("sqlite:///"):
        return

    raw_path = database_url[len("sqlite:///") :]
    if not raw_path or raw_path == ":memory:" or raw_path.startswith("file::memory:"):
        return

    db_path = Path(raw_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)


class DatabaseManager:
    """Manages SQLAlchemy engine, session factory, schema creation, and health checks."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        try:
            _ensure_sqlite_directory(database_url)
            connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
            self.engine: Engine = create_engine(
                database_url,
                connect_args=connect_args,
                future=True,
                pool_pre_ping=True,
            )
            if database_url.startswith("sqlite"):
                @event.listens_for(self.engine, "connect")
                def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
                    cursor = dbapi_connection.cursor()
                    cursor.execute("PRAGMA foreign_keys=ON")
                    cursor.close()

            self.SessionLocal = sessionmaker(
                bind=self.engine,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
        except Exception as exc:
            raise DatabaseConnectionError(
                f"Failed to configure database engine for {database_url!r}: {exc}"
            ) from exc

    def init_db(self) -> None:
        """Create all Phase 1 tables if they do not already exist."""
        try:
            Base.metadata.create_all(bind=self.engine)
            logger.info("SQLite database initialized successfully (%s)", self.database_url)
        except SQLAlchemyError as exc:
            logger.error("Failed to initialize database: %s", exc)
            raise DatabaseConnectionError(f"Database initialization failed: {exc}") from exc

    def check_connection(self) -> bool:
        """Execute a lightweight query to verify live database connectivity."""
        try:
            with self.engine.connect() as conn:
                result = conn.execute(text("SELECT 1")).scalar()
                return result == 1
        except SQLAlchemyError as exc:
            logger.error("Database health check failed: %s", exc)
            return False
        except Exception as exc:
            logger.error("Unexpected database health check error: %s", exc)
            return False

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Provide a transactional SQLAlchemy session scope."""
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseConnectionError(f"Database transaction error: {exc}") from exc
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        """Dispose underlying connection pool."""
        self.engine.dispose()
