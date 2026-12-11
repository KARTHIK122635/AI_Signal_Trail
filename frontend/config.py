"""Frontend configuration constants, API settings, and editorial labels."""

from __future__ import annotations

import os
from dataclasses import dataclass

PALETTE = {
    "background": "#FFFFFF",
    "sidebar": "#F8FAFC",
    "card": "#F8FAFC",
    "primary": "#111827",
    "secondary": "#1D4ED8",
    "success": "#16A34A",
    "warning": "#D97706",
    "error": "#DC2626",
    "text_primary": "#0F172A",
    "text_secondary": "#64748B",
    "border": "#E2E8F0",
}

CATEGORY_LABELS: dict[str, str] = {
    "FUNDRAISING": "Fundraising",
    "TALENT_LEADERSHIP_MOVES": "Talent / Leadership Moves",
    "STARTUPS_HIRING": "Startups Hiring",
    "COMPANY_SPOTLIGHT": "Company Spotlight",
    "IRRELEVANT": "Filtered / Off-Topic",
}

SECTION_KEYS: list[tuple[str, str, str]] = [
    ("fundraising", "Fundraising", ":material/payments:"),
    ("talent_leadership_moves", "Talent / Leadership Moves", ":material/groups:"),
    ("startups_hiring", "Startups Hiring", ":material/work:"),
    ("company_spotlight", "Company Spotlight", ":material/hub:"),
]

MOCK_MODE_NOTICE = "Mock Mode — Results are generated using test/mock responses."
LIVE_MODE_NOTICE = "Gemini Live — Results generated using the Google Gemini API."
CONFIG_ERROR_NOTICE = "API Configuration Error — GEMINI_API_KEY is missing or invalid."


@dataclass(frozen=True)
class FrontendConfig:
    """Non-secret runtime configuration for the Streamlit client."""

    backend_url: str = os.getenv("BACKEND_API_URL", "http://127.0.0.1:8000").rstrip("/")
    request_timeout: float = float(os.getenv("FRONTEND_REQUEST_TIMEOUT", "15.0"))
    ingestion_timeout: float = float(os.getenv("FRONTEND_INGESTION_TIMEOUT", "120.0"))
    extraction_timeout: float = float(os.getenv("FRONTEND_EXTRACTION_TIMEOUT", "240.0"))
    app_title: str = "AI News Intelligence"
    app_subtitle: str = "Technology news, transformed into verified intelligence."


def get_frontend_config() -> FrontendConfig:
    """Read current frontend settings dynamically from environment with safe defaults."""
    return FrontendConfig(
        backend_url=os.getenv("BACKEND_API_URL", "http://127.0.0.1:8000").rstrip("/"),
        request_timeout=float(os.getenv("FRONTEND_REQUEST_TIMEOUT", "15.0")),
        ingestion_timeout=float(os.getenv("FRONTEND_INGESTION_TIMEOUT", "120.0")),
        extraction_timeout=float(os.getenv("FRONTEND_EXTRACTION_TIMEOUT", "240.0")),
    )
