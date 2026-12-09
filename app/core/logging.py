"""Centralized logging configuration with secret redaction."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
from typing import Iterable, Optional

from app.core.config import resolve_project_path

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"

_SECRET_PATTERN = re.compile(
    r"(?i)(api[_-]?key|token|secret|authorization)\s*[:=]\s*(['\"]?)([^\s,'\";]+)\2"
)


class SecretRedactingFilter(logging.Filter):
    """Logging filter that masks sensitive values and credential-like key/value pairs."""

    def __init__(self, secrets: Optional[Iterable[str]] = None) -> None:
        super().__init__()
        self._secrets = [s for s in (secrets or []) if s]

    def update_secrets(self, secrets: Iterable[str]) -> None:
        self._secrets = [s for s in secrets if s]

    def _redact_text(self, text: str) -> str:
        redacted = text
        for secret in self._secrets:
            if secret in redacted:
                redacted = redacted.replace(secret, "***REDACTED***")
        redacted = _SECRET_PATTERN.sub(r"\1=\2***REDACTED***\2", redacted)
        return redacted

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._redact_text(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    self._redact_text(arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: (self._redact_text(v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
        return True


_redacting_filter = SecretRedactingFilter()


def setup_logging(
    log_level: str = "INFO",
    log_file: str | Path = "logs/application.log",
    secrets: Optional[Iterable[str]] = None,
) -> logging.Logger:
    """Configure root logger with console and file handlers and return application logger."""
    resolved_log_path = resolve_project_path(log_file)
    resolved_log_path.parent.mkdir(parents=True, exist_ok=True)

    _redacting_filter.update_secrets(secrets or [])

    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    # Close and clear existing handlers so repeated calls (e.g., tests or CLI) stay clean
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    formatter = logging.Formatter(fmt=LOG_FORMAT, datefmt=DATE_FORMAT)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(_redacting_filter)

    file_handler = RotatingFileHandler(
        filename=str(resolved_log_path),
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(_redacting_filter)

    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)

    # Keep third-party HTTP libraries concise unless DEBUG is explicitly requested
    if numeric_level > logging.DEBUG:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)

    return logging.getLogger("ai_news_intelligence")


def get_logger(name: str) -> logging.Logger:
    """Return a module-scoped logger."""
    return logging.getLogger(name)
