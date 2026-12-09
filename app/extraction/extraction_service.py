"""Phase 2 extraction service coordinating relevance filtering, local Qwen inference, verification, and ranking."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from typing import Any, Awaitable, Callable, Optional
import uuid

from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    ExtractionError,
    LLMResponseError,
    ModelNotFoundError,
    OllamaUnavailableError,
)
from app.core.logging import get_logger
from app.extraction.ollama_client import OllamaClient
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


class ExtractionService:
    """Orchestrates Phase 2 extraction, verification, review flagging, ranking, and persistence."""

    def __init__(
        self,
        *,
        settings: Optional[Settings] = None,
        ollama_client: Optional[OllamaClient] = None,
        verifier: Optional[FactVerifier] = None,
        mock_mode: Optional[bool] = None,
        mock_responder: Optional[MockResponder] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.mock_mode = self.settings.LLM_MOCK_MODE if mock_mode is None else mock_mode
        self.mock_responder = mock_responder
        self.ollama_client = ollama_client
        self.verifier = verifier or FactVerifier(
            low_confidence_threshold=self.settings.EXTRACTION_LOW_CONFIDENCE_THRESHOLD
        )

    async def _call_model(
        self,
        cluster: StoryCluster,
        client: Optional[OllamaClient],
    ) -> tuple[dict[str, Any], str, str]:
        """Execute either mock responder or local Ollama Qwen chat_json call.

        Returns (parsed_json_dict, raw_response_str, model_label).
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
            return parsed, json.dumps(parsed), f"mock:{self.settings.OLLAMA_MODEL}"

        if client is None:
            raise OllamaUnavailableError("OllamaClient is not initialized for live extraction.")

        result = await client.chat_json(
            EXTRACTION_SYSTEM_PROMPT,
            user_prompt,
            json_schema=EXTRACTION_JSON_SCHEMA,
            model=self.settings.OLLAMA_MODEL,
            temperature=0.0,
        )
        return result.parsed_json, result.raw_content, result.model

    async def process_cluster(
        self,
        cluster: StoryCluster,
        *,
        client: Optional[OllamaClient] = None,
    ) -> ExtractedStoryRecord:
        """Filter, extract, validate, preserve exact source URLs, and verify one StoryCluster."""
        now = datetime.now(timezone.utc)
        cluster_hash = compute_cluster_content_hash(cluster)
        published_at = resolve_cluster_published_at(cluster)
        exact_source_urls = _collect_complete_cluster_urls(cluster)
        model_label = (
            f"mock:{self.settings.OLLAMA_MODEL}"
            if self.mock_mode
            else self.settings.OLLAMA_MODEL
        )

        # Step 1: Deterministic off-topic relevance filtering
        relevance = evaluate_cluster_relevance(cluster)
        if not relevance.is_relevant:
            logger.info(
                "Cluster %s filtered as irrelevant: %s",
                cluster.cluster_id,
                relevance.reason,
            )
            return ExtractedStoryRecord(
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
            )

        # Step 2: Call local Qwen (or mock responder)
        raw_response_text: Optional[str] = None
        try:
            raw_payload_dict, raw_response_text, actual_model = await self._call_model(cluster, client)
        except (OllamaUnavailableError, ModelNotFoundError):
            raise
        except (ExtractionError, Exception) as exc:
            logger.error("Model extraction failed for cluster %s: %s", cluster.cluster_id, exc)
            return ExtractedStoryRecord(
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
            return ExtractedStoryRecord(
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
            )

        if parsed_payload.category == ExtractionCategory.IRRELEVANT or typed_data is None:
            reason = parsed_payload.reasoning or "Classified as IRRELEVANT by model"
            return ExtractedStoryRecord(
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
            )

        # Step 4: Independent deterministic fact verification (source_urls come strictly from Phase 1 cluster)
        verification = self.verifier.verify(
            category=parsed_payload.category,
            extracted_data=typed_data,
            source_urls=exact_source_urls,
            model_confidence=parsed_payload.confidence,
            cluster=cluster,
        )

        return ExtractedStoryRecord(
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

        owns_client = not self.mock_mode and self.ollama_client is None
        active_client = self.ollama_client
        if not self.mock_mode:
            if active_client is None:
                active_client = OllamaClient(
                    base_url=self.settings.OLLAMA_BASE_URL,
                    model=self.settings.OLLAMA_MODEL,
                    timeout=self.settings.OLLAMA_TIMEOUT,
                    num_ctx=self.settings.OLLAMA_NUM_CTX,
                    think=self.settings.OLLAMA_THINK,
                )
            model_status = await active_client.check_model_available()
            if not model_status.service_reachable:
                if owns_client:
                    await active_client.aclose()
                raise OllamaUnavailableError(
                    model_status.error_message
                    or f"Ollama service is unavailable at {self.settings.OLLAMA_BASE_URL}"
                )
            if not model_status.model_available:
                if owns_client:
                    await active_client.aclose()
                raise ModelNotFoundError(
                    model_status.error_message
                    or f"Model {self.settings.OLLAMA_MODEL!r} is not installed in Ollama."
                )

        processed_records: list[ExtractedStoryRecord] = []
        cached_records: list[ExtractedStoryRecord] = []
        skipped_cached = 0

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

                record = await self.process_cluster(cluster, client=active_client)
                processed_records.append(record)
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
        summary = ExtractionRunSummary(
            run_id=run_id,
            started_at=started_at,
            completed_at=completed_at,
            model_name=(
                f"mock:{self.settings.OLLAMA_MODEL}"
                if self.mock_mode
                else self.settings.OLLAMA_MODEL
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
        )

        if repository is not None:
            repository.save_extraction_run_summary(summary)

        return summary, all_records
