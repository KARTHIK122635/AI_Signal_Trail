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

    def _ensure_sqlite_table_columns(
        self, table_name: str, required_columns: dict[str, str]
    ) -> None:
        """Safely apply additive ALTER TABLE column upgrades for an existing SQLite table."""
        if not self.database_url.startswith("sqlite"):
            return
        with self.engine.begin() as conn:
            existing = {
                str(row[1])
                for row in conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            }
            if not existing:
                return
            for col_name, col_ddl in required_columns.items():
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))

    def _ensure_ingestion_run_columns(self) -> None:
        """Add Phase 1 scheduler tracking columns to existing SQLite ingestion_runs tables safely."""
        self._ensure_sqlite_table_columns(
            "ingestion_runs",
            {
                "trigger_type": "VARCHAR(32) NOT NULL DEFAULT 'manual'",
                "execution_status": "VARCHAR(32) NOT NULL DEFAULT 'success'",
                "duration_seconds": "FLOAT NOT NULL DEFAULT 0.0",
                "error_details": "TEXT",
            },
        )

    def _ensure_extraction_run_columns(self) -> None:
        """Add token usage and cost tracking columns to existing SQLite extraction_runs tables safely."""
        self._ensure_sqlite_table_columns(
            "extraction_runs",
            {
                "llm_calls": "INTEGER NOT NULL DEFAULT 0",
                "input_tokens": "INTEGER NOT NULL DEFAULT 0",
                "output_tokens": "INTEGER NOT NULL DEFAULT 0",
                "total_tokens": "INTEGER NOT NULL DEFAULT 0",
                "thoughts_tokens": "INTEGER NOT NULL DEFAULT 0",
                "cached_tokens": "INTEGER NOT NULL DEFAULT 0",
                "estimated_cost_usd": "FLOAT",
                "usage_source": "VARCHAR(32) NOT NULL DEFAULT 'unavailable'",
                "duration_seconds": "FLOAT NOT NULL DEFAULT 0.0",
            },
        )

    def init_db(self) -> None:
        """Create all tables and ensure additive SQLite column upgrades exist."""
        try:
            Base.metadata.create_all(bind=self.engine)
            self._ensure_ingestion_run_columns()
            self._ensure_extraction_run_columns()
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
