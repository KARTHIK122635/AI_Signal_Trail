"""Centralized application and source configuration using Pydantic Settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.exceptions import ConfigurationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class HtmlSelectorConfig(BaseModel):
    """Optional site-specific extraction rules for the HTML connector."""

    article_link_selectors: list[str] = Field(default_factory=list)
    title_selectors: list[str] = Field(default_factory=list)
    content_selectors: list[str] = Field(default_factory=list)
    date_selectors: list[str] = Field(default_factory=list)
    exclude_selectors: list[str] = Field(default_factory=list)
    follow_links: bool = True
    allowed_url_patterns: list[str] = Field(default_factory=list)
    excluded_url_patterns: list[str] = Field(default_factory=list)


class SourceConfig(BaseModel):
    """Configuration schema for an individual RSS, Atom, or HTML news source."""

    name: str = Field(..., min_length=1)
    url: str = Field(..., min_length=1)
    type: Literal["rss", "atom", "html"]
    enabled: bool = True
    timeout: Optional[float] = Field(default=None, gt=0)
    max_items: int = Field(default=15, ge=1, le=100)
    category: Optional[str] = None
    selectors: Optional[HtmlSelectorConfig] = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Source name must not be empty.")
        return cleaned

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        cleaned = value.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Source URL must be a valid http/https URL: {value!r}")
        return cleaned


class SourcesFileConfig(BaseModel):
    """Top-level schema for config/sources.yaml."""

    sources: list[SourceConfig] = Field(default_factory=list)


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env files."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    APP_NAME: str = "AI News Intelligence Platform"
    APP_VERSION: str = "0.1.0"
    APP_ENV: str = "development"
    DEBUG: bool = False

    DATABASE_URL: str = "sqlite:///./data/news_intelligence.db"

    LOG_LEVEL: str = "INFO"
    LOG_FILE: str = "logs/application.log"

    HTTP_TIMEOUT: float = Field(default=15.0, gt=0)
    MAX_RETRIES: int = Field(default=2, ge=0, le=10)
    USER_AGENT: str = "AINewsIntelligenceBot/0.2 (+https://example.local/agent)"
    SOURCES_CONFIG_PATH: str = "config/sources.yaml"

    # Automated Ingestion Scheduler Configuration
    INGESTION_SCHEDULER_ENABLED: bool = True
    INGESTION_AUTO_START: bool = True
    INGESTION_INTERVAL_MINUTES: int = Field(default=60, ge=1, le=10080)

    # Phase 2 Google Gemini Extraction Configuration
    LLM_PROVIDER: Literal["gemini", "mock"] = "gemini"
    LLM_MOCK_MODE: bool = True
    GEMINI_API_KEY: Optional[SecretStr] = None
    GEMINI_MODEL: str = "gemini-3.5-flash"
    GEMINI_TIMEOUT: float = Field(default=60.0, gt=0)
    GEMINI_MAX_RETRIES: int = Field(default=3, ge=0, le=10)
    GEMINI_BACKOFF_SECONDS: float = Field(default=1.0, ge=0.0, le=30.0)
    GEMINI_REQUEST_DELAY_SECONDS: float = Field(default=0.0, ge=0.0, le=60.0)
    GEMINI_INPUT_COST_PER_1M_TOKENS: Optional[float] = Field(default=None, ge=0.0)
    GEMINI_OUTPUT_COST_PER_1M_TOKENS: Optional[float] = Field(default=None, ge=0.0)
    GEMINI_CACHED_INPUT_COST_PER_1M_TOKENS: Optional[float] = Field(default=None, ge=0.0)
    GEMINI_PRICING_VERSION: Optional[str] = None
    EXTRACTION_LOW_CONFIDENCE_THRESHOLD: float = Field(default=0.70, ge=0.0, le=1.0)

    EDITION_OUTPUT_DIR: Optional[str] = None

    # Deduplication and clustering thresholds (explainable RapidFuzz scores on 0-100 scale)
    DEDUP_TITLE_THRESHOLD: float = Field(default=84.0, ge=0.0, le=100.0)
    DEDUP_TEXT_THRESHOLD: float = Field(default=72.0, ge=0.0, le=100.0)
    DEDUP_COMBINED_THRESHOLD: float = Field(default=80.0, ge=0.0, le=100.0)

    CLUSTER_TITLE_THRESHOLD: float = Field(default=58.0, ge=0.0, le=100.0)
    CLUSTER_COMBINED_THRESHOLD: float = Field(default=56.0, ge=0.0, le=100.0)

    @field_validator("LOG_LEVEL")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        normalized = value.strip().upper()
        if normalized not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(allowed)}, got {value!r}")
        return normalized

    @field_validator("LLM_PROVIDER", mode="before")
    @classmethod
    def normalize_llm_provider(cls, value: Any) -> str:
        normalized = str(value or "gemini").strip().lower()
        if normalized not in {"gemini", "mock"}:
            raise ValueError(
                f"Unsupported LLM_PROVIDER {value!r}. Supported providers: 'gemini', 'mock'."
            )
        return normalized

    @field_validator("GEMINI_MODEL")
    @classmethod
    def require_gemini_model(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("GEMINI_MODEL must not be empty.")
        return cleaned

    @field_validator(
        "GEMINI_INPUT_COST_PER_1M_TOKENS",
        "GEMINI_OUTPUT_COST_PER_1M_TOKENS",
        "GEMINI_CACHED_INPUT_COST_PER_1M_TOKENS",
        mode="before",
    )
    @classmethod
    def parse_optional_cost_rate(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned or cleaned.lower() in {"null", "none"}:
                return None
            return cleaned
        return value

    @field_validator("GEMINI_PRICING_VERSION", mode="before")
    @classmethod
    def parse_optional_pricing_version(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        cleaned = str(value).strip()
        return None if not cleaned or cleaned.lower() in {"null", "none"} else cleaned

    @property
    def is_mock_mode(self) -> bool:
        """Return True when offline mock extraction is explicitly active."""
        return self.LLM_MOCK_MODE or self.LLM_PROVIDER == "mock"

    @property
    def has_gemini_api_key(self) -> bool:
        """Return True if a non-empty Gemini API key is configured without exposing its value."""
        return bool(self.GEMINI_API_KEY and self.GEMINI_API_KEY.get_secret_value().strip())

    def get_gemini_api_key_value(self) -> Optional[str]:
        """Return raw Gemini API key for authenticated SDK calls (never log or serialize)."""
        if not self.GEMINI_API_KEY:
            return None
        val = self.GEMINI_API_KEY.get_secret_value().strip()
        return val or None

    def get_secret_values(self) -> list[str]:
        """Return secret strings that must always be redacted from logs."""
        secrets: list[str] = []
        if self.GEMINI_API_KEY:
            raw = self.GEMINI_API_KEY.get_secret_value().strip()
            if raw:
                secrets.append(raw)
        return secrets

    def safe_summary(self) -> dict[str, Any]:
        """Return a non-sensitive configuration summary safe for logging and diagnostics."""
        return {
            "app_name": self.APP_NAME,
            "app_version": self.APP_VERSION,
            "app_env": self.APP_ENV,
            "debug": self.DEBUG,
            "database_url": self.DATABASE_URL,
            "log_level": self.LOG_LEVEL,
            "log_file": self.LOG_FILE,
            "http_timeout": self.HTTP_TIMEOUT,
            "max_retries": self.MAX_RETRIES,
            "ingestion_scheduler_enabled": self.INGESTION_SCHEDULER_ENABLED,
            "ingestion_auto_start": self.INGESTION_AUTO_START,
            "ingestion_interval_minutes": self.INGESTION_INTERVAL_MINUTES,
            "llm_provider": self.LLM_PROVIDER,
            "llm_mock_mode": self.is_mock_mode,
            "gemini_model": self.GEMINI_MODEL,
            "gemini_timeout": self.GEMINI_TIMEOUT,
            "gemini_max_retries": self.GEMINI_MAX_RETRIES,
            "gemini_api_key_configured": self.has_gemini_api_key,
            "gemini_input_cost_per_1m_tokens": self.GEMINI_INPUT_COST_PER_1M_TOKENS,
            "gemini_output_cost_per_1m_tokens": self.GEMINI_OUTPUT_COST_PER_1M_TOKENS,
            "gemini_cached_input_cost_per_1m_tokens": self.GEMINI_CACHED_INPUT_COST_PER_1M_TOKENS,
            "gemini_pricing_version": self.GEMINI_PRICING_VERSION,
        }


def resolve_project_path(path_value: str | Path) -> Path:
    """Resolve a relative path against the project root or return absolute paths unchanged."""
    candidate = Path(path_value)
    if candidate.is_absolute():
        return candidate
    return PROJECT_ROOT / candidate


def get_settings(env_file: Optional[str | Path] = None) -> Settings:
    """Create and return application settings, optionally from a specific .env path."""
    if env_file is not None:
        return Settings(_env_file=env_file)
    default_env = resolve_project_path(".env")
    if default_env.exists():
        return Settings(_env_file=default_env)
    return Settings(_env_file=None)


def load_sources_config(config_path: Optional[str | Path] = None) -> list[SourceConfig]:
    """Load and validate source definitions from config/sources.yaml."""
    target = resolve_project_path(config_path or get_settings().SOURCES_CONFIG_PATH)
    if not target.exists():
        raise ConfigurationError(f"Sources configuration file not found: {target}")

    try:
        raw_content = target.read_text(encoding="utf-8")
        parsed = yaml.safe_load(raw_content)
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Invalid YAML in sources config {target}: {exc}") from exc
    except OSError as exc:
        raise ConfigurationError(f"Unable to read sources config {target}: {exc}") from exc

    if parsed is None:
        return []
    if isinstance(parsed, list):
        payload = {"sources": parsed}
    elif isinstance(parsed, dict):
        payload = parsed
    else:
        raise ConfigurationError(
            f"Sources configuration in {target} must be a mapping or list, got {type(parsed).__name__}"
        )

    try:
        validated = SourcesFileConfig.model_validate(payload)
    except Exception as exc:
        raise ConfigurationError(f"Invalid source configuration in {target}: {exc}") from exc

    return validated.sources
