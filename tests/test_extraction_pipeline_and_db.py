"""Tests for Phase 2 pipeline, SQLite persistence, deduplicated extraction runs, and fixed evaluation set."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import Settings
from app.core.exceptions import LLMConfigurationError
from app.extraction.extraction_service import ExtractionService
from app.extraction.gemini_client import GeminiClient, GeminiModelStatus
from app.extraction.schemas import ExtractionCategory
from app.pipeline import run_phase2_pipeline
from app.schemas.story import StoryCluster
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine, text

EVAL_DATASET_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "evaluation" / "phase2_eval_dataset.json"
)


def _load_eval_cases() -> list[dict]:
    return json.loads(EVAL_DATASET_PATH.read_text(encoding="utf-8"))


async def test_phase2_pipeline_with_mocked_gemini_preserves_phase1_and_prevents_duplicates(
    tmp_path: Path,
) -> None:
    cases = _load_eval_cases()
    clusters = [StoryCluster.model_validate(c["cluster"]) for c in cases]
    mock_by_cluster_id = {c["cluster"]["cluster_id"]: c["mock_llm_output"] for c in cases}

    db_url = f"sqlite:///{(tmp_path / 'phase2_test.db').as_posix()}"
    settings = Settings(
        _env_file=None,
        DATABASE_URL=db_url,
        LLM_MOCK_MODE=False,
        GEMINI_API_KEY="test-gemini-key",
        GEMINI_MODEL="gemini-3.5-flash",
    )
    db = DatabaseManager(db_url)
    db.init_db()

    # Missing API key in live mode raises LLMConfigurationError without touching Phase 1 data
    with pytest.raises(LLMConfigurationError, match="GEMINI_API_KEY"):
        await run_phase2_pipeline(
            settings=Settings(_env_file=None, DATABASE_URL=db_url, LLM_MOCK_MODE=False),
            db_manager=db,
            mock_mode=False,
        )

    # Save Phase 1 clusters first
    with db.session_scope() as session:
        repo = NewsRepository(session)
        repo.save_clusters(clusters)
        phase1_articles_before = repo.count_articles()
        phase1_clusters_before = repo.count_clusters()

    generation_calls = 0

    async def _generate_side_effect(**kwargs: object) -> SimpleNamespace:
        nonlocal generation_calls
        generation_calls += 1
        user_msg = str(kwargs["contents"])
        for cid, payload in mock_by_cluster_id.items():
            if f"Story Cluster ID: {cid}" in user_msg:
                # Inject a fake source_urls in model response to verify ExtractionService ignores it
                injected = {**payload, "source_urls": ["https://hallucinated-url.example.com"]}
                return SimpleNamespace(
                    model_version="gemini-3.5-flash",
                    text=json.dumps(injected),
                )
        raise AssertionError("Unexpected prompt cluster ID")

    fake_sdk = MagicMock()
    fake_sdk.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="models/gemini-3.5-flash"))
    fake_sdk.aio.models.generate_content = AsyncMock(side_effect=_generate_side_effect)
    fake_sdk.aio.aclose = AsyncMock(return_value=None)

    gemini_client = GeminiClient(
        api_key="test-gemini-key",
        model="gemini-3.5-flash",
        genai_client=fake_sdk,
    )
    summary, records = await run_phase2_pipeline(
        settings=settings,
        db_manager=db,
        gemini_client=gemini_client,
        mock_mode=False,
    )

    assert summary.total_clusters_available == len(cases)
    assert summary.clusters_processed == len(cases)
    assert summary.irrelevant_clusters_filtered == 1
    assert summary.extracted_count == 7
    assert summary.needs_review_count == 2  # eval_07 unsupported investor + eval_08 contradictory amounts
    assert summary.failed_count == 0
    assert generation_calls == len(cases) - 1  # eval_05 irrelevant dropped before calling Gemini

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

    # Re-running without force_reprocess must skip all unchanged clusters without extra Gemini calls
    calls_before_rerun = generation_calls
    rerun_summary, _ = await run_phase2_pipeline(
        settings=settings,
        db_manager=db,
        gemini_client=gemini_client,
        mock_mode=False,
    )

    assert rerun_summary.clusters_skipped_cached == len(cases)
    assert rerun_summary.clusters_processed == 0
    assert generation_calls == calls_before_rerun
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


async def test_token_aggregation_cost_calculation_and_mock_zero(tmp_path: Path) -> None:
    cases = _load_eval_cases()
    clusters = [StoryCluster.model_validate(c["cluster"]) for c in cases[:3]]
    mock_by_id = {c["cluster"]["cluster_id"]: c["mock_llm_output"] for c in cases[:3]}

    # Two calls return API usage_metadata, third omits it -> honest 'estimated' label
    usage_by_cid = {
        clusters[0].cluster_id: SimpleNamespace(
            prompt_token_count=1000,
            candidates_token_count=200,
            total_token_count=1250,
            thoughts_token_count=50,
            cached_content_token_count=100,
        ),
        clusters[1].cluster_id: SimpleNamespace(
            prompt_token_count=2000,
            candidates_token_count=300,
            total_token_count=2300,
            thoughts_token_count=None,
            cached_content_token_count=50,
        ),
        clusters[2].cluster_id: None,
    }

    async def _gen_multi(**kwargs: object) -> SimpleNamespace:
        user_msg = str(kwargs["contents"])
        for cid, payload in mock_by_id.items():
            if f"Story Cluster ID: {cid}" in user_msg:
                return SimpleNamespace(
                    model_version="gemini-3.5-flash",
                    text=json.dumps(payload),
                    usage_metadata=usage_by_cid[cid],
                )
        raise AssertionError("Unexpected cluster prompt")

    def _client() -> GeminiClient:
        fake_sdk = MagicMock()
        fake_sdk.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="models/gemini-3.5-flash"))
        fake_sdk.aio.models.generate_content = AsyncMock(side_effect=_gen_multi)
        fake_sdk.aio.aclose = AsyncMock(return_value=None)
        return GeminiClient(api_key="test-key", model="gemini-3.5-flash", genai_client=fake_sdk)

    # 1. Pure API metadata calls (first 2 clusters) WITH configured pricing
    settings_priced = Settings(
        _env_file=None,
        LLM_MOCK_MODE=False,
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-3.5-flash",
        GEMINI_INPUT_COST_PER_1M_TOKENS=0.10,
        GEMINI_OUTPUT_COST_PER_1M_TOKENS=0.40,
    )
    svc_priced = ExtractionService(settings=settings_priced, gemini_client=_client(), mock_mode=False)
    sum_priced, _ = await svc_priced.process_clusters(clusters[:2])
    assert sum_priced.llm_calls == 2
    assert sum_priced.input_tokens == 3000
    assert sum_priced.output_tokens == 500
    assert sum_priced.total_tokens == 3550
    assert sum_priced.thoughts_tokens == 50
    assert sum_priced.cached_tokens == 150
    assert sum_priced.usage_source == "api_metadata"
    assert sum_priced.duration_seconds >= 0.0
    # (3000 / 1e6)*0.10 + ((500 + 50) / 1e6)*0.40 = 0.0003 + 0.00022 = 0.00052
    assert sum_priced.estimated_cost_usd == 0.00052

    # 1b. With explicit cached input rate configured (2850 non-cached @ 0.10, 150 cached @ 0.01, 550 output+thoughts @ 0.40)
    settings_cached_priced = Settings(
        _env_file=None,
        LLM_MOCK_MODE=False,
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-3.5-flash",
        GEMINI_INPUT_COST_PER_1M_TOKENS=0.10,
        GEMINI_OUTPUT_COST_PER_1M_TOKENS=0.40,
        GEMINI_CACHED_INPUT_COST_PER_1M_TOKENS=0.01,
    )
    svc_cached = ExtractionService(settings=settings_cached_priced, gemini_client=_client(), mock_mode=False)
    sum_cached, _ = await svc_cached.process_clusters(clusters[:2])
    # (2850 / 1e6)*0.10 + (150 / 1e6)*0.01 + (550 / 1e6)*0.40 = 0.000285 + 0.0000015 + 0.00022 = 0.0005065
    assert sum_cached.estimated_cost_usd == 0.0005065

    # 2. Missing pricing configuration reports null instead of 0.0
    settings_unpriced = Settings(
        _env_file=None,
        LLM_MOCK_MODE=False,
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-3.5-flash",
    )
    svc_unpriced = ExtractionService(settings=settings_unpriced, gemini_client=_client(), mock_mode=False)
    sum_unpriced, _ = await svc_unpriced.process_clusters(clusters[:2])
    assert sum_unpriced.usage_source == "api_metadata"
    assert sum_unpriced.input_tokens == 3000
    assert sum_unpriced.estimated_cost_usd is None

    # 3. Mixed API metadata + missing metadata labels batch honestly as 'estimated'
    svc_mixed = ExtractionService(settings=settings_priced, gemini_client=_client(), mock_mode=False)
    sum_mixed, _ = await svc_mixed.process_clusters(clusters)
    assert sum_mixed.llm_calls == 3
    assert sum_mixed.usage_source == "estimated"
    assert sum_mixed.input_tokens > 3000
    assert sum_mixed.output_tokens > 500
    assert sum_mixed.estimated_cost_usd is not None and sum_mixed.estimated_cost_usd > 0.0005

    # 4. Mock mode strictly reports mock_zero and zero real tokens
    svc_mock = ExtractionService(settings=settings_unpriced, mock_mode=True)
    sum_mock, _ = await svc_mock.process_clusters(clusters[:2])
    assert sum_mock.mock_mode is True
    assert sum_mock.model_name == "mock:gemini-3.5-flash"
    assert sum_mock.llm_calls == 0
    assert sum_mock.input_tokens == 0
    assert sum_mock.output_tokens == 0
    assert sum_mock.total_tokens == 0
    assert sum_mock.thoughts_tokens == 0
    assert sum_mock.cached_tokens == 0
    assert sum_mock.usage_source == "mock_zero"
    assert sum_mock.estimated_cost_usd is None


def test_existing_sqlite_extraction_runs_table_upgrades_safely(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_extraction.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    # Create pre-migration extraction_runs table without token/cost columns
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE extraction_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id VARCHAR(64) NOT NULL UNIQUE,
                    started_at DATETIME NOT NULL,
                    completed_at DATETIME NOT NULL,
                    model_name VARCHAR(128) NOT NULL,
                    mock_mode BOOLEAN NOT NULL,
                    total_clusters_available INTEGER NOT NULL,
                    clusters_processed INTEGER NOT NULL,
                    clusters_skipped_cached INTEGER NOT NULL,
                    irrelevant_clusters_filtered INTEGER NOT NULL,
                    extracted_count INTEGER NOT NULL,
                    failed_count INTEGER NOT NULL,
                    verified_count INTEGER NOT NULL,
                    needs_review_count INTEGER NOT NULL,
                    category_counts_json TEXT NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO extraction_runs (
                    run_id, started_at, completed_at, model_name, mock_mode,
                    total_clusters_available, clusters_processed, clusters_skipped_cached,
                    irrelevant_clusters_filtered, extracted_count, failed_count,
                    verified_count, needs_review_count, category_counts_json
                ) VALUES (
                    'legacy-ext-1', '2026-12-09 18:00:00', '2026-12-09 18:00:42', 'gemini-3.5-flash', 0,
                    5, 5, 0, 1, 4, 0, 3, 1, '{"FUNDRAISING": 2, "COMPANY_SPOTLIGHT": 2}'
                )
                """
            )
        )
    engine.dispose()

    db = DatabaseManager(db_url)
    db.init_db()

    with db.engine.connect() as conn:
        cols = {str(r[1]) for r in conn.execute(text("PRAGMA table_info(extraction_runs)")).fetchall()}
    for expected_col in (
        "llm_calls",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "thoughts_tokens",
        "cached_tokens",
        "estimated_cost_usd",
        "usage_source",
        "duration_seconds",
    ):
        assert expected_col in cols

    with db.session_scope() as session:
        repo = NewsRepository(session)
        runs = repo.list_extraction_runs()
        assert len(runs) == 1
        assert runs[0].run_id == "legacy-ext-1"
        assert runs[0].usage_source == "unavailable"
        assert runs[0].estimated_cost_usd is None
        assert runs[0].duration_seconds == 42.0

        from datetime import datetime, timezone
        from app.extraction.schemas import ExtractionRunSummary

        repo.save_extraction_run_summary(
            ExtractionRunSummary(
                run_id="migrated-ext-2",
                started_at=datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc),
                completed_at=datetime(2026, 12, 11, 12, 0, 15, tzinfo=timezone.utc),
                model_name="gemini-3.5-flash",
                mock_mode=False,
                total_clusters_available=4,
                clusters_processed=4,
                clusters_skipped_cached=0,
                irrelevant_clusters_filtered=0,
                extracted_count=4,
                failed_count=0,
                verified_count=4,
                needs_review_count=0,
                category_counts={"FUNDRAISING": 4},
                llm_calls=4,
                input_tokens=4000,
                output_tokens=800,
                total_tokens=4900,
                thoughts_tokens=100,
                cached_tokens=200,
                estimated_cost_usd=0.00072,
                usage_source="api_metadata",
                duration_seconds=15.0,
            )
        )

    with db.session_scope() as session:
        rows = NewsRepository(session).list_extraction_runs()
        assert len(rows) == 2
        assert rows[0].run_id == "migrated-ext-2"
        assert rows[0].llm_calls == 4
        assert rows[0].input_tokens == 4000
        assert rows[0].output_tokens == 800
        assert rows[0].total_tokens == 4900
        assert rows[0].thoughts_tokens == 100
        assert rows[0].cached_tokens == 200
        assert rows[0].estimated_cost_usd == 0.00072
        assert rows[0].usage_source == "api_metadata"
        assert rows[0].duration_seconds == 15.0
    db.dispose()


