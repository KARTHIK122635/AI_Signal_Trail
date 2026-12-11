"""Custom exception hierarchy for the AI News Intelligence Platform."""

from __future__ import annotations

from typing import Optional


class AppBaseError(Exception):
    """Base exception for all application-specific errors."""


class ConfigurationError(AppBaseError):
    """Raised when environment or YAML source configuration is invalid."""


class IngestionError(AppBaseError):
    """Raised when fetching or parsing from a news source fails."""

    def __init__(
        self,
        message: str,
        *,
        source_name: Optional[str] = None,
        source_url: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.source_name = source_name
        self.source_url = source_url


class ConnectorError(IngestionError):
    """Raised when an HTTP request, feed parse, or HTML parse fails."""


class ProcessingError(AppBaseError):
    """Raised when text cleaning, URL normalization, deduplication, or clustering fails."""


class StorageError(AppBaseError):
    """Raised when reading from or writing to the database fails."""


class DatabaseConnectionError(StorageError):
    """Raised when the SQLite database connection or initialization fails."""


class ExtractionError(AppBaseError):
    """Base exception for Phase 2 LLM extraction failures."""


class LLMConfigurationError(ExtractionError):
    """Raised when Gemini live inference is selected without valid API credentials or configuration."""


class LLMUnavailableError(ExtractionError):
    """Raised when the Gemini API service cannot be reached or returns transient server failures."""


class LLMRateLimitError(LLMUnavailableError):
    """Raised when the Gemini API rejects requests due to quota or rate limits (HTTP 429)."""


class LLMTimeoutError(LLMUnavailableError):
    """Raised when a Gemini API request exceeds the configured timeout."""


class ModelNotFoundError(ExtractionError):
    """Raised when the configured Gemini model identifier is invalid or unavailable."""


class LLMResponseError(ExtractionError):
    """Raised when Gemini returns empty, malformed, or schema-invalid output."""


class VerificationError(AppBaseError):
    """Raised when independent fact verification encounters an unrecoverable input error."""


class IngestionAlreadyRunningError(AppBaseError):
    """Raised when a manual ingestion is requested while another run is active."""


class SchedulerStateError(AppBaseError):
    """Raised when an invalid scheduler lifecycle transition is requested."""
