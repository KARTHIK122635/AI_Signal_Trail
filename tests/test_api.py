"""Tests for FastAPI foundation endpoints and database health reporting."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.storage.database import DatabaseManager


def test_root_and_health_endpoints_return_healthy_status(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'api_test.db').as_posix()}"
    settings = Settings(
        _env_file=None,
        APP_NAME="Test API",
        APP_VERSION="0.1.0-test",
        DATABASE_URL=db_url,
        LOG_FILE=str(tmp_path / "api_test.log"),
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        root_data = root_resp.json()
        assert root_data["app_name"] == "Test API"
        assert root_data["version"] == "0.1.0-test"
        assert root_data["docs_url"] == "/docs"

        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        health_data = health_resp.json()
        assert health_data["status"] == "healthy"
        assert health_data["database_status"] == "healthy"
        assert health_data["database_connected"] is True
        assert health_data["version"] == "0.1.0-test"

        docs_resp = client.get("/docs")
        assert docs_resp.status_code == 200


def test_health_endpoint_reports_unhealthy_when_database_fails(tmp_path: Path) -> None:
    class FailingDatabaseManager(DatabaseManager):
        def init_db(self) -> None:
            return None

        def check_connection(self) -> bool:
            return False

    settings = Settings(
        _env_file=None,
        APP_VERSION="0.1.0-fail",
        DATABASE_URL="sqlite:///:memory:",
        LOG_FILE=str(tmp_path / "api_fail.log"),
    )
    failing_db = FailingDatabaseManager("sqlite:///:memory:")
    app = create_app(settings=settings, db_manager=failing_db)

    with TestClient(app) as client:
        health_resp = client.get("/health")
        assert health_resp.status_code == 503
        data = health_resp.json()
        assert data["status"] == "unhealthy"
        assert data["database_status"] == "unhealthy"
        assert data["database_connected"] is False
        assert data["version"] == "0.1.0-fail"

    failing_db.dispose()