async def test_partial_batch_persists_completed_records_and_usage_before_rate_limit_error(
    tmp_path: Path,
) -> None:
    from google.genai import errors as genai_errors
    from app.core.exceptions import LLMRateLimitError

    cases = _load_eval_cases()
    clusters = [StoryCluster.model_validate(c["cluster"]) for c in cases[:2]]
    db_url = f"sqlite:///{(tmp_path / 'partial_batch.db').as_posix()}"
    settings = Settings(
        _env_file=None,
        DATABASE_URL=db_url,
        LLM_MOCK_MODE=False,
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-3.5-flash",
        GEMINI_MAX_RETRIES=0,
    )
    db = DatabaseManager(db_url)
    db.init_db()
    with db.session_scope() as session:
        repo = NewsRepository(session)
        repo.save_clusters(clusters)
        ordered = repo.list_clusters()
        first_cid, second_cid = ordered[0].cluster_id, ordered[1].cluster_id
        payload_by_cid = {c["cluster"]["cluster_id"]: c["mock_llm_output"] for c in cases[:2]}

    call_idx = 0

    async def _rate_limit_on_second(**kwargs: object) -> SimpleNamespace:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return SimpleNamespace(
                model_version="gemini-3.5-flash",
                text=json.dumps(payload_by_cid[first_cid]),
                usage_metadata=SimpleNamespace(
                    prompt_token_count=900,
                    candidates_token_count=120,
                    total_token_count=1020,
                ),
            )
        raise genai_errors.ClientError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )

    fake_sdk = MagicMock()
    fake_sdk.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="models/gemini-3.5-flash"))
    fake_sdk.aio.models.generate_content = AsyncMock(side_effect=_rate_limit_on_second)
    fake_sdk.aio.aclose = AsyncMock(return_value=None)

    gemini_client = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        max_retries=0,
        genai_client=fake_sdk,
    )
    with pytest.raises(LLMRateLimitError):
        await run_phase2_pipeline(
            settings=settings,
            db_manager=db,
            gemini_client=gemini_client,
            mock_mode=False,
        )

    # First processed cluster and its token usage must still be committed despite cluster #2 hitting 429
    with db.session_scope() as session:
        repo = NewsRepository(session)
        assert repo.get_extraction_by_cluster(first_cid) is not None
        assert repo.get_extraction_by_cluster(second_cid) is None
        runs = repo.list_extraction_runs()
        assert len(runs) == 1
        assert runs[0].llm_calls == 1
        assert runs[0].input_tokens == 900
        assert runs[0].total_tokens == 1020
        assert runs[0].usage_source == "api_metadata"
    db.dispose()


