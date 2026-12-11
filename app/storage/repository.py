"""Repository pattern encapsulating SQLite persistence for articles and story clusters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import StorageError
from app.extraction.schemas import (
    CATEGORY_SCHEMA_MAP,
    ExtractedStoryRecord,
    ExtractionCategory,
    ExtractionRunSummary,
    RankingResult,
    VerificationResult,
)
from app.schemas.article import ArticleRecord, parse_datetime_to_utc
from app.schemas.edition import (
    EditionDocument,
    EditionSectionCounts,
    EditionSummary,
    PersistedEdition,
)
from app.schemas.story import IngestionRunSummary, SourceFetchStats, StoryCluster
from app.storage.models import (
    ArticleORM,
    EditionORM,
    ExtractionRunORM,
    IngestionRunORM,
    StoryClusterORM,
    StoryExtractionORM,
)


@dataclass
class PersistenceResult:
    """Counts of inserted and updated records during repository persistence."""

    articles_inserted: int = 0
    articles_updated: int = 0
    clusters_inserted: int = 0
    clusters_updated: int = 0

    @property
    def total_articles_saved(self) -> int:
        return self.articles_inserted + self.articles_updated

    @property
    def total_clusters_saved(self) -> int:
        return self.clusters_inserted + self.clusters_updated


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _orm_to_article(row: ArticleORM) -> ArticleRecord:
    return ArticleRecord(
        title=row.title,
        url=row.url,
        normalized_url=row.normalized_url,
        published_at=_ensure_utc(row.published_at),
        source_name=row.source_name,
        clean_text=row.clean_text,
        fetched_at=_ensure_utc(row.fetched_at) or datetime.now(timezone.utc),
        content_hash=row.content_hash,
        extraction_status=row.extraction_status,  # type: ignore[arg-type]
        author=row.author,
        duplicate_group=row.duplicate_group,
        similarity_score=row.similarity_score,
        duplicate_reason=row.duplicate_reason,
        is_duplicate=row.is_duplicate,
        canonical_article_url=row.canonical_article_url,
    )


def _orm_to_cluster(row: StoryClusterORM) -> StoryCluster:
    raw_dates = json.loads(row.published_dates_json or "[]")
    parsed_dates = [parse_datetime_to_utc(d) if d is not None else None for d in raw_dates]
    articles = [_orm_to_article(a) for a in row.articles]
    return StoryCluster(
        cluster_id=row.cluster_id,
        representative_title=row.representative_title,
        representative_url=row.representative_url,
        representative_clean_text=row.representative_clean_text,
        article_count=row.article_count,
        source_names=json.loads(row.source_names_json or "[]"),
        source_urls=json.loads(row.source_urls_json or "[]"),
        normalized_urls=json.loads(row.normalized_urls_json or "[]"),
        published_dates=parsed_dates,
        earliest_published_at=_ensure_utc(row.earliest_published_at),
        latest_published_at=_ensure_utc(row.latest_published_at),
        articles=articles,
        cluster_reason=row.cluster_reason,
    )


def _orm_to_extraction(row: StoryExtractionORM) -> ExtractedStoryRecord:
    category = ExtractionCategory(row.category)
    extracted_data = None
    if row.extracted_data_json and category in CATEGORY_SCHEMA_MAP:
        payload = json.loads(row.extracted_data_json)
        extracted_data = CATEGORY_SCHEMA_MAP[category].model_validate(payload)

    verification = VerificationResult(
        verified=row.verified,
        unsupported_facts=json.loads(row.unsupported_facts_json or "[]"),
        verification_warnings=json.loads(row.verification_warnings_json or "[]"),
        needs_review=row.needs_review,
        review_reasons=json.loads(row.review_reasons_json or "[]"),
        checked_claims=json.loads(row.checked_claims_json or "{}"),
    )
    ranking = RankingResult(
        rank_score=row.rank_score,
        recency_score=row.recency_score,
        signal_quality_score=row.signal_quality_score,
        ranking_reasons=json.loads(row.ranking_reasons_json or "[]"),
    )

    return ExtractedStoryRecord(
        story_cluster_id=row.story_cluster_id,
        status=row.status,  # type: ignore[arg-type]
        category=category,
        extracted_data=extracted_data,  # type: ignore[arg-type]
        source_urls=json.loads(row.source_urls_json or "[]"),
        confidence=row.confidence,
        needs_review=row.needs_review,
        review_reasons=json.loads(row.review_reasons_json or "[]"),
        extraction_model=row.extraction_model,
        extraction_timestamp=_ensure_utc(row.extraction_timestamp) or row.extraction_timestamp,
        published_at=_ensure_utc(row.published_at),
        verification=verification,
        ranking=ranking,
        cluster_content_hash=row.cluster_content_hash,
        raw_model_response=row.raw_model_response,
        error_message=row.error_message,
    )


class NewsRepository:
    """Data access repository separating SQLite storage from ingestion and processing."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert_article(
        self,
        article: ArticleRecord,
        cluster_id: Optional[str] = None,
    ) -> tuple[ArticleORM, bool]:
        """Insert a new article or update the existing record for (normalized_url, source_name).

        Returns (orm_instance, is_new).
        """
        stmt = select(ArticleORM).where(
            ArticleORM.normalized_url == article.normalized_url,
            ArticleORM.source_name == article.source_name,
        )
        existing = self.session.scalar(stmt)
        if existing is None:
            row = ArticleORM(
                title=article.title,
                url=article.url,
                normalized_url=article.normalized_url,
                published_at=article.published_at,
                source_name=article.source_name,
                clean_text=article.clean_text,
                fetched_at=article.fetched_at,
                content_hash=article.content_hash,
                extraction_status=article.extraction_status,
                author=article.author,
                duplicate_group=article.duplicate_group,
                similarity_score=article.similarity_score,
                duplicate_reason=article.duplicate_reason,
                is_duplicate=article.is_duplicate,
                canonical_article_url=article.canonical_article_url,
                cluster_id=cluster_id,
            )
            self.session.add(row)
            return row, True

        existing.title = article.title
        existing.url = article.url
        existing.published_at = article.published_at
        existing.clean_text = article.clean_text
        existing.fetched_at = article.fetched_at
        existing.content_hash = article.content_hash
        existing.extraction_status = article.extraction_status
        existing.author = article.author
        existing.duplicate_group = article.duplicate_group
        existing.similarity_score = article.similarity_score
        existing.duplicate_reason = article.duplicate_reason
        existing.is_duplicate = article.is_duplicate
        existing.canonical_article_url = article.canonical_article_url
        if cluster_id is not None:
            existing.cluster_id = cluster_id
        return existing, False

    def save_articles(self, articles: list[ArticleRecord]) -> PersistenceResult:
        """Persist a batch of articles idempotently without creating duplicate rows."""
        result = PersistenceResult()
        seen_keys: set[tuple[str, str]] = set()
        for article in articles:
            key = (article.normalized_url, article.source_name)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            _, is_new = self.upsert_article(article)
            if is_new:
                result.articles_inserted += 1
            else:
                result.articles_updated += 1
        self.session.flush()
        return result

    def save_clusters(self, clusters: list[StoryCluster]) -> PersistenceResult:
        """Persist story clusters and their member articles atomically."""
        result = PersistenceResult()
        seen_article_keys: set[tuple[str, str]] = set()

        for cluster in clusters:
            existing_cluster = self.session.scalar(
                select(StoryClusterORM).where(StoryClusterORM.cluster_id == cluster.cluster_id)
            )
            serialized_dates = [
                dt.isoformat() if dt is not None else None for dt in cluster.published_dates
            ]

            if existing_cluster is None:
                cluster_row = StoryClusterORM(
                    cluster_id=cluster.cluster_id,
                    representative_title=cluster.representative_title,
                    representative_url=cluster.representative_url,
                    representative_clean_text=cluster.representative_clean_text,
                    article_count=cluster.article_count,
                    source_names_json=json.dumps(cluster.source_names),
                    source_urls_json=json.dumps(cluster.source_urls),
                    normalized_urls_json=json.dumps(cluster.normalized_urls),
                    published_dates_json=json.dumps(serialized_dates),
                    earliest_published_at=cluster.earliest_published_at,
                    latest_published_at=cluster.latest_published_at,
                    cluster_reason=cluster.cluster_reason,
                )
                self.session.add(cluster_row)
                result.clusters_inserted += 1
            else:
                existing_cluster.representative_title = cluster.representative_title
                existing_cluster.representative_url = cluster.representative_url
                existing_cluster.representative_clean_text = cluster.representative_clean_text
                existing_cluster.article_count = cluster.article_count
                existing_cluster.source_names_json = json.dumps(cluster.source_names)
                existing_cluster.source_urls_json = json.dumps(cluster.source_urls)
                existing_cluster.normalized_urls_json = json.dumps(cluster.normalized_urls)
                existing_cluster.published_dates_json = json.dumps(serialized_dates)
                existing_cluster.earliest_published_at = cluster.earliest_published_at
                existing_cluster.latest_published_at = cluster.latest_published_at
                existing_cluster.cluster_reason = cluster.cluster_reason
                result.clusters_updated += 1

            self.session.flush()

            for article in cluster.articles:
                key = (article.normalized_url, article.source_name)
                if key in seen_article_keys:
                    continue
                seen_article_keys.add(key)
                _, is_new = self.upsert_article(article, cluster_id=cluster.cluster_id)
                if is_new:
                    result.articles_inserted += 1
                else:
                    result.articles_updated += 1

        self.session.flush()
        return result

    def save_run_summary(self, summary: IngestionRunSummary) -> IngestionRunORM:
        """Persist or update a pipeline execution summary idempotently by run_id."""
        serialized_sources = json.dumps([s.model_dump(mode="json") for s in summary.source_results])
        existing = self.session.scalar(
            select(IngestionRunORM).where(IngestionRunORM.run_id == summary.run_id)
        )
        if existing is None:
            row = IngestionRunORM(
                run_id=summary.run_id,
                trigger_type=summary.trigger_type,
                execution_status=summary.execution_status,
                started_at=summary.started_at,
                completed_at=summary.completed_at,
                duration_seconds=summary.duration_seconds,
                total_sources_configured=summary.total_sources_configured,
                sources_enabled=summary.sources_enabled,
                sources_succeeded=summary.sources_succeeded,
                sources_failed=summary.sources_failed,
                total_items_fetched=summary.total_items_fetched,
                valid_articles=summary.valid_articles,
                invalid_articles=summary.invalid_articles,
                duplicate_articles_identified=summary.duplicate_articles_identified,
                duplicate_groups_merged=summary.duplicate_groups_merged,
                story_clusters_created=summary.story_clusters_created,
                articles_saved=summary.articles_saved,
                clusters_saved=summary.clusters_saved,
                error_details=summary.error_details,
                source_results_json=serialized_sources,
            )
            self.session.add(row)
            self.session.flush()
            return row

        existing.trigger_type = summary.trigger_type
        existing.execution_status = summary.execution_status
        existing.started_at = summary.started_at
        existing.completed_at = summary.completed_at
        existing.duration_seconds = summary.duration_seconds
        existing.total_sources_configured = summary.total_sources_configured
        existing.sources_enabled = summary.sources_enabled
        existing.sources_succeeded = summary.sources_succeeded
        existing.sources_failed = summary.sources_failed
        existing.total_items_fetched = summary.total_items_fetched
        existing.valid_articles = summary.valid_articles
        existing.invalid_articles = summary.invalid_articles
        existing.duplicate_articles_identified = summary.duplicate_articles_identified
        existing.duplicate_groups_merged = summary.duplicate_groups_merged
        existing.story_clusters_created = summary.story_clusters_created
        existing.articles_saved = summary.articles_saved
        existing.clusters_saved = summary.clusters_saved
        existing.error_details = summary.error_details
        existing.source_results_json = serialized_sources
        self.session.flush()
        return existing

    def get_article(self, normalized_url: str, source_name: Optional[str] = None) -> Optional[ArticleRecord]:
        """Retrieve an article by normalized URL (and optionally source_name)."""
        stmt = select(ArticleORM).where(ArticleORM.normalized_url == normalized_url)
        if source_name is not None:
            stmt = stmt.where(ArticleORM.source_name == source_name)
        row = self.session.scalar(stmt)
        return _orm_to_article(row) if row is not None else None

    def list_articles(self, limit: int = 100, offset: int = 0) -> list[ArticleRecord]:
        """Return persisted articles ordered by publication/fetch recency."""
        stmt = (
            select(ArticleORM)
            .order_by(ArticleORM.published_at.desc(), ArticleORM.fetched_at.desc(), ArticleORM.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = self.session.scalars(stmt).all()
        return [_orm_to_article(r) for r in rows]

    def get_cluster(self, cluster_id: str) -> Optional[StoryCluster]:
        """Retrieve a story cluster and its member articles by cluster_id."""
        stmt = (
            select(StoryClusterORM)
            .options(selectinload(StoryClusterORM.articles))
            .where(StoryClusterORM.cluster_id == cluster_id)
        )
        row = self.session.scalar(stmt)
        return _orm_to_cluster(row) if row is not None else None

    def list_clusters(self, limit: int = 100, offset: int = 0) -> list[StoryCluster]:
        """Return persisted story clusters with their member articles."""
        stmt = (
            select(StoryClusterORM)
            .options(selectinload(StoryClusterORM.articles))
            .order_by(StoryClusterORM.latest_published_at.desc(), StoryClusterORM.id.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = self.session.scalars(stmt).all()
        return [_orm_to_cluster(r) for r in rows]

    def count_articles(self) -> int:
        """Return total number of stored article rows."""
        return int(self.session.scalar(select(func.count(ArticleORM.id))) or 0)

    def count_clusters(self) -> int:
        """Return total number of stored story cluster rows."""
        return int(self.session.scalar(select(func.count(StoryClusterORM.id))) or 0)

    def list_runs(self, limit: int = 20) -> list[IngestionRunSummary]:
        """Return recent ingestion run summaries ordered newest first."""
        stmt = (
            select(IngestionRunORM)
            .order_by(IngestionRunORM.started_at.desc(), IngestionRunORM.id.desc())
            .limit(limit)
        )
        rows = self.session.scalars(stmt).all()
        summaries: list[IngestionRunSummary] = []
        for row in rows:
            raw_sources = json.loads(row.source_results_json or "[]")
            started_utc = _ensure_utc(row.started_at) or row.started_at
            completed_utc = _ensure_utc(row.completed_at) or row.completed_at
            computed_dur = (
                row.duration_seconds
                if getattr(row, "duration_seconds", None) is not None and row.duration_seconds > 0
                else max(0.0, (completed_utc - started_utc).total_seconds())
            )
            summaries.append(
                IngestionRunSummary(
                    run_id=row.run_id,
                    trigger_type=(
                        row.trigger_type if row.trigger_type in {"manual", "scheduled"} else "manual"
                    ),
                    execution_status=(
                        row.execution_status
                        if row.execution_status in {"running", "success", "partial_success", "failed"}
                        else "success"
                    ),
                    started_at=started_utc,
                    completed_at=completed_utc,
                    duration_seconds=round(float(computed_dur), 3),
                    total_sources_configured=row.total_sources_configured,
                    sources_enabled=row.sources_enabled,
                    sources_succeeded=row.sources_succeeded,
                    sources_failed=row.sources_failed,
                    total_items_fetched=row.total_items_fetched,
                    valid_articles=row.valid_articles,
                    invalid_articles=row.invalid_articles,
                    duplicate_articles_identified=row.duplicate_articles_identified,
                    duplicate_groups_merged=row.duplicate_groups_merged,
                    story_clusters_created=row.story_clusters_created,
                    articles_saved=row.articles_saved,
                    clusters_saved=row.clusters_saved,
                    error_details=row.error_details,
                    source_results=[SourceFetchStats.model_validate(s) for s in raw_sources],
                )
            )
        return summaries

    def upsert_extraction(self, record: ExtractedStoryRecord) -> tuple[StoryExtractionORM, bool]:
        """Insert or update a Phase 2 story extraction record keyed by story_cluster_id."""
        stmt = select(StoryExtractionORM).where(
            StoryExtractionORM.story_cluster_id == record.story_cluster_id
        )
        existing = self.session.scalar(stmt)

        extracted_json = (
            json.dumps(record.extracted_data.model_dump(mode="json"))
            if record.extracted_data is not None
            else None
        )
        verified = record.verification.verified if record.verification is not None else False
        unsupported = record.verification.unsupported_facts if record.verification is not None else []
        warnings = record.verification.verification_warnings if record.verification is not None else []
        checked_claims = record.verification.checked_claims if record.verification is not None else {}

        rank_score = record.ranking.rank_score if record.ranking is not None else 0.0
        recency_score = record.ranking.recency_score if record.ranking is not None else 0.0
        signal_score = record.ranking.signal_quality_score if record.ranking is not None else 0.0
        ranking_reasons = record.ranking.ranking_reasons if record.ranking is not None else []

        if existing is None:
            row = StoryExtractionORM(
                story_cluster_id=record.story_cluster_id,
                status=record.status,
                category=record.category.value,
                extracted_data_json=extracted_json,
                source_urls_json=json.dumps(record.source_urls),
                confidence=record.confidence,
                verified=verified,
                needs_review=record.needs_review,
                review_reasons_json=json.dumps(record.review_reasons),
                unsupported_facts_json=json.dumps(unsupported),
                verification_warnings_json=json.dumps(warnings),
                checked_claims_json=json.dumps(checked_claims),
                rank_score=rank_score,
                recency_score=recency_score,
                signal_quality_score=signal_score,
                ranking_reasons_json=json.dumps(ranking_reasons),
                extraction_model=record.extraction_model,
                extraction_timestamp=record.extraction_timestamp,
                published_at=record.published_at,
                cluster_content_hash=record.cluster_content_hash,
                raw_model_response=record.raw_model_response,
                error_message=record.error_message,
            )
            self.session.add(row)
            return row, True

        existing.status = record.status
        existing.category = record.category.value
        existing.extracted_data_json = extracted_json
        existing.source_urls_json = json.dumps(record.source_urls)
        existing.confidence = record.confidence
        existing.verified = verified
        existing.needs_review = record.needs_review
        existing.review_reasons_json = json.dumps(record.review_reasons)
        existing.unsupported_facts_json = json.dumps(unsupported)
        existing.verification_warnings_json = json.dumps(warnings)
        existing.checked_claims_json = json.dumps(checked_claims)
        existing.rank_score = rank_score
        existing.recency_score = recency_score
        existing.signal_quality_score = signal_score
        existing.ranking_reasons_json = json.dumps(ranking_reasons)
        existing.extraction_model = record.extraction_model
        existing.extraction_timestamp = record.extraction_timestamp
        existing.published_at = record.published_at
        existing.cluster_content_hash = record.cluster_content_hash
        existing.raw_model_response = record.raw_model_response
        existing.error_message = record.error_message
        return existing, False

    def save_extractions(self, records: list[ExtractedStoryRecord]) -> tuple[int, int]:
        """Persist a batch of Phase 2 extraction records idempotently."""
        inserted = 0
        updated = 0
        for record in records:
            _, is_new = self.upsert_extraction(record)
            if is_new:
                inserted += 1
            else:
                updated += 1
        self.session.flush()
        return inserted, updated

    def get_extraction_by_cluster(self, story_cluster_id: str) -> Optional[ExtractedStoryRecord]:
        """Retrieve a persisted extraction record for a given Phase 1 cluster ID."""
        stmt = select(StoryExtractionORM).where(
            StoryExtractionORM.story_cluster_id == story_cluster_id
        )
        row = self.session.scalar(stmt)
        return _orm_to_extraction(row) if row is not None else None

    def list_extractions(
        self,
        *,
        status: Optional[str] = None,
        category: Optional[ExtractionCategory] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ExtractedStoryRecord]:
        """List Phase 2 extraction records ordered by rank_score descending."""
        stmt = select(StoryExtractionORM)
        if status is not None:
            stmt = stmt.where(StoryExtractionORM.status == status)
        if category is not None:
            stmt = stmt.where(StoryExtractionORM.category == category.value)
        stmt = (
            stmt.order_by(
                StoryExtractionORM.rank_score.desc(),
                StoryExtractionORM.published_at.desc(),
                StoryExtractionORM.story_cluster_id.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = self.session.scalars(stmt).all()
        return [_orm_to_extraction(r) for r in rows]

    def count_extractions(self, status: Optional[str] = None) -> int:
        """Count stored Phase 2 extraction records, optionally filtered by status."""
        stmt = select(func.count(StoryExtractionORM.id))
        if status is not None:
            stmt = stmt.where(StoryExtractionORM.status == status)
        return int(self.session.scalar(stmt) or 0)

    def save_extraction_run_summary(self, summary: ExtractionRunSummary) -> ExtractionRunORM:
        """Persist a Phase 2 extraction pipeline execution summary."""
        row = ExtractionRunORM(
            run_id=summary.run_id,
            started_at=summary.started_at,
            completed_at=summary.completed_at,
            model_name=summary.model_name,
            mock_mode=summary.mock_mode,
            total_clusters_available=summary.total_clusters_available,
            clusters_processed=summary.clusters_processed,
            clusters_skipped_cached=summary.clusters_skipped_cached,
            irrelevant_clusters_filtered=summary.irrelevant_clusters_filtered,
            extracted_count=summary.extracted_count,
            failed_count=summary.failed_count,
            verified_count=summary.verified_count,
            needs_review_count=summary.needs_review_count,
            category_counts_json=json.dumps(summary.category_counts),
            llm_calls=summary.llm_calls,
            input_tokens=summary.input_tokens,
            output_tokens=summary.output_tokens,
            total_tokens=summary.total_tokens,
            thoughts_tokens=summary.thoughts_tokens,
            cached_tokens=summary.cached_tokens,
            estimated_cost_usd=summary.estimated_cost_usd,
            usage_source=summary.usage_source,
            duration_seconds=summary.duration_seconds,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def list_extraction_runs(self, limit: int = 20) -> list[ExtractionRunSummary]:
        """List recent Phase 2 extraction execution summaries."""
        stmt = (
            select(ExtractionRunORM)
            .order_by(ExtractionRunORM.started_at.desc(), ExtractionRunORM.id.desc())
            .limit(limit)
        )
        rows = self.session.scalars(stmt).all()
        summaries: list[ExtractionRunSummary] = []
        valid_sources = {"api_metadata", "estimated", "mock_zero", "unavailable"}
        for row in rows:
            started = _ensure_utc(row.started_at) or row.started_at
            completed = _ensure_utc(row.completed_at) or row.completed_at
            duration = float(getattr(row, "duration_seconds", 0.0) or 0.0)
            if duration == 0.0 and completed > started:
                duration = round(max(0.0, (completed - started).total_seconds()), 3)
            raw_source = getattr(row, "usage_source", "unavailable") or "unavailable"
            usage_source = raw_source if raw_source in valid_sources else "unavailable"
            summaries.append(
                ExtractionRunSummary(
                    run_id=row.run_id,
                    started_at=started,
                    completed_at=completed,
                    model_name=row.model_name,
                    mock_mode=row.mock_mode,
                    total_clusters_available=row.total_clusters_available,
                    clusters_processed=row.clusters_processed,
                    clusters_skipped_cached=row.clusters_skipped_cached,
                    irrelevant_clusters_filtered=row.irrelevant_clusters_filtered,
                    extracted_count=row.extracted_count,
                    failed_count=row.failed_count,
                    verified_count=row.verified_count,
                    needs_review_count=row.needs_review_count,
                    category_counts=json.loads(row.category_counts_json or "{}"),
                    llm_calls=int(getattr(row, "llm_calls", 0) or 0),
                    input_tokens=int(getattr(row, "input_tokens", 0) or 0),
                    output_tokens=int(getattr(row, "output_tokens", 0) or 0),
                    total_tokens=int(getattr(row, "total_tokens", 0) or 0),
                    thoughts_tokens=int(getattr(row, "thoughts_tokens", 0) or 0),
                    cached_tokens=int(getattr(row, "cached_tokens", 0) or 0),
                    estimated_cost_usd=getattr(row, "estimated_cost_usd", None),
                    usage_source=usage_source,  # type: ignore[arg-type]
                    duration_seconds=duration,
                )
            )
        return summaries

    @staticmethod
    def _orm_to_edition(row: EditionORM) -> PersistedEdition:
        edition = EditionDocument.model_validate_json(row.edition_json)
        return PersistedEdition(edition=edition, markdown=row.edition_markdown)

    def next_edition_id(self, edition_date: str) -> str:
        """Compute the next sequential unique edition ID for the given YYYY-MM-DD date."""
        prefix = f"edition-{edition_date}-"
        stmt = select(EditionORM.edition_id).where(EditionORM.edition_id.like(f"{prefix}%"))
        existing_ids = self.session.scalars(stmt).all()
        max_seq = 0
        for eid in existing_ids:
            suffix = eid[len(prefix) :]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
        return f"{prefix}{max_seq + 1:03d}"

    def save_edition(self, edition: EditionDocument, edition_markdown: str) -> PersistedEdition:
        """Persist a validated Phase 3 edition cleanly without overwriting historical editions."""
        existing = self.session.scalar(
            select(EditionORM).where(EditionORM.edition_id == edition.edition_id)
        )
        if existing is not None:
            raise StorageError(f"Duplicate edition_id {edition.edition_id!r} already exists.")

        row = EditionORM(
            edition_id=edition.edition_id,
            edition_date=edition.date,
            title=edition.title,
            generated_at=edition.generated_at,
            edition_json=edition.model_dump_json(),
            edition_markdown=edition_markdown,
            total_stories=edition.total_stories,
            section_counts_json=edition.section_counts.model_dump_json(),
        )
        self.session.add(row)
        self.session.flush()
        return self._orm_to_edition(row)

    def get_latest_edition(self) -> Optional[PersistedEdition]:
        """Return the most recently generated Phase 3 edition, or None if none exist."""
        stmt = (
            select(EditionORM)
            .order_by(EditionORM.generated_at.desc(), EditionORM.id.desc())
            .limit(1)
        )
        row = self.session.scalar(stmt)
        return self._orm_to_edition(row) if row is not None else None

    def get_edition_by_id(self, edition_id: str) -> Optional[PersistedEdition]:
        """Retrieve a specific Phase 3 edition by its edition_id."""
        stmt = select(EditionORM).where(EditionORM.edition_id == edition_id)
        row = self.session.scalar(stmt)
        return self._orm_to_edition(row) if row is not None else None

    def count_editions(self) -> int:
        """Return total number of stored Phase 3 editions."""
        return int(self.session.scalar(select(func.count(EditionORM.id))) or 0)

    def count_articles_by_source(self) -> dict[str, int]:
        """Return total persisted article counts grouped by source_name."""
        stmt = (
            select(ArticleORM.source_name, func.count(ArticleORM.id))
            .group_by(ArticleORM.source_name)
            .order_by(func.count(ArticleORM.id).desc(), ArticleORM.source_name.asc())
        )
        rows = self.session.execute(stmt).all()
        return {str(name): int(cnt) for name, cnt in rows if name}

    def list_editions(self, limit: int = 50) -> list[EditionSummary]:
        """Return persisted edition summaries ordered newest first."""
        stmt = (
            select(EditionORM)
            .order_by(EditionORM.generated_at.desc(), EditionORM.id.desc())
            .limit(limit)
        )
        rows = self.session.scalars(stmt).all()
        summaries: list[EditionSummary] = []
        for row in rows:
            raw_counts = row.section_counts_json or "{}"
            counts = EditionSectionCounts.model_validate_json(raw_counts)
            summaries.append(
                EditionSummary(
                    edition_id=row.edition_id,
                    generated_at=_ensure_utc(row.generated_at) or row.generated_at,
                    date=row.edition_date,
                    title=row.title,
                    total_stories=row.total_stories,
                    section_counts=counts,
                )
            )
        return summaries
