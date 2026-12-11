"""Pydantic schemas for automated ingestion scheduler status and control responses."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class SchedulerStatusResponse(BaseModel):
    """Live telemetry snapshot for the automated 60-minute news ingestion scheduler."""

    enabled: bool
    running: bool
    paused: bool
    interval_minutes: int
    auto_start: bool
    next_run_time: Optional[datetime] = None
    last_run_time: Optional[datetime] = None
    last_run_status: Optional[str] = None
    last_run_duration: Optional[float] = None
    last_run_articles: Optional[int] = None
    last_run_trigger_type: Optional[str] = None
    current_run_started_at: Optional[datetime] = None
    ingestion_running: bool = False
    error_message: Optional[str] = None


class SchedulerControlResponse(BaseModel):
    """Standard response envelope returned by scheduler lifecycle control endpoints."""

    status: Literal["success"] = "success"
    message: str
    scheduler: SchedulerStatusResponse
