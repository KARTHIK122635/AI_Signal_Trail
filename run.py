"""Command-line entrypoint for running the FastAPI server, Phase 1 ingestion, or Phase 2 extraction."""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
import json
from typing import Optional

import uvicorn

from app.core.config import get_settings
from app.core.exceptions import ExtractionError
from app.core.logging import setup_logging
from app.extraction.gemini_client import GeminiClient
from app.pipeline import run_ingestion_pipeline, run_phase2_pipeline, run_phase3_pipeline
from app.storage.database import DatabaseManager


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AI News Intelligence Platform CLI (Phases 1-3)",
    )
    subparsers = parser.add_subparsers(dest="command")

    serve_parser = subparsers.add_parser("serve", help="Start the FastAPI application server")
    serve_parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    serve_parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    serve_parser.add_argument("--reload", action="store_true", help="Enable auto-reload")

    ingest_parser = subparsers.add_parser(
        "ingest", help="Run the Phase 1 multi-source ingestion and clustering pipeline"
    )
    ingest_parser.add_argument(
        "--config",
        default=None,
        help="Optional path to a sources YAML file (defaults to config/sources.yaml)",
    )

    subparsers.add_parser("init-db", help="Initialize SQLite database tables")

    subparsers.add_parser(
        "model-status",
        help="Check Google Gemini API key configuration and configured model availability",
    )

    extract_parser = subparsers.add_parser(
        "extract",
        help="Run the Phase 2 Gemini extraction, verification, and ranking pipeline",
    )
    mode_group = extract_parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--live",
        action="store_true",
        help="Use live Google Gemini API inference (requires GEMINI_API_KEY; overrides LLM_MOCK_MODE)",
    )
    mode_group.add_argument(
        "--mock",
        action="store_true",
        help="Use offline mock mode (overrides LLM_MOCK_MODE)",
    )
    extract_parser.add_argument(
        "--reprocess",
        action="store_true",
        help="Reprocess already-extracted clusters even if source content has not changed",
    )
    extract_parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of Phase 1 clusters to process",
    )

    edition_parser = subparsers.add_parser(
        "generate-edition",
        help="Run Phase 3 digest generation from persisted Phase 2 extractions",
    )
    edition_parser.add_argument(
        "--title",
        default=None,
        help="Optional custom edition title",
    )
    edition_parser.add_argument(
        "--verified-only",
        action="store_true",
        help="Exclude stories marked needs_review=true from the generated edition",
    )
    edition_parser.add_argument(
        "--output-dir",
        default=None,
        help="Optional directory to also write edition.json and edition.md",
    )

    return parser


async def _check_model_status_async() -> tuple[dict, bool]:
    settings = get_settings()
    async with GeminiClient(
        api_key=settings.get_gemini_api_key_value(),
        model=settings.GEMINI_MODEL,
        timeout=settings.GEMINI_TIMEOUT,
        max_retries=settings.GEMINI_MAX_RETRIES,
        backoff_seconds=settings.GEMINI_BACKOFF_SECONDS,
    ) as client:
        status = await client.check_model_available()
        payload = asdict(status)
        payload["mock_mode"] = settings.is_mock_mode
        return payload, (status.service_reachable and status.model_available)


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    settings = get_settings()

    if args.command == "ingest":
        setup_logging(
            log_level=settings.LOG_LEVEL,
            log_file=settings.LOG_FILE,
            secrets=settings.get_secret_values(),
        )
        summary = asyncio.run(
            run_ingestion_pipeline(
                settings=settings,
                sources_config_path=args.config,
            )
        )
        print(json.dumps(summary.model_dump(mode="json"), indent=2))
        return 0

    if args.command == "init-db":
        setup_logging(
            log_level=settings.LOG_LEVEL,
            log_file=settings.LOG_FILE,
            secrets=settings.get_secret_values(),
        )
        db = DatabaseManager(settings.DATABASE_URL)
        db.init_db()
        healthy = db.check_connection()
        db.dispose()
        print(json.dumps({"database_url": settings.DATABASE_URL, "initialized": True, "healthy": healthy}, indent=2))
        return 0 if healthy else 1

    if args.command == "model-status":
        setup_logging(
            log_level=settings.LOG_LEVEL,
            log_file=settings.LOG_FILE,
            secrets=settings.get_secret_values(),
        )
        payload, ok = asyncio.run(_check_model_status_async())
        print(json.dumps(payload, indent=2))
        return 0 if ok else 1

    if args.command == "extract":
        setup_logging(
            log_level=settings.LOG_LEVEL,
            log_file=settings.LOG_FILE,
            secrets=settings.get_secret_values(),
        )
        mock_override: Optional[bool] = None
        if args.live:
            mock_override = False
        elif args.mock:
            mock_override = True

        try:
            summary, records = asyncio.run(
                run_phase2_pipeline(
                    settings=settings,
                    mock_mode=mock_override,
                    force_reprocess=args.reprocess,
                    limit=args.limit,
                )
            )
        except ExtractionError as exc:
            print(json.dumps({"error": str(exc)}, indent=2))
            return 1

        output = {
            "summary": summary.model_dump(mode="json"),
            "results": [
                {
                    "story_cluster_id": r.story_cluster_id,
                    "status": r.status,
                    "category": r.category.value,
                    "confidence": r.confidence,
                    "verified": r.verification.verified if r.verification else False,
                    "needs_review": r.needs_review,
                    "review_reasons": r.review_reasons,
                    "rank_score": r.ranking.rank_score if r.ranking else 0.0,
                    "source_urls": r.source_urls,
                    "extracted_data": (
                        r.extracted_data.model_dump(mode="json") if r.extracted_data else None
                    ),
                }
                for r in records
            ],
        }
        print(json.dumps(output, indent=2))
        return 0

    if args.command == "generate-edition":
        setup_logging(
            log_level=settings.LOG_LEVEL,
            log_file=settings.LOG_FILE,
            secrets=settings.get_secret_values(),
        )
        persisted, stats = run_phase3_pipeline(
            settings=settings,
            title=args.title,
            include_needs_review=not args.verified_only,
            output_dir=args.output_dir,
        )
        print(
            json.dumps(
                {
                    "status": "success",
                    "edition_id": persisted.edition.edition_id,
                    "total_stories": persisted.edition.total_stories,
                    "section_counts": persisted.edition.section_counts.model_dump(),
                    "excluded_reasons": stats.excluded_reasons,
                    "generated_at": persisted.edition.generated_at.isoformat(),
                },
                indent=2,
            )
        )
        return 0

    host = getattr(args, "host", "127.0.0.1")
    port = getattr(args, "port", 8000)
    reload_flag = getattr(args, "reload", False)
    uvicorn.run("app.main:app", host=host, port=port, reload=reload_flag)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
