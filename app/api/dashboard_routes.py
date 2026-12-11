"""Dashboard and pipeline control API routes extending Phase 1-3 FastAPI backend."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import sys
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings, get_settings, load_sources_config
from app.core.exceptions import (
    ConfigurationError,
    IngestionAlreadyRunningError,
    LLMConfigurationError,
    LLMRateLimitError,
    LLMUnavailableError,
    ModelNotFoundError,
)
from app.core.logging import get_logger
from app.digest.generator import _infer_talent_company
from app.extraction.extraction_service import _estimate_cost_usd
from app.extraction.gemini_client import GeminiClient
from app.extraction.schemas import (
    CompanySpotlightData,
    ExtractedStoryRecord,
    ExtractionCategory,
    ExtractionRunSummary,
    FundraisingData,
    RankingResult,
    StartupsHiringData,
    TalentLeadershipMovesData,
    VerificationResult,
)
from app.pipeline import run_ingestion_pipeline, run_phase2_pipeline
from app.schemas.article import ArticleRecord
from app.schemas.edition import EditionSummary
from app.schemas.story import IngestionRunSummary, StoryCluster
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository

logger = get_logger(__name__)

dashboard_router = APIRouter()


class GeminiStatusDTO(BaseModel):
    """Non-sensitive Google Gemini API and mock-mode availability details."""

    provider: str
    configured_model: str
    api_key_configured: bool
    service_reachable: bool
    model_available: bool
    mock_mode: bool
    status_state: Literal["gemini_live", "mock", "config_error", "api_error"]
    inference_mode_label: Literal[
        "Gemini Live", "Mock Mode", "API Configuration Error", "Gemini API Error"
    ]
    error_message: Optional[str] = None
    input_cost_per_1m_tokens: Optional[float] = None
    output_cost_per_1m_tokens: Optional[float] = None
    cached_input_cost_per_1m_tokens: Optional[float] = None
    pricing_version: Optional[str] = None


class PlatformMetricsDTO(BaseModel):
    """Real persisted record counters across SQLite tables."""

    articles_count: int = 0
    clusters_count: int = 0
    extractions_count: int = 0
    extracted_stories_count: int = 0
    verified_count: int = 0
    needs_review_count: int = 0
    failed_verification_count: int = 0
    irrelevant_count: int = 0
    editions_count: int = 0


class PipelineActivityDTO(BaseModel):
    """Current background execution lock state."""

    ingestion_running: bool = False
    extraction_running: bool = False


class SystemStatusResponse(BaseModel):
    """Comprehensive non-secret system health and model telemetry payload."""

    app_name: str
    app_version: str
    environment: str
    python_version: str
    fastapi_status: Literal["healthy", "degraded"]
    database_connected: bool
    database_status: Literal["healthy", "unhealthy"]
    database_backend: str
    database_target: str
    metrics: PlatformMetricsDTO
    llm: GeminiStatusDTO
    pipeline_state: PipelineActivityDTO
    checked_at: datetime


class ConfiguredSourceItem(BaseModel):
    """Public metadata for a configured news source (never includes secrets)."""

    name: str
    url: str
    type: Literal["rss", "atom", "html"]
    enabled: bool
    timeout: Optional[float] = None
    max_items: int
    category: Optional[str] = None


class SourcesListResponse(BaseModel):
    """Configured news sources from config/sources.yaml."""

    total_sources: int
    enabled_sources: int
    rss_atom_sources: int
    html_sources: int
    sources: list[ConfiguredSourceItem] = Field(default_factory=list)


class ArticlesListResponse(BaseModel):
    """Persisted articles, source breakdown, and recent ingestion runs."""

    total_articles: int
    total_clusters: int
    source_counts: dict[str, int] = Field(default_factory=dict)
    articles: list[ArticleRecord] = Field(default_factory=list)
    latest_ingestion_run: Optional[IngestionRunSummary] = None
    recent_runs: list[IngestionRunSummary] = Field(default_factory=list)


class IngestionRunResponse(BaseModel):
    """Response returned by POST /ingestion/run."""

    status: str = "success"
    message: str
    run: IngestionRunSummary


VerificationBadge = Literal["verified", "needs_review", "failed", "irrelevant"]


class ExtractionDashboardItem(BaseModel):
    """Hydrated Phase 2 extraction + verification item for AI Analysis and Fact Verification UI."""

    story_cluster_id: str
    headline: str
    source_names: list[str] = Field(default_factory=list)
    article_count: int = 1
    status: Literal["extracted", "irrelevant", "failed"]
    category: ExtractionCategory
    company: Optional[str] = None
    extracted_data: Optional[dict[str, Any]] = None
    source_urls: list[str] = Field(default_factory=list)
    confidence: float
    needs_review: bool
    verification_badge: VerificationBadge
    eligible_for_digest: bool
    review_reasons: list[str] = Field(default_factory=list)
    extraction_model: str
    is_mock_result: bool
    extraction_timestamp: datetime
    published_at: Optional[datetime] = None
    verification: Optional[VerificationResult] = None
    ranking: Optional[RankingResult] = None


class ExtractionsListResponse(BaseModel):
    """Response payload for GET /extractions."""

    total_extractions: int
    extracted_count: int
    verified_count: int
    needs_review_count: int
    failed_count: int
    irrelevant_count: int
    verification_rate: Optional[float] = None
    category_counts: dict[str, int] = Field(default_factory=dict)
    model_name: str
    mock_mode: bool
    llm_provider: str
    api_key_configured: bool
    pricing_version: Optional[str] = None
    latest_run: Optional[ExtractionRunSummary] = None
    recent_runs: list[ExtractionRunSummary] = Field(default_factory=list)
    items: list[ExtractionDashboardItem] = Field(default_factory=list)


class ExtractionRunRequest(BaseModel):
    """Optional parameters for POST /extraction/run."""

    model_config = ConfigDict(extra="forbid")

    force_reprocess: bool = False
    mock_mode: Optional[bool] = None
    limit: Optional[int] = Field(default=None, ge=1, le=500)


class ExtractionRunResponse(BaseModel):
    """Response returned by POST /extraction/run."""

    status: str = "success"
    message: str
    run: ExtractionRunSummary


class EditionsListResponse(BaseModel):
    """Historical generated editions summary list."""

    total_editions: int
    editions: list[EditionSummary] = Field(default_factory=list)


def _get_settings(request: Request) -> Settings:
    settings: Optional[Settings] = getattr(request.app.state, "settings", None)
    return settings or get_settings()


def _get_db_manager(request: Request) -> Optional[DatabaseManager]:
    return getattr(request.app.state, "db_manager", None)


def _require_connected_db(request: Request) -> DatabaseManager:
    db_manager = _get_db_manager(request)
    if db_manager is None or not db_manager.check_connection():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database connection is unavailable.",
        )
    return db_manager


def _sanitize_database_target(database_url: str) -> tuple[str, str]:
    """Return (backend_name, sanitized_target_path) without credentials or local home paths."""
    if database_url.startswith("sqlite:///"):
        raw = database_url[len("sqlite:///") :] or ":memory:"
        if raw.startswith("./"):
            return "sqlite", raw[2:]
        if raw == ":memory:" or raw.startswith("file::memory:"):
            return "sqlite", ":memory:"
        # Expose only the relative data/filename segment so personal home directories never leak
        normalized = raw.replace("\\", "/")
        parts = [p for p in normalized.split("/") if p]
        if len(parts) >= 2 and parts[-2] == "data":
            return "sqlite", f"data/{parts[-1]}"
        return "sqlite", parts[-1] if parts else "sqlite.db"
    parsed = urlparse(database_url)
    backend = parsed.scheme.split("+")[0] if parsed.scheme else "unknown"
    host_part = parsed.hostname or ""
    if parsed.port:
        host_part = f"{host_part}:{parsed.port}"
    sanitized = f"{backend}://{host_part}{parsed.path}" if host_part else f"{backend}://{parsed.path}"
    return backend, sanitized


def _classify_extraction_badge(record: ExtractedStoryRecord) -> tuple[VerificationBadge, bool]:
    """Map Phase 2 verification output cleanly into verified / needs_review / failed / irrelevant."""
    if record.category == ExtractionCategory.IRRELEVANT or record.status == "irrelevant":
        return "irrelevant", False
    if record.status == "failed" or record.verification is None or not record.verification.verified:
        return "failed", False
    if record.needs_review:
        return "needs_review", True
    return "verified", True


def _resolve_company_name(
    record: ExtractedStoryRecord,
    cluster: Optional[StoryCluster],
) -> Optional[str]:
    data = record.extracted_data
    if isinstance(data, (FundraisingData, StartupsHiringData, CompanySpotlightData)):
        return data.company
    if isinstance(data, TalentLeadershipMovesData):
        return _infer_talent_company(data, cluster)
    return None


@dashboard_router.get("/system/status", response_model=SystemStatusResponse, tags=["System"])
async def get_system_status(
    request: Request,
    check_llm: bool = Query(default=True, description="Whether to probe Gemini model availability in live mode"),
) -> SystemStatusResponse:
    """Return live status across FastAPI, SQLite, Google Gemini API, and pipeline counts."""
    settings = _get_settings(request)
    db_manager = _get_db_manager(request)
    db_connected = bool(db_manager is not None and db_manager.check_connection())
    db_backend, db_target = _sanitize_database_target(settings.DATABASE_URL)

    metrics = PlatformMetricsDTO()
    if db_connected and db_manager is not None:
        with db_manager.session_scope() as session:
            repo = NewsRepository(session)
            all_extractions = repo.list_extractions(limit=1000)
            verified_cnt = 0
            needs_review_cnt = 0
            failed_cnt = 0
            irrelevant_cnt = 0
            extracted_stories_cnt = 0
            for rec in all_extractions:
                badge, _ = _classify_extraction_badge(rec)
                if badge == "irrelevant":
                    irrelevant_cnt += 1
                else:
                    extracted_stories_cnt += 1
                    if badge == "verified":
                        verified_cnt += 1
                    elif badge == "needs_review":
                        needs_review_cnt += 1
                    else:
                        failed_cnt += 1

            metrics = PlatformMetricsDTO(
                articles_count=repo.count_articles(),
                clusters_count=repo.count_clusters(),
                extractions_count=len(all_extractions),
                extracted_stories_count=extracted_stories_cnt,
                verified_count=verified_cnt,
                needs_review_count=needs_review_cnt,
                failed_verification_count=failed_cnt,
                irrelevant_count=irrelevant_cnt,
                editions_count=repo.count_editions(),
            )

    pricing_kwargs = {
        "input_cost_per_1m_tokens": settings.GEMINI_INPUT_COST_PER_1M_TOKENS,
        "output_cost_per_1m_tokens": settings.GEMINI_OUTPUT_COST_PER_1M_TOKENS,
        "cached_input_cost_per_1m_tokens": settings.GEMINI_CACHED_INPUT_COST_PER_1M_TOKENS,
        "pricing_version": settings.GEMINI_PRICING_VERSION,
    }
    if settings.is_mock_mode:
        llm_dto = GeminiStatusDTO(
            provider=settings.LLM_PROVIDER,
            configured_model=settings.GEMINI_MODEL,
            api_key_configured=settings.has_gemini_api_key,
            service_reachable=False,
            model_available=False,
            mock_mode=True,
            status_state="mock",
            inference_mode_label="Mock Mode",
            error_message=None,
            **pricing_kwargs,
        )
    elif check_llm:
        client = GeminiClient(
            api_key=settings.get_gemini_api_key_value(),
            model=settings.GEMINI_MODEL,
            timeout=min(settings.GEMINI_TIMEOUT, 15.0),
            max_retries=1,
            backoff_seconds=0.0,
        )
        try:
            probe = await client.check_model_available()
        finally:
            await client.aclose()
        label_map = {
            "gemini_live": "Gemini Live",
            "config_error": "API Configuration Error",
            "api_error": "Gemini API Error",
        }
        llm_dto = GeminiStatusDTO(
            provider="gemini",
            configured_model=probe.configured_model,
            api_key_configured=probe.api_key_configured,
            service_reachable=probe.service_reachable,
            model_available=probe.model_available,
            mock_mode=False,
            status_state=probe.status_state,
            inference_mode_label=label_map[probe.status_state],  # type: ignore[arg-type]
            error_message=probe.error_message,
            **pricing_kwargs,
        )
    else:
        has_key = settings.has_gemini_api_key
        llm_dto = GeminiStatusDTO(
            provider="gemini",
            configured_model=settings.GEMINI_MODEL,
            api_key_configured=has_key,
            service_reachable=False,
            model_available=False,
            mock_mode=False,
            status_state="config_error" if not has_key else "api_error",
            inference_mode_label="API Configuration Error" if not has_key else "Gemini API Error",
            error_message=(
                "GEMINI_API_KEY is missing or empty."
                if not has_key
                else "Gemini API probe skipped."
            ),
            **pricing_kwargs,
        )

    ingestion_lock: Optional[asyncio.Lock] = getattr(request.app.state, "ingestion_lock", None)
    extraction_lock: Optional[asyncio.Lock] = getattr(request.app.state, "extraction_lock", None)

    return SystemStatusResponse(
        app_name=settings.APP_NAME,
        app_version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        python_version=sys.version.split()[0],
        fastapi_status="healthy" if db_connected else "degraded",
        database_connected=db_connected,
        database_status="healthy" if db_connected else "unhealthy",
        database_backend=db_backend,
        database_target=db_target,
        metrics=metrics,
        llm=llm_dto,
        pipeline_state=PipelineActivityDTO(
            ingestion_running=bool(ingestion_lock and ingestion_lock.locked()),
            extraction_running=bool(extraction_lock and extraction_lock.locked()),
        ),
        checked_at=datetime.now(timezone.utc),
    )


@dashboard_router.get("/sources", response_model=SourcesListResponse, tags=["Ingestion"])
def list_configured_sources(request: Request) -> SourcesListResponse:
    """Return configured RSS, Atom, and HTML news sources from sources.yaml."""
    settings = _get_settings(request)
    try:
        sources = load_sources_config(settings.SOURCES_CONFIG_PATH)
    except ConfigurationError as exc:
        logger.error("Failed to load sources config: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load configured news sources.",
        ) from exc

    items = [
        ConfiguredSourceItem(
            name=src.name,
            url=src.url,
            type=src.type,
            enabled=src.enabled,
            timeout=src.timeout,
            max_items=src.max_items,
            category=src.category,
        )
        for src in sources
    ]
    return SourcesListResponse(
        total_sources=len(items),
        enabled_sources=sum(1 for s in items if s.enabled),
        rss_atom_sources=sum(1 for s in items if s.type in {"rss", "atom"}),
        html_sources=sum(1 for s in items if s.type == "html"),
        sources=items,
    )


@dashboard_router.get("/articles", response_model=ArticlesListResponse, tags=["Ingestion"])
def list_persisted_articles(
    request: Request,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> ArticlesListResponse:
    """Return persisted articles, source distribution counts, and recent ingestion runs."""
    db_manager = _require_connected_db(request)
    with db_manager.session_scope() as session:
        repo = NewsRepository(session)
        total_articles = repo.count_articles()
        total_clusters = repo.count_clusters()
        source_counts = repo.count_articles_by_source()
        articles = repo.list_articles(limit=limit, offset=offset)
        runs = repo.list_runs(limit=10)

    return ArticlesListResponse(
        total_articles=total_articles,
        total_clusters=total_clusters,
        source_counts=source_counts,
        articles=articles,
        latest_ingestion_run=runs[0] if runs else None,
        recent_runs=runs,
    )


async def execute_guarded_manual_ingestion(request: Request) -> IngestionRunResponse:
    """Shared guarded manual ingestion helper used by both /ingestion/run and /scheduler/run-now."""
    from app.scheduler.ingestion_scheduler import IngestionSchedulerService

    settings = _get_settings(request)
    db_manager = _require_connected_db(request)

    lock: Optional[asyncio.Lock] = getattr(request.app.state, "ingestion_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.ingestion_lock = lock

    scheduler: Optional[IngestionSchedulerService] = getattr(
        request.app.state, "ingestion_scheduler", None
    )
    if scheduler is None:
        scheduler = IngestionSchedulerService(
            settings=settings,
            db_manager=db_manager,
            lock=lock,
            pipeline_runner=run_ingestion_pipeline,
        )
        request.app.state.ingestion_scheduler = scheduler

    try:
        summary = await scheduler.execute_ingestion(
            "manual",
            pipeline_runner=run_ingestion_pipeline,
        )
        assert summary is not None
    except IngestionAlreadyRunningError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except ConfigurationError as exc:
        logger.error("Ingestion configuration error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="News sources configuration is invalid.",
        ) from exc
    except Exception as exc:
        logger.exception("Ingestion run failed via API: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="News ingestion failed. Check application logs for details.",
        ) from exc

    return IngestionRunResponse(
        status="success",
        message=(
            f"Ingested {summary.valid_articles} valid articles across "
            f"{summary.sources_succeeded}/{summary.sources_enabled} sources."
        ),
        run=summary,
    )


@dashboard_router.post(
    "/ingestion/run",
    response_model=IngestionRunResponse,
    tags=["Ingestion"],
)
async def trigger_ingestion_run(request: Request) -> IngestionRunResponse:
    """Trigger the Phase 1 multi-source ingestion and clustering pipeline safely."""
    return await execute_guarded_manual_ingestion(request)


@dashboard_router.get("/extractions", response_model=ExtractionsListResponse, tags=["Extraction"])
def list_story_extractions(
    request: Request,
    category: Optional[ExtractionCategory] = Query(default=None),
    review_status: Optional[VerificationBadge] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> ExtractionsListResponse:
    """Return persisted Phase 2 extractions, fact-verification telemetry, and run history."""
    settings = _get_settings(request)
    db_manager = _require_connected_db(request)

    with db_manager.session_scope() as session:
        repo = NewsRepository(session)
        all_records = repo.list_extractions(limit=1000)
        clusters = repo.list_clusters(limit=1000)
        runs = repo.list_extraction_runs(limit=10)

    clusters_by_id = {c.cluster_id: c for c in clusters}

    extracted_count = 0
    verified_count = 0
    needs_review_count = 0
    failed_count = 0
    irrelevant_count = 0
    category_counts: dict[str, int] = {
        ExtractionCategory.FUNDRAISING.value: 0,
        ExtractionCategory.TALENT_LEADERSHIP_MOVES.value: 0,
        ExtractionCategory.STARTUPS_HIRING.value: 0,
        ExtractionCategory.COMPANY_SPOTLIGHT.value: 0,
    }

    hydrated_items: list[ExtractionDashboardItem] = []
    for rec in all_records:
        badge, eligible = _classify_extraction_badge(rec)
        if badge == "irrelevant":
            irrelevant_count += 1
        else:
            extracted_count += 1
            if rec.category.value in category_counts and rec.status == "extracted":
                category_counts[rec.category.value] += 1
            if badge == "verified":
                verified_count += 1
            elif badge == "needs_review":
                needs_review_count += 1
            else:
                failed_count += 1

        if category is not None and rec.category != category:
            continue
        if review_status is not None and badge != review_status:
            continue

        cluster = clusters_by_id.get(rec.story_cluster_id)
        headline = cluster.representative_title if cluster else rec.story_cluster_id
        source_names = list(cluster.source_names) if cluster else []
        article_count = cluster.article_count if cluster else 1
        company_name = _resolve_company_name(rec, cluster)
        extracted_dict = (
            rec.extracted_data.model_dump(mode="json") if rec.extracted_data is not None else None
        )

        hydrated_items.append(
            ExtractionDashboardItem(
                story_cluster_id=rec.story_cluster_id,
                headline=headline,
                source_names=source_names,
                article_count=article_count,
                status=rec.status,
                category=rec.category,
                company=company_name,
                extracted_data=extracted_dict,
                source_urls=list(rec.source_urls),
                confidence=rec.confidence,
                needs_review=rec.needs_review,
                verification_badge=badge,
                eligible_for_digest=eligible,
                review_reasons=list(rec.review_reasons),
                extraction_model=rec.extraction_model,
                is_mock_result=rec.extraction_model.startswith("mock:"),
                extraction_timestamp=rec.extraction_timestamp,
                published_at=rec.published_at,
                verification=rec.verification,
                ranking=rec.ranking,
            )
        )

    valid_editorial_total = verified_count + needs_review_count + failed_count
    verification_rate = (
        round((verified_count / valid_editorial_total) * 100.0, 1)
        if valid_editorial_total > 0
        else None
    )

    paged_items = hydrated_items[offset : offset + limit]

    enriched_runs: list[ExtractionRunSummary] = []
    for run in runs:
        if (
            run.estimated_cost_usd is None
            and run.usage_source in {"api_metadata", "estimated"}
            and settings.GEMINI_INPUT_COST_PER_1M_TOKENS is not None
            and settings.GEMINI_OUTPUT_COST_PER_1M_TOKENS is not None
        ):
            computed_cost = _estimate_cost_usd(
                input_tokens=run.input_tokens,
                output_tokens=run.output_tokens,
                thoughts_tokens=run.thoughts_tokens,
                cached_tokens=run.cached_tokens,
                usage_source=run.usage_source,
                input_cost_per_1m=settings.GEMINI_INPUT_COST_PER_1M_TOKENS,
                output_cost_per_1m=settings.GEMINI_OUTPUT_COST_PER_1M_TOKENS,
                cached_input_cost_per_1m=settings.GEMINI_CACHED_INPUT_COST_PER_1M_TOKENS,
            )
            run = run.model_copy(update={"estimated_cost_usd": computed_cost})
        enriched_runs.append(run)

    return ExtractionsListResponse(
        total_extractions=len(all_records),
        extracted_count=extracted_count,
        verified_count=verified_count,
        needs_review_count=needs_review_count,
        failed_count=failed_count,
        irrelevant_count=irrelevant_count,
        verification_rate=verification_rate,
        category_counts=category_counts,
        model_name=settings.GEMINI_MODEL,
        mock_mode=settings.is_mock_mode,
        llm_provider=settings.LLM_PROVIDER,
        api_key_configured=settings.has_gemini_api_key,
        pricing_version=settings.GEMINI_PRICING_VERSION,
        latest_run=enriched_runs[0] if enriched_runs else None,
        recent_runs=enriched_runs,
        items=paged_items,
    )


@dashboard_router.post(
    "/extraction/run",
    response_model=ExtractionRunResponse,
    tags=["Extraction"],
)
async def trigger_extraction_run(
    request: Request,
    payload: Optional[ExtractionRunRequest] = None,
) -> ExtractionRunResponse:
    """Trigger Phase 2 extraction, fact verification, and ranking using existing service."""
    settings = _get_settings(request)
    db_manager = _require_connected_db(request)
    req = payload or ExtractionRunRequest()

    lock: Optional[asyncio.Lock] = getattr(request.app.state, "extraction_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.extraction_lock = lock

    if lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An extraction run is already in progress. Please wait for completion.",
        )

    async with lock:
        try:
            summary, _ = await run_phase2_pipeline(
                settings=settings,
                db_manager=db_manager,
                mock_mode=req.mock_mode,
                force_reprocess=req.force_reprocess,
                limit=req.limit,
            )
        except LLMConfigurationError as exc:
            logger.warning("Gemini API configuration error during /extraction/run: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"API Configuration Error: {exc}",
            ) from exc
        except LLMRateLimitError as exc:
            logger.warning("Gemini API rate limit hit during /extraction/run: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(exc),
            ) from exc
        except (LLMUnavailableError, ModelNotFoundError) as exc:
            logger.warning("Gemini API unavailable during /extraction/run: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Gemini API service unavailable: {exc}",
            ) from exc
        except Exception as exc:
            logger.exception("Extraction run failed via API: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Story extraction failed. Check application logs for details.",
            ) from exc

    return ExtractionRunResponse(
        status="success",
        message=(
            f"Processed {summary.clusters_processed} clusters: "
            f"{summary.extracted_count} extracted, {summary.verified_count} verified."
        ),
        run=summary,
    )


@dashboard_router.get("/editions", response_model=EditionsListResponse, tags=["Editions"])
def list_stored_editions(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> EditionsListResponse:
    """List historical generated editions ordered newest first."""
    db_manager = _require_connected_db(request)
    with db_manager.session_scope() as session:
        repo = NewsRepository(session)
        editions = repo.list_editions(limit=limit)
        total = repo.count_editions()
    return EditionsListResponse(total_editions=total, editions=editions)
