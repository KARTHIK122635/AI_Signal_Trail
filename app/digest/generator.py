"""Phase 3 Digest Generation Service orchestrating verified stories into edition.json and edition.md."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from typing import Optional

from pydantic import ValidationError
from rapidfuzz import fuzz

from app.core.logging import get_logger
from app.digest.markdown_renderer import render_edition_markdown
from app.extraction.schemas import (
    CompanySpotlightData,
    ExtractedStoryRecord,
    ExtractionCategory,
    FundraisingData,
    StartupsHiringData,
    TalentLeadershipMovesData,
)
from app.processing.url_normalizer import normalize_url
from app.schemas.edition import (
    CompanySpotlightEditionItem,
    EditionDocument,
    EditionSectionCounts,
    EditionSections,
    FundraisingEditionItem,
    PersistedEdition,
    StartupsHiringEditionItem,
    TalentLeadershipMoveEditionItem,
)
from app.schemas.story import StoryCluster
from app.storage.repository import NewsRepository

logger = get_logger(__name__)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]")


@dataclass
class DigestGenerationStats:
    """Operational telemetry recorded for a Phase 3 edition generation run."""

    edition_id: str
    candidates_retrieved: int
    stories_selected: int
    stories_excluded: int
    needs_review_count: int
    section_counts: dict[str, int]
    excluded_reasons: dict[str, int] = field(default_factory=dict)
    duration_ms: float = 0.0


def _norm_key(text: str) -> str:
    return " ".join(_NON_ALNUM_RE.sub(" ", text.lower()).split())


def _infer_talent_company(
    data: TalentLeadershipMovesData,
    cluster: Optional[StoryCluster] = None,
) -> Optional[str]:
    """Deterministically resolve appointing company from verified new_role/summary without inventing."""
    if data.new_role:
        at_match = re.search(r"\bat\s+([A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z0-9][A-Za-z0-9&.'-]*){0,3})$", data.new_role.strip())
        if at_match:
            candidate = at_match.group(1).strip()
            if _company_corroborated(candidate, cluster):
                return candidate

    summary = data.summary.strip()
    patterns = [
        r"^([A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z0-9][A-Za-z0-9&.'-]*){0,2})\s+(?:appointed|hired|named|promoted|tapped)\b",
        r"\b(?:joined|joins|at)\s+([A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z0-9][A-Za-z0-9&.'-]*){0,2})\s+(?:as|to\s+lead)\b",
        r"\bat\s+([A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z0-9][A-Za-z0-9&.'-]*){0,2})\b",
    ]
    for pat in patterns:
        match = re.search(pat, summary)
        if match:
            candidate = match.group(1).strip(" ,.")
            if candidate and _company_corroborated(candidate, cluster):
                return candidate

    return None


def _company_corroborated(candidate: str, cluster: Optional[StoryCluster]) -> bool:
    if cluster is None:
        return True
    corpus = f"{cluster.representative_title}\n{cluster.representative_clean_text}"
    for art in cluster.articles:
        corpus += f"\n{art.title}\n{art.clean_text}"
    return f" {_norm_key(candidate)} " in f" {_norm_key(corpus)} "


def _build_hiring_summary(data: StartupsHiringData) -> str:
    """Build a strictly grounded summary directly from verified hiring fields."""
    if data.stage and data.notable_roles:
        return f"{data.company} ({data.stage}) is actively hiring for {', '.join(data.notable_roles[:5])}."
    if data.notable_roles:
        return f"{data.company} is actively hiring for {', '.join(data.notable_roles[:5])}."
    return f"{data.company} announced open hiring roles."


def _primary_entity_for_record(
    record: ExtractedStoryRecord,
    cluster: Optional[StoryCluster],
) -> tuple[str, str]:
    """Return normalized (entity_name, summary_text) for edition deduplication."""
    data = record.extracted_data
    if isinstance(data, FundraisingData):
        return _norm_key(data.company), _norm_key(data.summary)
    if isinstance(data, TalentLeadershipMovesData):
        comp = _infer_talent_company(data, cluster) or ""
        return _norm_key(f"{data.person} {comp}"), _norm_key(data.summary)
    if isinstance(data, StartupsHiringData):
        roles = " ".join(data.notable_roles[:4])
        return _norm_key(data.company), _norm_key(f"{data.company} {roles}")
    if isinstance(data, CompanySpotlightData):
        return _norm_key(data.company), _norm_key(data.what_they_do)
    return "", ""


class DigestGenerator:
    """Builds and validates Phase 3 EditionDocument + Markdown digests from verified Phase 2 extractions."""

    def build_edition(
        self,
        records: list[ExtractedStoryRecord],
        *,
        edition_id: str,
        clusters_by_id: Optional[dict[str, StoryCluster]] = None,
        generated_at: Optional[datetime] = None,
        title: Optional[str] = None,
        include_needs_review: bool = True,
        exclude_mock: bool = False,
    ) -> tuple[EditionDocument, str, DigestGenerationStats]:
        """Filter, deduplicate, group, validate, and render a Digest edition without LLM rewriting."""
        t0 = time.perf_counter()
        now = generated_at or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        clusters_map = clusters_by_id or {}

        # Sort strictly by Phase 2 rank_score DESC, published_at DESC, cluster_id ASC
        ordered_records = sorted(
            records,
            key=lambda r: (
                -(r.ranking.rank_score if r.ranking else 0.0),
                -(r.published_at.timestamp() if r.published_at else 0.0),
                r.story_cluster_id,
            ),
        )

        fundraising_items: list[FundraisingEditionItem] = []
        talent_items: list[TalentLeadershipMoveEditionItem] = []
        hiring_items: list[StartupsHiringEditionItem] = []
        spotlight_items: list[CompanySpotlightEditionItem] = []

        excluded_reasons: dict[str, int] = {}

        def _exclude(reason_key: str) -> None:
            excluded_reasons[reason_key] = excluded_reasons.get(reason_key, 0) + 1

        seen_cluster_ids: set[str] = set()
        seen_url_sets: dict[ExtractionCategory, list[frozenset[str]]] = {}
        seen_signatures: list[tuple[ExtractionCategory, str, str]] = []

        needs_review_count = 0

        for record in ordered_records:
            if exclude_mock and record.extraction_model.lower().startswith("mock:"):
                _exclude("mock_record_excluded")
                continue
            if record.status != "extracted":
                _exclude(f"status_{record.status}")
                continue
            if record.category == ExtractionCategory.IRRELEVANT or record.extracted_data is None:
                _exclude("irrelevant_or_empty")
                continue
            if record.verification is None or not record.verification.verified:
                _exclude("failed_verification")
                continue
            if not record.source_urls:
                _exclude("missing_source_urls")
                continue
            if record.needs_review and not include_needs_review:
                _exclude("needs_review_excluded")
                continue

            if record.story_cluster_id in seen_cluster_ids:
                _exclude("duplicate_cluster_id")
                continue

            cluster = clusters_map.get(record.story_cluster_id)
            norm_urls = frozenset(normalize_url(u).normalized_url for u in record.source_urls)
            cat_seen_urls = seen_url_sets.setdefault(record.category, [])
            if any(norm_urls == prev or (norm_urls and (norm_urls <= prev or prev <= norm_urls)) for prev in cat_seen_urls):
                _exclude("duplicate_source_urls")
                continue

            entity_key, summary_key = _primary_entity_for_record(record, cluster)
            is_dup_story = False
            for prev_cat, prev_entity, prev_summary in seen_signatures:
                if (
                    prev_cat == record.category
                    and entity_key
                    and entity_key == prev_entity
                    and fuzz.token_sort_ratio(summary_key, prev_summary) >= 85.0
                ):
                    is_dup_story = True
                    break
            if is_dup_story:
                _exclude("duplicate_story_signature")
                continue

            ver_status = "needs_review" if record.needs_review else "verified"
            rank_score = record.ranking.rank_score if record.ranking else 0.0
            common_kwargs = {
                "story_cluster_id": record.story_cluster_id,
                "source_urls": list(record.source_urls),
                "published_at": record.published_at,
                "needs_review": record.needs_review,
                "verification_status": ver_status,
                "review_reasons": list(record.review_reasons),
                "rank_score": rank_score,
            }

            try:
                data = record.extracted_data
                if record.category == ExtractionCategory.FUNDRAISING and isinstance(data, FundraisingData):
                    item = FundraisingEditionItem(
                        company=data.company,
                        round=data.round,
                        amount=data.amount,
                        investors=list(data.investors),
                        summary=data.summary,
                        **common_kwargs,
                    )
                    fundraising_items.append(item)
                elif record.category == ExtractionCategory.TALENT_LEADERSHIP_MOVES and isinstance(
                    data, TalentLeadershipMovesData
                ):
                    item = TalentLeadershipMoveEditionItem(
                        person=data.person,
                        previous_role=data.previous_role,
                        new_role=data.new_role,
                        company=_infer_talent_company(data, cluster),
                        summary=data.summary,
                        **common_kwargs,
                    )
                    talent_items.append(item)
                elif record.category == ExtractionCategory.STARTUPS_HIRING and isinstance(
                    data, StartupsHiringData
                ):
                    item = StartupsHiringEditionItem(
                        company=data.company,
                        stage=data.stage,
                        notable_roles=list(data.notable_roles),
                        apply_or_source_url=data.apply_or_source_url or record.source_urls[0],
                        summary=_build_hiring_summary(data),
                        **common_kwargs,
                    )
                    hiring_items.append(item)
                elif record.category == ExtractionCategory.COMPANY_SPOTLIGHT and isinstance(
                    data, CompanySpotlightData
                ):
                    item = CompanySpotlightEditionItem(
                        company=data.company,
                        what_they_do=data.what_they_do,
                        why_it_matters=data.why_it_matters,
                        summary=data.what_they_do,
                        **common_kwargs,
                    )
                    spotlight_items.append(item)
                else:
                    _exclude("category_payload_mismatch")
                    continue
            except (ValidationError, ValueError) as exc:
                logger.warning(
                    "Skipping invalid extraction record %s during digest assembly: %s",
                    record.story_cluster_id,
                    exc,
                )
                _exclude("invalid_schema")
                continue

            seen_cluster_ids.add(record.story_cluster_id)
            cat_seen_urls.append(norm_urls)
            seen_signatures.append((record.category, entity_key, summary_key))
            if record.needs_review:
                needs_review_count += 1

        counts = EditionSectionCounts(
            fundraising=len(fundraising_items),
            talent_leadership_moves=len(talent_items),
            startups_hiring=len(hiring_items),
            company_spotlight=len(spotlight_items),
        )
        total_stories = (
            counts.fundraising
            + counts.talent_leadership_moves
            + counts.startups_hiring
            + counts.company_spotlight
        )

        edition = EditionDocument(
            edition_id=edition_id,
            generated_at=now,
            date=now.date().isoformat(),
            title=(title.strip() if title and title.strip() else "AI News Intelligence — Daily Digest"),
            total_stories=total_stories,
            section_counts=counts,
            sections=EditionSections(
                fundraising=fundraising_items,
                talent_leadership_moves=talent_items,
                startups_hiring=hiring_items,
                company_spotlight=spotlight_items,
            ),
        )
        markdown = render_edition_markdown(edition)
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        stories_excluded = sum(excluded_reasons.values())

        stats = DigestGenerationStats(
            edition_id=edition.edition_id,
            candidates_retrieved=len(ordered_records),
            stories_selected=total_stories,
            stories_excluded=stories_excluded,
            needs_review_count=needs_review_count,
            section_counts=counts.model_dump(),
            excluded_reasons=excluded_reasons,
            duration_ms=duration_ms,
        )
        logger.info(
            "Edition built (%s): retrieved=%d selected=%d excluded=%d needs_review=%d sections=%s duration_ms=%.2f reasons=%s",
            edition.edition_id,
            stats.candidates_retrieved,
            stats.stories_selected,
            stats.stories_excluded,
            stats.needs_review_count,
            stats.section_counts,
            stats.duration_ms,
            stats.excluded_reasons,
        )
        return edition, markdown, stats

    def generate_and_persist(
        self,
        repository: NewsRepository,
        *,
        generated_at: Optional[datetime] = None,
        title: Optional[str] = None,
        include_needs_review: bool = True,
        exclude_mock: bool = False,
    ) -> tuple[PersistedEdition, DigestGenerationStats]:
        """Retrieve verified Phase 2 extractions from SQLite, build, validate, and persist edition."""
        now = generated_at or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        extractions = repository.list_extractions(limit=500)
        logger.info("Retrieved %d extraction records for edition generation", len(extractions))

        clusters = repository.list_clusters(limit=500)
        clusters_by_id = {c.cluster_id: c for c in clusters}
        edition_id = repository.next_edition_id(now.date().isoformat())

        edition, markdown, stats = self.build_edition(
            extractions,
            edition_id=edition_id,
            clusters_by_id=clusters_by_id,
            generated_at=now,
            title=title,
            include_needs_review=include_needs_review,
            exclude_mock=exclude_mock,
        )

        # Avoid duplicate edition rows on unintended repeated requests when date, title, and stories match latest
        latest = repository.get_latest_edition()
        if (
            latest is not None
            and latest.edition.date == edition.date
            and latest.edition.title == edition.title
            and latest.edition.sections == edition.sections
        ):
            logger.info(
                "Reusing unchanged latest edition %s instead of inserting duplicate edition row",
                latest.edition.edition_id,
            )
            stats.edition_id = latest.edition.edition_id
            return latest, stats

        persisted = repository.save_edition(edition, markdown)
        logger.info(
            "Persisted edition %s to SQLite (total_stories=%d, duration_ms=%.2f)",
            persisted.edition.edition_id,
            persisted.edition.total_stories,
            stats.duration_ms,
        )
        return persisted, stats


def write_edition_files(
    edition: EditionDocument,
    markdown: str,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    """Write validated edition.json and edition.md cleanly to the specified directory."""
    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    json_path = target_dir / "edition.json"
    md_path = target_dir / "edition.md"

    json_payload = json.dumps(edition.model_dump(mode="json"), indent=2, ensure_ascii=False)
    json_path.write_text(json_payload + "\n", encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")
    return json_path, md_path
