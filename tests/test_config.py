"""Tests for centralized configuration, Gemini API key security, and YAML source loading."""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import ValidationError
import pytest

from app.core.config import PROJECT_ROOT, Settings, get_settings, load_sources_config
from app.core.exceptions import ConfigurationError
from app.core.logging import setup_logging


def test_environment_configuration_loads_correctly(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                'APP_NAME="Test Intelligence"',
                'APP_VERSION="0.2.0"',
                'APP_ENV="testing"',
                "DEBUG=true",
                f'DATABASE_URL="sqlite:///{tmp_path.as_posix()}/test.db"',
                'LOG_LEVEL="DEBUG"',
                f'LOG_FILE="{(tmp_path / "test.log").as_posix()}"',
                "HTTP_TIMEOUT=20.5",
                "MAX_RETRIES=3",
                'LLM_PROVIDER="gemini"',
                "LLM_MOCK_MODE=true",
                'GEMINI_MODEL="gemini-3.5-flash"',
                "GEMINI_TIMEOUT=45.0",
                "GEMINI_MAX_RETRIES=4",
                "GEMINI_INPUT_COST_PER_1M_TOKENS=",
                "GEMINI_OUTPUT_COST_PER_1M_TOKENS=0.40",
            ]
        ),
        encoding="utf-8",
    )

    settings = get_settings(env_file=env_file)
    assert settings.APP_NAME == "Test Intelligence"
    assert settings.APP_VERSION == "0.2.0"
    assert settings.APP_ENV == "testing"
    assert settings.DEBUG is True
    assert settings.LOG_LEVEL == "DEBUG"
    assert settings.GEMINI_INPUT_COST_PER_1M_TOKENS is None
    assert settings.GEMINI_OUTPUT_COST_PER_1M_TOKENS == 0.40
    assert settings.HTTP_TIMEOUT == 20.5
    assert settings.MAX_RETRIES == 3
    assert settings.LLM_PROVIDER == "gemini"
    assert settings.LLM_MOCK_MODE is True
    assert settings.GEMINI_MODEL == "gemini-3.5-flash"
    assert settings.GEMINI_TIMEOUT == 45.0
    assert settings.GEMINI_MAX_RETRIES == 4
    assert settings.INGESTION_SCHEDULER_ENABLED is True
    assert settings.INGESTION_AUTO_START is True
    assert settings.INGESTION_INTERVAL_MINUTES == 60


def test_missing_gemini_credentials_do_not_prevent_startup_and_secrets_never_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("GEMINI_API_KEY", "GEMINI_MODEL", "LLM_PROVIDER", "LLM_MOCK_MODE"):
        monkeypatch.delenv(var, raising=False)

    settings = Settings(_env_file=None)
    assert settings.GEMINI_API_KEY is None
    assert settings.GEMINI_MODEL == "gemini-3.5-flash"
    assert settings.has_gemini_api_key is False
    assert settings.is_mock_mode is True

    # Unsupported obsolete provider fails explicitly with clear validation error
    with pytest.raises(ValidationError):
        Settings(_env_file=None, LLM_PROVIDER="ollama")  # type: ignore[arg-type]

    # Negative token pricing rates must be rejected
    with pytest.raises(ValidationError):
        Settings(_env_file=None, GEMINI_INPUT_COST_PER_1M_TOKENS=-0.1)

    # Verify secret redaction when an API key is provided
    secret_val = "AIzaSy-super-secret-value-999"
    monkeypatch.setenv("GEMINI_API_KEY", secret_val)
    secret_settings = Settings(_env_file=None)
    assert secret_settings.has_gemini_api_key is True
    assert secret_val not in str(secret_settings.safe_summary())

    log_path = tmp_path / "redaction.log"
    logger = setup_logging(
        log_level="INFO",
        log_file=log_path,
        secrets=secret_settings.get_secret_values(),
    )
    logger.info("Starting with key=%s and config=%s", secret_val, secret_settings.safe_summary())
    for handler in logging.getLogger().handlers:
        handler.flush()

    log_text = log_path.read_text(encoding="utf-8")
    assert secret_val not in log_text
    assert "***REDACTED***" in log_text


def test_yaml_source_configuration_loads_correctly() -> None:
    sources = load_sources_config(PROJECT_ROOT / "config" / "sources.yaml")
    assert len(sources) >= 3
    types = {src.type for src in sources if src.enabled}
    assert "html" in types
    assert "rss" in types or "atom" in types
    rss_atom_count = sum(1 for src in sources if src.enabled and src.type in {"rss", "atom"})
    html_count = sum(1 for src in sources if src.enabled and src.type == "html")
    assert rss_atom_count >= 2
    assert html_count >= 1


def test_invalid_yaml_source_configuration_raises_error(tmp_path: Path) -> None:
    bad_yaml = tmp_path / "bad_sources.yaml"
    bad_yaml.write_text("sources:\n  - name: Bad\n    url: not-a-url\n    type: rss\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_sources_config(bad_yaml)
