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


class OllamaUnavailableError(ExtractionError):
    """Raised when the local Ollama inference server cannot be reached or times out."""


class ModelNotFoundError(ExtractionError):
    """Raised when the configured local Ollama model is not installed or available."""


class LLMResponseError(ExtractionError):
    """Raised when Ollama returns empty, malformed, or schema-invalid output."""


class VerificationError(AppBaseError):
    """Raised when independent fact verification encounters an unrecoverable input error."""