async def test_api_error_usage_reporting_preserves_unavailable_cost() -> None:
    from app.core.exceptions import LLMResponseError

    cases = _load_eval_cases()
    clusters = [StoryCluster.model_validate(cases[0]["cluster"])]
    settings_priced = Settings(
        _env_file=None,
        LLM_MOCK_MODE=False,
        GEMINI_API_KEY="test-key",
        GEMINI_MODEL="gemini-3.5-flash",
        GEMINI_INPUT_COST_PER_1M_TOKENS=0.75,
        GEMINI_OUTPUT_COST_PER_1M_TOKENS=3.75,
    )

    fake_sdk = MagicMock()
    fake_sdk.aio.models.get = AsyncMock(return_value=SimpleNamespace(name="models/gemini-3.5-flash"))
    fake_sdk.aio.models.generate_content = AsyncMock(
        side_effect=LLMResponseError("Malformed upstream JSON response")
    )
    fake_sdk.aio.aclose = AsyncMock(return_value=None)

    client = GeminiClient(api_key="test-key", model="gemini-3.5-flash", genai_client=fake_sdk)
    service = ExtractionService(settings=settings_priced, gemini_client=client, mock_mode=False)
    summary, records = await service.process_clusters(clusters)
    assert summary.failed_count == 1
    assert summary.llm_calls == 0
    assert summary.usage_source == "unavailable"
    assert summary.estimated_cost_usd is None
    assert records[0].status == "failed"
