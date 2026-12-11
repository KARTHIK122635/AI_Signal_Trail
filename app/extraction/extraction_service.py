"""Phase 2 extraction service coordinating relevance filtering, Gemini API extraction, verification, and ranking."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import re
from typing import Any, Awaitable, Callable, Optional
import uuid

from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    ExtractionError,
    LLMConfigurationError,
    LLMResponseError,
    LLMUnavailableError,
    ModelNotFoundError,
)
from app.core.logging import get_logger
from app.extraction.gemini_client import GeminiClient, GeminiUsageMetadata
from app.extraction.prompts import (
    EXTRACTION_JSON_SCHEMA,
    EXTRACTION_SYSTEM_PROMPT,
    build_extraction_user_prompt,
)
from app.extraction.relevance_filter import evaluate_cluster_relevance
from app.extraction.schemas import (
    ExtractedStoryRecord,
    ExtractionCategory,
    ExtractionRunSummary,
    RawLLMExtractionPayload,
    UsageSource,
    VerificationResult,
    compute_cluster_content_hash,
)
from app.ranking.ranker import rank_extractions, resolve_cluster_published_at
from app.schemas.story import StoryCluster
from app.storage.repository import NewsRepository
from app.verification.fact_verifier import FactVerifier

logger = get_logger(__name__)

MockResponder = Callable[[StoryCluster, str, str], Awaitable[dict[str, Any]] | dict[str, Any]]


def _collect_complete_cluster_urls(cluster: StoryCluster) -> list[str]:
    """Return the complete ordered source URL list from the Phase 1 StoryCluster."""
    urls: list[str] = []
    seen: set[str] = set()
    for url in [*cluster.source_urls, *(article.url for article in cluster.articles)]:
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _deterministic_mock_payload(cluster: StoryCluster) -> dict[str, Any]:
    """Produce a deterministic, strictly text-grounded mock JSON payload when LLM_MOCK_MODE=true.

    Used strictly for offline mock testing; outputs are tagged with 'mock:' model prefix.
    """
    title = cluster.representative_title
    text = cluster.representative_clean_text
    combined = f"{title}\n{text}"

    # 1. Fundraising detection
    fund_match = re.search(
        r"^([A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,2})\s+"
        r"(?:raises?|raised|secures?|secured|closes?|closed|announces?)\b",
        title,
    )
    if re.search(r"\b(?:raises?|raised|secures?|secured|series\s+[a-z0-9]+|seed\s+(?:funding|round)|funding)\b", combined, re.I):
        company = fund_match.group(1) if fund_match else title.split()[0]
        round_m = re.search(r"\b(Series\s+[A-Z0-9]+|Pre-Seed|Seed|Angel|IPO)\b", combined, re.I)
        amt_m = re.search(r"(\$\s*\d+(?:\.\d+)?\s*(?:million|billion|thousand|[MBK]))\b", combined, re.I)
        inv_m = re.findall(r"led\s+by\s+([A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*){0,2})", combined)
        return {
            "category": "FUNDRAISING",
            "confidence": 0.90,
            "reasoning": "Mock extraction from explicit funding signals in cluster text.",
            "extracted_data": {
                "company": company,
                "round": round_m.group(1) if round_m else None,
                "amount": amt_m.group(1) if amt_m else None,
                "investors": inv_m,
                "summary": title,
            },
        }

    # 2. Talent / Leadership Move detection
    hire_m = re.search(
        r"^([A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,2})\s+"
        r"(?:hires?|hired|appoints?|appointed|names?|named)\s+"
        r"((?:Dr\.\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\s+"
        r"(?:as\s+)?(.+?)(?:\.|$)",
        title,
    )
    if hire_m:
        company, person, role = hire_m.group(1), hire_m.group(2), hire_m.group(3)
        return {
            "category": "TALENT_LEADERSHIP_MOVES",
            "confidence": 0.88,
            "reasoning": "Mock extraction from leadership appointment headline.",
            "extracted_data": {
                "person": person,
                "previous_role": None,
                "new_role": f"{role} at {company}",
                "summary": title,
            },
        }

    # 3. Startups Hiring detection
    roles_m = re.findall(
        r"\b([A-Za-z]+(?:\s+[A-Za-z]+)?\s+(?:Engineer|Engineers|Developer|Scientist|Designer))\b",
        combined,
    )
    if re.search(r"\b(?:hiring|recruiting|open\s+roles?|engineering\s+roles?)\b", combined, re.I):
        comp_m = re.match(r"^([A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,2})", title)
        stage_m = re.search(r"\b(Series\s+[A-Z0-9]+|Seed|Pre-Seed)\b", combined, re.I)
        return {
            "category": "STARTUPS_HIRING",
            "confidence": 0.85,
            "reasoning": "Mock extraction from startup hiring signals.",
            "extracted_data": {
                "company": comp_m.group(1) if comp_m else title.split()[0],
                "stage": stage_m.group(1) if stage_m else None,
                "notable_roles": roles_m[:5] or ["Software Engineer"],
                "apply_or_source_url": cluster.source_urls[0],
            },
        }

    # 4. Company Spotlight fallback for rich tech/company stories
    comp_m = re.match(r"^([A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,2})", title)
    first_sentence = text.split(".")[0].strip() if text else title
    return {
        "category": "COMPANY_SPOTLIGHT",
        "confidence": 0.80 if cluster.article_count >= 2 or len(text.split()) >= 35 else 0.60,
        "reasoning": "Mock extraction for substantive technology company coverage.",
        "extracted_data": {
            "company": comp_m.group(1) if comp_m else title.split()[0],
            "what_they_do": first_sentence,
            "why_it_matters": title,
        },
    }


def _estimate_cost_usd(
    *,
    input_tokens: int,
    output_tokens: int,
    thoughts_tokens: int = 0,
    cached_tokens: int = 0,
    usage_source: UsageSource,
    input_cost_per_1m: Optional[float],
    output_cost_per_1m: Optional[float],
    cached_input_cost_per_1m: Optional[float] = None,
) -> Optional[float]:
    """Calculate USD cost strictly from configured rates and billable token categories.

    Per official Google Gemini API pricing documentation:
    - Thinking tokens (thoughts_token_count) are billed at the output token rate.
    - When cached_input_cost_per_1m is configured, cached_content_token_count
      (a subset of prompt_token_count) is billed at cached_input_cost_per_1m and
      remaining non-cached prompt tokens at input_cost_per_1m.
    """
    if usage_source == "unavailable":
        return None
    if input_cost_per_1m is None or output_cost_per_1m is None:
        return None

    safe_input = max(0, int(input_tokens))
    safe_cached = min(safe_input, max(0, int(cached_tokens)))
    billable_output = max(0, int(output_tokens)) + max(0, int(thoughts_tokens))

    if cached_input_cost_per_1m is not None and safe_cached > 0:
        non_cached_input = safe_input - safe_cached
        input_cost = (
            (non_cached_input / 1_000_000.0) * float(input_cost_per_1m)
            + (safe_cached / 1_000_000.0) * float(cached_input_cost_per_1m)
        )
    else:
        input_cost = (safe_input / 1_000_000.0) * float(input_cost_per_1m)

    output_cost = (billable_output / 1_000_000.0) * float(output_cost_per_1m)
    return round(max(0.0, input_cost + output_cost), 8)


def _aggregate_run_usage(
    usages: list[GeminiUsageMetadata],
    *,
    mock_mode: bool,
    settings: Settings,
) -> dict[str, Any]:
    """Aggregate token counts, usage provenance, and configurable cost across one extraction run."""
    if mock_mode:
        est_cost = _estimate_cost_usd(
            input_tokens=0,
            output_tokens=0,
            usage_source="mock_zero",
            input_cost_per_1m=settings.GEMINI_INPUT_COST_PER_1M_TOKENS,
            output_cost_per_1m=settings.GEMINI_OUTPUT_COST_PER_1M_TOKENS,
        )
        return {
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "thoughts_tokens": 0,
            "cached_tokens": 0,
            "usage_source": "mock_zero",
            "estimated_cost_usd": est_cost,
        }

    if not usages:
        return {
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "thoughts_tokens": 0,
            "cached_tokens": 0,
            "usage_source": "unavailable",
            "estimated_cost_usd": None,
        }

    input_tokens = sum(u.prompt_token_count or 0 for u in usages)
    output_tokens = sum(u.candidates_token_count or 0 for u in usages)
    thoughts_tokens = sum(u.thoughts_token_count or 0 for u in usages)
    cached_tokens = sum(u.cached_content_token_count or 0 for u in usages)
    total_tokens = sum(
        u.total_token_count
        if u.total_token_count is not None
        else ((u.prompt_token_count or 0) + (u.candidates_token_count or 0) + (u.thoughts_token_count or 0))
        for u in usages
    )

    sources = {u.usage_source for u in usages}
    if sources == {"api_metadata"}:
        resolved_source: UsageSource = "api_metadata"
    elif "estimated" in sources:
        resolved_source = "estimated"
    else:
        resolved_source = "unavailable"

    est_cost = _estimate_cost_usd(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thoughts_tokens=thoughts_tokens,
        cached_tokens=cached_tokens,
        usage_source=resolved_source,
        input_cost_per_1m=settings.GEMINI_INPUT_COST_PER_1M_TOKENS,
        output_cost_per_1m=settings.GEMINI_OUTPUT_COST_PER_1M_TOKENS,
        cached_input_cost_per_1m=settings.GEMINI_CACHED_INPUT_COST_PER_1M_TOKENS,
    )
    return {
        "llm_calls": len(usages),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "thoughts_tokens": thoughts_tokens,
        "cached_tokens": cached_tokens,
        "usage_source": resolved_source,
        "estimated_cost_usd": est_cost,
    }


class ExtractionService:
    """Orchestrates Phase 2 extraction, verification, review flagging, ranking, and persistence."""

    def __init__(
        self,
        *,
        settings: Optional[Settings] = None,
        gemini_client: Optional[GeminiClient] = None,
        verifier: Optional[FactVerifier] = None,
        mock_mode: Optional[bool] = None,
        mock_responder: Optional[MockResponder] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.mock_mode = self.settings.is_mock_mode if mock_mode is None else mock_mode
        self.mock_responder = mock_responder
        self.gemini_client = gemini_client
        self.verifier = verifier or FactVerifier(
            low_confidence_threshold=self.settings.EXTRACTION_LOW_CONFIDENCE_THRESHOLD
        )

    async def _call_model(
        self,
        cluster: StoryCluster,
        client: Optional[GeminiClient],
    ) -> tuple[dict[str, Any], str, str, Optional[GeminiUsageMetadata]]:
        """Execute either deterministic mock responder or live Google Gemini extraction.

        Returns (parsed_json_dict, raw_response_str, model_label, usage_metadata).
        """
        user_prompt = build_extraction_user_prompt(cluster)

        if self.mock_mode:
            if self.mock_responder is not None:
                res = self.mock_responder(cluster, EXTRACTION_SYSTEM_PROMPT, user_prompt)
                if hasattr(res, "__await__"):
                    parsed = await res  # type: ignore[misc]
                else:
                    parsed = res  # type: ignore[assignment]
            else:
                parsed = _deterministic_mock_payload(cluster)
            if not isinstance(parsed, dict):
                raise LLMResponseError("Mock responder did not return a JSON object")
            return parsed, json.dumps(parsed), f"mock:{self.settings.GEMINI_MODEL}", None

        if client is None:
            raise LLMConfigurationError("GeminiClient is not initialized for live extraction.")

        result = await client.chat_json(
            EXTRACTION_SYSTEM_PROMPT,
            user_prompt,
            json_schema=EXTRACTION_JSON_SCHEMA,
            model=self.settings.GEMINI_MODEL,
        )
        return result.parsed_json, result.raw_content, result.model, result.usage

    async def process_cluster(
        self,
        cluster: StoryCluster,
        *,
        client: Optional[GeminiClient] = None,
    ) -> ExtractedStoryRecord:
        """Filter, extract, validate, preserve exact source URLs, and verify one StoryCluster."""
        record, _ = await self._process_cluster_with_usage(cluster, client=client)
        return record

    async def _process_cluster_with_usage(
        self,
        cluster: StoryCluster,
        *,
        client: Optional[GeminiClient] = None,
    ) -> tuple[ExtractedStoryRecord, Optional[GeminiUsageMetadata]]:
        """Process one StoryCluster and return both the record and optional LLM usage telemetry."""
        now = datetime.now(timezone.utc)
        cluster_hash = compute_cluster_content_hash(cluster)
        published_at = resolve_cluster_published_at(cluster)
        exact_source_urls = _collect_complete_cluster_urls(cluster)
        model_label = (
            f"mock:{self.settings.GEMINI_MODEL}"
            if self.mock_mode
            else self.settings.GEMINI_MODEL
        )

        # Step 1: Deterministic off-topic relevance filtering
        relevance = evaluate_cluster_relevance(cluster)
        if not relevance.is_relevant:
            logger.info(
                "Cluster %s filtered as irrelevant: %s",
                cluster.cluster_id,
                relevance.reason,
            )
            return (
                ExtractedStoryRecord(
                    story_cluster_id=cluster.cluster_id,
                    status="irrelevant",
                    category=ExtractionCategory.IRRELEVANT,
                    extracted_data=None,
                    source_urls=exact_source_urls,
                    confidence=1.0,
                    needs_review=False,
                    review_reasons=[relevance.reason],
                    extraction_model=model_label,
                    extraction_timestamp=now,
                    published_at=published_at,
                    verification=VerificationResult(
                        verified=True,
                        needs_review=False,
                        review_reasons=[relevance.reason],
                        checked_claims={"source_urls": True, "relevance": False},
                    ),
                    cluster_content_hash=cluster_hash,
                ),
                None,
            )

        # Step 2: Call Gemini API (or mock responder)
        raw_response_text: Optional[str] = None
        cluster_usage: Optional[GeminiUsageMetadata] = None
        try:
            raw_payload_dict, raw_response_text, actual_model, cluster_usage = await self._call_model(
                cluster, client
            )
        except (LLMConfigurationError, LLMUnavailableError, ModelNotFoundError):
            raise
        except (ExtractionError, Exception) as exc:
            logger.error("Model extraction failed for cluster %s: %s", cluster.cluster_id, exc)
            return (
                ExtractedStoryRecord(
                    story_cluster_id=cluster.cluster_id,
                    status="failed",
                    category=ExtractionCategory.IRRELEVANT,
                    extracted_data=None,
                    source_urls=exact_source_urls,
                    confidence=0.0,
                    needs_review=True,
                    review_reasons=[f"Extraction failed: {exc}"],
                    extraction_model=model_label,
                    extraction_timestamp=now,
                    published_at=published_at,
                    verification=VerificationResult(
                        verified=False,
                        unsupported_facts=[f"Extraction error: {exc}"],
                        needs_review=True,
                        review_reasons=[f"Extraction failed: {exc}"],
                        checked_claims={"source_urls": bool(exact_source_urls)},
                    ),
                    cluster_content_hash=cluster_hash,
                    raw_model_response=raw_response_text,
                    error_message=str(exc),
                ),
                cluster_usage,
            )

        # Step 3: Strict Pydantic validation (never accept invalid JSON/categories or model-invented URLs)
        try:
            # Strip any unsolicited source_urls if model attempted to emit/alter/omit them
            if "source_urls" in raw_payload_dict:
                model_urls = raw_payload_dict.get("source_urls")
                if model_urls != exact_source_urls:
                    logger.warning(
                        "Model emitted unsolicited or mismatched source_urls for cluster %s (%r); enforcing complete Phase 1 URLs.",
                        cluster.cluster_id,
                        model_urls,
                    )
            sanitized_dict = {
                k: v for k, v in raw_payload_dict.items() if k != "source_urls"
            }
            parsed_payload = RawLLMExtractionPayload.model_validate(sanitized_dict)
            typed_data = parsed_payload.validate_typed_data()
        except (ValidationError, ValueError) as exc:
            logger.warning(
                "Schema validation failed for cluster %s: %s",
                cluster.cluster_id,
                exc,
            )
            return (
                ExtractedStoryRecord(
                    story_cluster_id=cluster.cluster_id,
                    status="failed",
                    category=ExtractionCategory.IRRELEVANT,
                    extracted_data=None,
                    source_urls=exact_source_urls,
                    confidence=0.0,
                    needs_review=True,
                    review_reasons=[f"Schema validation failed: {exc}"],
                    extraction_model=actual_model,
                    extraction_timestamp=now,
                    published_at=published_at,
                    verification=VerificationResult(
                        verified=False,
                        unsupported_facts=[f"Invalid schema output: {exc}"],
                        needs_review=True,
                        review_reasons=[f"Schema validation failed: {exc}"],
                        checked_claims={"source_urls": bool(exact_source_urls), "schema": False},
                    ),
                    cluster_content_hash=cluster_hash,
                    raw_model_response=raw_response_text,
                    error_message=str(exc),
                ),
                cluster_usage,
            )

        if parsed_payload.category == ExtractionCategory.IRRELEVANT or typed_data is None:
            reason = parsed_payload.reasoning or "Classified as IRRELEVANT by model"
            return (
                ExtractedStoryRecord(
                    story_cluster_id=cluster.cluster_id,
                    status="irrelevant",
                    category=ExtractionCategory.IRRELEVANT,
                    extracted_data=None,
                    source_urls=exact_source_urls,
                    confidence=parsed_payload.confidence,
                    needs_review=False,
                    review_reasons=[reason],
                    extraction_model=actual_model,
                    extraction_timestamp=now,
                    published_at=published_at,
                    verification=VerificationResult(
                        verified=True,
                        needs_review=False,
                        review_reasons=[reason],
                        checked_claims={"source_urls": True},
                    ),
                    cluster_content_hash=cluster_hash,
                    raw_model_response=raw_response_text,
                ),
                cluster_usage,
            )

        # Step 4: Independent deterministic fact verification (source_urls come strictly from Phase 1 cluster)
        verification = self.verifier.verify(
            category=parsed_payload.category,
            extracted_data=typed_data,
            source_urls=exact_source_urls,
            model_confidence=parsed_payload.confidence,
            cluster=cluster,
        )

        return (
            ExtractedStoryRecord(
                story_cluster_id=cluster.cluster_id,
                status="extracted",
                category=parsed_payload.category,
                extracted_data=typed_data,
                source_urls=exact_source_urls,
                confidence=parsed_payload.confidence,
                needs_review=verification.needs_review,
                review_reasons=verification.review_reasons,
                extraction_model=actual_model,
                extraction_timestamp=now,
                published_at=published_at,
                verification=verification,
                cluster_content_hash=cluster_hash,
                raw_model_response=raw_response_text,
            ),
            cluster_usage,
        )

    async def process_clusters(
        self,
        clusters: list[StoryCluster],
        *,
        repository: Optional[NewsRepository] = None,
        force_reprocess: bool = False,
        reference_time: Optional[datetime] = None,
    ) -> tuple[ExtractionRunSummary, list[ExtractedStoryRecord]]:
        """Process multiple StoryClusters through extraction, verification, and ranking."""
        started_at = datetime.now(timezone.utc)
        run_id = f"extract-{started_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
        clusters_by_id = {c.cluster_id: c for c in clusters}

        owns_client = not self.mock_mode and self.gemini_client is None
        active_client = self.gemini_client
        if not self.mock_mode:
            if active_client is None:
                api_key = self.settings.get_gemini_api_key_value()
                if not api_key:
                    raise LLMConfigurationError(
                        "GEMINI_API_KEY is missing or empty. Set GEMINI_API_KEY in .env to run Gemini live mode."
                    )
                active_client = GeminiClient(
                    api_key=api_key,
                    model=self.settings.GEMINI_MODEL,
                    timeout=self.settings.GEMINI_TIMEOUT,
                    max_retries=self.settings.GEMINI_MAX_RETRIES,
                    backoff_seconds=self.settings.GEMINI_BACKOFF_SECONDS,
                )
            model_status = await active_client.check_model_available()
            if model_status.status_state == "config_error":
                if owns_client:
                    await active_client.aclose()
                raise LLMConfigurationError(
                    model_status.error_message
                    or "Gemini API credentials are missing or invalid."
                )
            if not model_status.service_reachable:
                if owns_client:
                    await active_client.aclose()
                raise LLMUnavailableError(
                    model_status.error_message
                    or "Google Gemini API is currently unreachable."
                )
            if not model_status.model_available:
                if owns_client:
                    await active_client.aclose()
                raise ModelNotFoundError(
                    model_status.error_message
                    or f"Gemini model {self.settings.GEMINI_MODEL!r} is unavailable."
                )

        processed_records: list[ExtractedStoryRecord] = []
        cached_records: list[ExtractedStoryRecord] = []
        call_usages: list[GeminiUsageMetadata] = []
        skipped_cached = 0
        fatal_exc: Optional[BaseException] = None

        try:
            for cluster in clusters:
                cluster_hash = compute_cluster_content_hash(cluster)
                if repository is not None and not force_reprocess:
                    existing = repository.get_extraction_by_cluster(cluster.cluster_id)
                    if (
                        existing is not None
                        and existing.status in {"extracted", "irrelevant"}
                        and existing.cluster_content_hash == cluster_hash
                    ):
                        skipped_cached += 1
                        cached_records.append(existing)
                        continue

                if (
                    not self.mock_mode
                    and call_usages
                    and self.settings.GEMINI_REQUEST_DELAY_SECONDS > 0
                    and evaluate_cluster_relevance(cluster).is_relevant
                ):
                    await asyncio.sleep(self.settings.GEMINI_REQUEST_DELAY_SECONDS)

                record, usage = await self._process_cluster_with_usage(cluster, client=active_client)
                processed_records.append(record)
                if usage is not None:
                    call_usages.append(usage)
        except Exception as exc:
            fatal_exc = exc
        finally:
            if owns_client and active_client is not None:
                await active_client.aclose()

        # Rank newly processed records deterministically
        ranked_processed = rank_extractions(
            processed_records,
            clusters_by_id,
            reference_time=reference_time,
        )

        if repository is not None and ranked_processed:
            repository.save_extractions(ranked_processed)

        all_records = rank_extractions(
            [*ranked_processed, *cached_records],
            clusters_by_id,
            reference_time=reference_time,
        )

        category_counts: dict[str, int] = {}
        extracted_count = 0
        irrelevant_count = 0
        failed_count = 0
        verified_count = 0
        needs_review_count = 0

        for rec in ranked_processed:
            category_counts[rec.category.value] = category_counts.get(rec.category.value, 0) + 1
            if rec.status == "extracted":
                extracted_count += 1
                if rec.verification and rec.verification.verified:
                    verified_count += 1
                if rec.needs_review:
                    needs_review_count += 1
            elif rec.status == "irrelevant":
                irrelevant_count += 1
            elif rec.status == "failed":
                failed_count += 1
                needs_review_count += 1

        completed_at = datetime.now(timezone.utc)
        duration_seconds = round(max(0.0, (completed_at - started_at).total_seconds()), 3)
        usage_stats = _aggregate_run_usage(
            call_usages,
            mock_mode=self.mock_mode,
            settings=self.settings,
        )
        summary = ExtractionRunSummary(
            run_id=run_id,
            started_at=started_at,
            completed_at=completed_at,
            model_name=(
                f"mock:{self.settings.GEMINI_MODEL}"
                if self.mock_mode
                else self.settings.GEMINI_MODEL
            ),
            mock_mode=self.mock_mode,
            total_clusters_available=len(clusters),
            clusters_processed=len(ranked_processed),
            clusters_skipped_cached=skipped_cached,
            irrelevant_clusters_filtered=irrelevant_count,
            extracted_count=extracted_count,
            failed_count=failed_count,
            verified_count=verified_count,
            needs_review_count=needs_review_count,
            category_counts=category_counts,
            llm_calls=usage_stats["llm_calls"],
            input_tokens=usage_stats["input_tokens"],
            output_tokens=usage_stats["output_tokens"],
            total_tokens=usage_stats["total_tokens"],
            thoughts_tokens=usage_stats["thoughts_tokens"],
            cached_tokens=usage_stats["cached_tokens"],
            estimated_cost_usd=usage_stats["estimated_cost_usd"],
            usage_source=usage_stats["usage_source"],
            duration_seconds=duration_seconds,
        )
        logger.info(
            "Extraction run summary (%s): model=%s llm_calls=%d input_tokens=%d output_tokens=%d "
            "total_tokens=%d estimated_cost_usd=%s usage_source=%s duration_s=%.3f",
            run_id,
            summary.model_name,
            summary.llm_calls,
            summary.input_tokens,
            summary.output_tokens,
            summary.total_tokens,
            summary.estimated_cost_usd,
            summary.usage_source,
            summary.duration_seconds,
        )

        if repository is not None and (fatal_exc is None or processed_records):
            repository.save_extraction_run_summary(summary)
            if fatal_exc is not None:
                # Commit completed partial batch records and usage telemetry before propagating fatal error
                session = getattr(repository, "session", None)
                if session is not None and callable(getattr(session, "commit", None)):
                    session.commit()

        if fatal_exc is not None:
            raise fatal_exc

        return summary, all_records
