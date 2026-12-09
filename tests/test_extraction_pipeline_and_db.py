"""Tests for Phase 2 pipeline, SQLite persistence, deduplicated extraction runs, and fixed evaluation set."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import respx

from app.core.config import Settings
from app.extraction.extraction_service import ExtractionService
from app.extraction.ollama_client import OllamaClient
from app.extraction.schemas import ExtractionCategory
from app.pipeline import run_phase2_pipeline
from app.schemas.story import StoryCluster
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository

EVAL_DATASET_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "evaluation" / "phase2_eval_dataset.json"
)


def _load_eval_cases() -> list[dict]:
    return json.loads(EVAL_DATASET_PATH.read_text(encoding="utf-8"))


@respx.mock
async def test_phase2_pipeline_with_mocked_ollama_preserves_phase1_and_prevents_duplicates(
    tmp_path: Path,
) -> None:
    cases = _load_eval_cases()
    clusters = [StoryCluster.model_validate(c["cluster"]) for c in cases]
    mock_by_cluster_id = {c["cluster"]["cluster_id"]: c["mock_llm_output"] for c in cases}

    db_url = f"sqlite:///{(tmp_path / 'phase2_test.db').as_posix()}"
    settings = Settings(_env_file=None, DATABASE_URL=db_url, LLM_MOCK_MODE=False)
    db = DatabaseManager(db_url)
    db.init_db()

    # Save Phase 1 clusters first
    with db.session_scope() as session:
        repo = NewsRepository(session)
        repo.save_clusters(clusters)
        phase1_articles_before = repo.count_articles()
        phase1_clusters_before = repo.count_clusters()

    # Mock Ollama /api/tags and /api/chat via respx
    respx.get("http://localhost:11434/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
    )

    def _chat_side_effect(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][1]["content"]
        for cid, payload in mock_by_cluster_id.items():
            if f"Story Cluster ID: {cid}" in user_msg:
                # Inject a fake source_urls in model response to verify ExtractionService ignores it
                injected = {**payload, "source_urls": ["https://hallucinated-url.example.com"]}
                return httpx.Response(
                    200,
                    json={"model": "qwen3:8b", "message": {"content": json.dumps(injected)}},
                )
        raise AssertionError("Unexpected prompt cluster ID")

    chat_route = respx.post("http://localhost:11434/api/chat").mock(side_effect=_chat_side_effect)

    async with httpx.AsyncClient() as http_client:
        ollama_client = OllamaClient(
            base_url="http://localhost:11434",
            model="qwen3:8b",
            http_client=http_client,
        )
        summary, records = await run_phase2_pipeline(
            settings=settings,
            db_manager=db,
            ollama_client=ollama_client,
            mock_mode=False,
        )

    assert summary.total_clusters_available == len(cases)
    assert summary.clusters_processed == len(cases)
    assert summary.irrelevant_clusters_filtered == 1
    assert summary.extracted_count == 7
    assert summary.needs_review_count == 2  # eval_07 unsupported investor + eval_08 contradictory amounts
    assert summary.failed_count == 0
    assert chat_route.call_count == len(cases) - 1  # eval_05 irrelevant dropped before calling Ollama

    # Verify Phase 1 data untouched and Phase 2 data persisted cleanly
    with db.session_scope() as session:
        repo = NewsRepository(session)
        assert repo.count_articles() == phase1_articles_before
        assert repo.count_clusters() == phase1_clusters_before
        assert repo.count_extractions() == len(cases)

        eval_01 = repo.get_extraction_by_cluster("eval-cluster-01")
        assert eval_01 is not None
        assert eval_01.category == ExtractionCategory.FUNDRAISING
        assert eval_01.source_urls == clusters[0].source_urls
        assert "https://hallucinated-url.example.com" not in eval_01.source_urls
        assert eval_01.needs_review is False

        eval_07 = repo.get_extraction_by_cluster("eval-cluster-07")
        assert eval_07 is not None
        assert eval_07.needs_review is True
        assert eval_07.verification is not None and eval_07.verification.verified is False
        assert any("Imaginary Ventures" in r for r in eval_07.review_reasons)

    # Re-running without force_reprocess must skip all unchanged clusters without extra Ollama calls
    calls_before_rerun = chat_route.call_count
    async with httpx.AsyncClient() as http_client:
        ollama_client = OllamaClient(
            base_url="http://localhost:11434",
            model="qwen3:8b",
            http_client=http_client,
        )
        rerun_summary, _ = await run_phase2_pipeline(
            settings=settings,
            db_manager=db,
            ollama_client=ollama_client,
            mock_mode=False,
        )

    assert rerun_summary.clusters_skipped_cached == len(cases)
    assert rerun_summary.clusters_processed == 0
    assert chat_route.call_count == calls_before_rerun
    db.dispose()


async def test_fixed_evaluation_dataset_metrics_and_failure_isolation(tmp_path: Path) -> None:
    cases = _load_eval_cases()
    clusters = [StoryCluster.model_validate(c["cluster"]) for c in cases]
    mock_by_id = {c["cluster"]["cluster_id"]: c["mock_llm_output"] for c in cases}

    async def responder(cluster: StoryCluster, _sys: str, _usr: str) -> dict:
        return mock_by_id[cluster.cluster_id]

    service = ExtractionService(mock_mode=True, mock_responder=responder)
    summary, records = await service.process_clusters(clusters)

    by_id = {r.story_cluster_id: r for r in records}
    assert len(records) == len(cases)
    assert summary.extracted_count == 7
    assert summary.irrelevant_clusters_filtered == 1

    for case in cases:
        cid = case["cluster"]["cluster_id"]
        exp = case["expected"]
        rec = by_id[cid]
        assert rec.status == exp["status"]
        assert rec.category.value == exp["category"]
        assert rec.source_urls == case["cluster"]["source_urls"]
        assert rec.needs_review == exp["needs_review"]
        if "verified" in exp and rec.verification is not None:
            assert rec.verification.verified == exp["verified"]

    # Verify a failing cluster extraction records failure without losing Phase 1 clusters
    async def failing_on_one(cluster: StoryCluster, _sys: str, _usr: str) -> dict:
        if cluster.cluster_id == "eval-cluster-01":
            raise ValueError("Simulated malformed output")
        return mock_by_id[cluster.cluster_id]

    faulty_service = ExtractionService(mock_mode=True, mock_responder=failing_on_one)
    faulty_summary, faulty_records = await faulty_service.process_clusters(clusters[:2])
    assert faulty_summary.failed_count == 1
    assert faulty_summary.extracted_count == 1
    failed_rec = next(r for r in faulty_records if r.story_cluster_id == "eval-cluster-01")
    assert failed_rec.status == "failed"
    assert failed_rec.needs_review is True
    assert failed_rec.source_urls == clusters[0].source_urls


async def test_extraction_service_preserves_complete_urls_and_flags_misidentified_company() -> None:
    """ExtractionService preserves exact multi-source URLs and flags Thrive-style investor-as-company errors."""
    cases = _load_eval_cases()
    multi_source_cluster = StoryCluster.model_validate(cases[0]["cluster"])  # eval-cluster-01 (2 URLs)

    async def responder_truncating_urls(cluster: StoryCluster, _sys: str, _usr: str) -> dict:
        if cluster.cluster_id == "eval-cluster-01":
            return {
                "category": "FUNDRAISING",
                "confidence": 0.96,
                "reasoning": "Truncated and modified URL attempt.",
                # Model attempts to omit second URL and alter first URL
                "source_urls": ["https://modified.example.com/only-one"],
                "extracted_data": {
                    "company": "VectorScale",
                    "round": "Series B",
                    "amount": "$25 million",
                    "investors": ["Sequoia Capital", "Index Ventures"],
                    "summary": "VectorScale raised $25 million in Series B funding.",
                },
            }
        raise AssertionError("Unexpected cluster")

    service = ExtractionService(mock_mode=True, mock_responder=responder_truncating_urls)
    record = await service.process_cluster(multi_source_cluster)
    assert record.source_urls == multi_source_cluster.source_urls
    assert len(record.source_urls) == 2
    assert record.verification is not None
    assert record.verification.verified is True
    assert record.needs_review is False
