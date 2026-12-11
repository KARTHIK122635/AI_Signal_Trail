"""Automated scheduling package integrating APScheduler with FastAPI lifespan."""

from app.scheduler.ingestion_scheduler import IngestionSchedulerService

__all__ = ["IngestionSchedulerService"]
