"""End-to-end Phase 1 ingestion, processing, and SQLite persistence pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
import uuid

import httpx

from app.core.config import Settings, SourceConfig, get_settings
from app.core.logging import get_logger
from app.digest.generator import DigestGenerationStats, DigestGenerator, write_edition_files
from app.extraction.extraction_service import ExtractionService, MockResponder
from app.extraction.ollama_client import OllamaClient
from app.extraction.schemas import ExtractedStoryRecord, ExtractionRunSummary
from app.ingestion.ingestion_service import IngestionService
from app.processing.clustering import StoryClusterer
from app.processing.deduplicator import ArticleDeduplicator
from app.processing.text_cleaner import clean_article_text
from app.processing.url_normalizer import normalize_url
from app.schemas.article import (
    ArticleRecord,
    RawArticleItem,
    compute_content_hash,
    parse_datetime_to_utc,
)
from app.schemas.edition import PersistedEdition
from app.schemas.story import IngestionRunSummary
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository

logger = get_logger(__name__)


def convert_raw_item_to_article(raw_item: RawArticleItem) -> ArticleRecord:
    """Clean, normalize, and validate a RawArticleItem into a common ArticleRecord."""
    if not raw_item.title or not raw_item.title.strip():
        raise ValueError(f"Missing article title from source {raw_item.source_name!r}")
    if not raw_item.url or not raw_item.url.strip():
        raise ValueError(f"Missing article URL for {raw_item.title!r}")

    url_result = normalize_url(raw_item.url)
    cleaned = clean_article_text(
        raw_item.raw_content,
        fallback_summary=raw_item.summary,
        fallback_title=raw_item.title,
    )
    if not cleaned.clean_text:
        raise ValueError(f"Empty clean_text after extraction for {url_result.original_url!r}")

    published_at: Optional[datetime] = None
    if raw_item.published_at is not None and raw_item.published_at != "":
        published_at = parse_datetime_to_utc(raw_item.published_at)
        if published_at is None:
            logger.warning(
                "Unparseable published_at %r for %s; preserving as None",
                raw_item.published_at,
                url_result.original_url,
            )

    clean_title = " ".join(raw_item.title.split())
    extraction_status = cleaned.extraction_status
    if raw_item.extraction_status == "html_title_only":
        extraction_status = "fallback"
    elif (
        raw_item.extraction_status in {"html_index_only", "html_fallback_snippet", "html_partial"}
        and extraction_status == "complete"
    ):
        extraction_status = "partial"

    content_hash = compute_content_hash(clean_title, cleaned.clean_text)

    return ArticleRecord(
        title=clean_title,
        url=url_result.original_url,
        normalized_url=url_result.normalized_url,
        published_at=published_at,
        source_name=raw_item.source_name,
        clean_text=cleaned.clean_text,
        fetched_at=parse_datetime_to_utc(raw_item.fetched_at) or datetime.now(timezone.utc),
        content_hash=content_hash,
        extraction_status=extraction_status,
        author=raw_item.author,
    )


async def run_ingestion_pipeline(
    *,
    settings: Optional[Settings] = None,
    sources_config_path: Optional[str | Path] = None,
    sources: Optional[list[SourceConfig]] = None,
    db_manager: Optional[DatabaseManager] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> IngestionRunSummary:
    """Execute the complete Phase 1 pipeline in strict sequential order.

    Steps:
    1. Load source configuration.
    2-3. Fetch enabled RSS, Atom, and HTML sources.
    4-7. Convert raw items into cleaned, URL-normalized, validated ArticleRecords.
    8. Deduplicate repeated coverage.
    9. Cluster articles covering the same event into StoryClusters.
    10. Persist articles, clusters, and run summary to SQLite.
    11. Return the IngestionRunSummary.
    """
    active_settings = settings or get_settings()
    started_at = datetime.now(timezone.utc)
    run_id = f"run-{started_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"

    logger.info("Starting Phase 1 ingestion pipeline (run_id=%s)", run_id)

    owns_db = db_manager is None
    active_db = db_manager or DatabaseManager(active_settings.DATABASE_URL)

    try:
        active_db.init_db()

        ingestion_service = IngestionService(
            settings=active_settings,
            sources_config_path=sources_config_path,
            sources=sources,
            http_client=http_client,
        )
        batch = await ingestion_service.ingest_all()

        valid_articles: list[ArticleRecord] = []
        invalid_articles = 0
        for raw_item in batch.items:
            try:
                article = convert_raw_item_to_article(raw_item)
                valid_articles.append(article)
            except Exception as exc:
                invalid_articles += 1
                logger.warning(
                    "Invalid article rejected (source=%s, url=%s): %s",
                    raw_item.source_name,
                    raw_item.url,
                    exc,
                )

        deduplicator = ArticleDeduplicator(
            title_threshold=active_settings.DEDUP_TITLE_THRESHOLD,
            text_threshold=active_settings.DEDUP_TEXT_THRESHOLD,
            combined_threshold=active_settings.DEDUP_COMBINED_THRESHOLD,
        )
        dedup_result = deduplicator.deduplicate(valid_articles)
        logger.info(
            "Articles deduplicated: valid=%d duplicates_identified=%d groups_merged=%d",
            len(valid_articles),
            dedup_result.duplicate_articles_identified,
            dedup_result.duplicate_groups_merged,
        )

        clusterer = StoryClusterer(
            title_threshold=active_settings.CLUSTER_TITLE_THRESHOLD,
            combined_threshold=active_settings.CLUSTER_COMBINED_THRESHOLD,
        )
        clustering_result = clusterer.cluster(dedup_result.articles)
        logger.info(
            "Story clusters created: total=%d multi_source=%d",
            clustering_result.total_clusters,
            clustering_result.multi_source_clusters,
        )

        with active_db.session_scope() as session:
            repo = NewsRepository(session)
            save_stats = repo.save_clusters(clustering_result.clusters)

            completed_at = datetime.now(timezone.utc)
            summary = IngestionRunSummary(
                run_id=run_id,
                started_at=started_at,
                completed_at=completed_at,
                total_sources_configured=batch.total_sources_configured,
                sources_enabled=batch.sources_enabled,
                sources_succeeded=batch.sources_succeeded,
                sources_failed=batch.sources_failed,
                total_items_fetched=len(batch.items),
                valid_articles=len(valid_articles),
                invalid_articles=invalid_articles,
                duplicate_articles_identified=dedup_result.duplicate_articles_identified,
                duplicate_groups_merged=dedup_result.duplicate_groups_merged,
                story_clusters_created=clustering_result.total_clusters,
                articles_saved=save_stats.total_articles_saved,
                clusters_saved=save_stats.total_clusters_saved,
                source_results=batch.source_results,
            )
            repo.save_run_summary(summary)

        logger.info(
            "Articles and clusters saved to SQLite: articles_saved=%d clusters_saved=%d",
            summary.articles_saved,
            summary.clusters_saved,
        )
        logger.info("Phase 1 ingestion pipeline completed (run_id=%s)", run_id)
        return summary
    except Exception as exc:
        logger.exception("Unexpected error during ingestion pipeline (%s): %s", run_id, exc)
        raise
    finally:
        if owns_db:
            active_db.dispose()


async def run_phase2_pipeline(
    *,
    settings: Optional[Settings] = None,
    db_manager: Optional[DatabaseManager] = None,
    ollama_client: Optional[OllamaClient] = None,
    mock_mode: Optional[bool] = None,
    mock_responder: Optional[MockResponder] = None,
    force_reprocess: bool = False,
    limit: Optional[int] = None,
) -> tuple[ExtractionRunSummary, list[ExtractedStoryRecord]]:
    """Execute the Phase 2 extraction, verification, ranking, and persistence pipeline."""
    active_settings = settings or get_settings()
    logger.info("Starting Phase 2 extraction & fact-grounding pipeline")

    owns_db = db_manager is None
    active_db = db_manager or DatabaseManager(active_settings.DATABASE_URL)

    try:
        active_db.init_db()
        with active_db.session_scope() as session:
            repo = NewsRepository(session)
            clusters = repo.list_clusters(limit=limit or 500)
            service = ExtractionService(
                settings=active_settings,
                ollama_client=ollama_client,
                mock_mode=mock_mode,
                mock_responder=mock_responder,
            )
            summary, ranked_records = await service.process_clusters(
                clusters,
                repository=repo,
                force_reprocess=force_reprocess,
            )

        logger.info(
            "Phase 2 pipeline completed (run_id=%s): processed=%d extracted=%d irrelevant=%d needs_review=%d failed=%d",
            summary.run_id,
            summary.clusters_processed,
            summary.extracted_count,
            summary.irrelevant_clusters_filtered,
            summary.needs_review_count,
            summary.failed_count,
        )
        return summary, ranked_records
    finally:
        if owns_db:
            active_db.dispose()


def run_phase3_pipeline(
    *,
    settings: Optional[Settings] = None,
    db_manager: Optional[DatabaseManager] = None,
    title: Optional[str] = None,
    include_needs_review: bool = True,
    output_dir: Optional[str | Path] = None,
) -> tuple[PersistedEdition, DigestGenerationStats]:
    """Execute the Phase 3 edition generation and SQLite persistence workflow."""
    active_settings = settings or get_settings()
    logger.info("Starting Phase 3 digest edition generation pipeline")

    owns_db = db_manager is None
    active_db = db_manager or DatabaseManager(active_settings.DATABASE_URL)

    try:
        active_db.init_db()
        with active_db.session_scope() as session:
            repo = NewsRepository(session)
            generator = DigestGenerator()
            persisted, stats = generator.generate_and_persist(
                repo,
                title=title,
                include_needs_review=include_needs_review,
            )

        target_dir = output_dir or active_settings.EDITION_OUTPUT_DIR
        if target_dir:
            write_edition_files(persisted.edition, persisted.markdown, target_dir)

        return persisted, stats
    finally:
        if owns_db:
            active_db.dispose()
