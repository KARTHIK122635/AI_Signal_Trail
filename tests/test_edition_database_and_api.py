"""Tests for Phase 3 SQLite edition persistence and FastAPI /editions endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings
from app.core.exceptions import StorageError
from app.digest.markdown_renderer import render_edition_markdown
from app.extraction.schemas import (
    CompanySpotlightData,
    ExtractedStoryRecord,
    ExtractionCategory,
    FundraisingData,
    RankingResult,
    StartupsHiringData,
    TalentLeadershipMovesData,
    VerificationResult,
)
from app.main import create_app
from app.schemas.article import ArticleRecord, compute_content_hash
from app.schemas.edition import EditionDocument, EditionSectionCounts, EditionSections
from app.schemas.story import StoryCluster
from app.storage.database import DatabaseManager
from app.storage.repository import NewsRepository


def _seed_all_four_categories(db: DatabaseManager) -> None:
    base_time = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    clusters: list[StoryCluster] = []
    extractions: list[ExtractedStoryRecord] = []

    specs = [
        (
            "c-fund",
            ExtractionCategory.FUNDRAISING,
            "VectorScale raises $25M Series B",
            "https://s1.example.com/vs",
            "VectorScale raised $25M Series B led by Sequoia Capital.",
            FundraisingData(
                company="VectorScale",
                round="Series B",
                amount="$25M",
                investors=["Sequoia Capital"],
                summary="VectorScale raised $25M Series B led by Sequoia Capital.",
            ),
            91.0,
            False,
        ),
        (
            "c-talent",
            ExtractionCategory.TALENT_LEADERSHIP_MOVES,
            "VectorScale hires Dr. Elena Vance as CTO",
            "https://s1.example.com/cto",
            "Dr. Elena Vance joined VectorScale as Chief Technology Officer.",
            TalentLeadershipMovesData(
                person="Dr. Elena Vance",
                previous_role="VP at CloudCore",
                new_role="Chief Technology Officer at VectorScale",
                summary="VectorScale appointed Dr. Elena Vance as Chief Technology Officer.",
            ),
            80.0,
            False,
        ),
        (
            "c-hiring",
            ExtractionCategory.STARTUPS_HIRING,
            "HyperGrid AI hiring ML Engineers",
            "https://s1.example.com/hire",
            "HyperGrid AI is actively hiring ML Engineer roles.",
            StartupsHiringData(
                company="HyperGrid AI",
                stage="Seed",
                notable_roles=["ML Engineer"],
                apply_or_source_url="https://s1.example.com/hire",
            ),
            78.0,
            False,
        ),
        (
            "c-spot",
            ExtractionCategory.COMPANY_SPOTLIGHT,
            "Anthropic encryption safeguards",
            "https://s1.example.com/anthro",
            "Anthropic introduced new safeguards blocking encryption exploit probes.",
            CompanySpotlightData(
                company="Anthropic",
                what_they_do="Builds Claude models with safety guardrails.",
                why_it_matters="Protects internet cryptography standards.",
            ),
            75.0,
            True,
        ),
    ]

    for idx, (cid, cat, title, url, text, data, rank, rev) in enumerate(specs):
        pub = base_time - timedelta(hours=idx + 1)
        art = ArticleRecord(
            title=title,
            url=url,
            normalized_url=url,
            published_at=pub,
            source_name=f"Source {idx + 1}",
            clean_text=text,
            fetched_at=base_time,
            content_hash=compute_content_hash(title, text),
        )
        clusters.append(
            StoryCluster(
                cluster_id=cid,
                representative_title=title,
                representative_url=url,
                representative_clean_text=text,
                article_count=1,
                source_names=[art.source_name],
                source_urls=[url],
                normalized_urls=[url],
                published_dates=[pub],
                earliest_published_at=pub,
                latest_published_at=pub,
                articles=[art],
                cluster_reason="Seed fixture",
            )
        )
        extractions.append(
            ExtractedStoryRecord(
                story_cluster_id=cid,
                status="extracted",
                category=cat,
                extracted_data=data,
                source_urls=[url],
                confidence=0.92,
                needs_review=rev,
                review_reasons=["Single-source depth warning"] if rev else [],
                extraction_model="gemini-3.5-flash",
                published_at=pub,
                verification=VerificationResult(verified=True, needs_review=rev),
                ranking=RankingResult(rank_score=rank, recency_score=40.0, signal_quality_score=rank - 40.0),
            )
        )

    with db.session_scope() as session:
        repo = NewsRepository(session)
        repo.save_clusters(clusters)
        repo.save_extractions(extractions)


def test_edition_repository_saves_retrieves_latest_by_id_and_preserves_history(tmp_path: Path) -> None:
    db = DatabaseManager(f"sqlite:///{(tmp_path / 'edition_repo.db').as_posix()}")
    db.init_db()

    t1 = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 10, 2, 0, tzinfo=timezone.utc)

    ed1 = EditionDocument(
        edition_id="edition-2026-12-10-001",
        generated_at=t1,
        date="2026-12-10",
        total_stories=0,
        section_counts=EditionSectionCounts(),
        sections=EditionSections(),
    )
    ed2 = EditionDocument(
        edition_id="edition-2026-12-10-002",
        generated_at=t2,
        date="2026-12-10",
        total_stories=0,
        section_counts=EditionSectionCounts(),
        sections=EditionSections(),
    )

    with db.session_scope() as session:
        repo = NewsRepository(session)
        assert repo.get_latest_edition() is None
        assert repo.get_edition_by_id("missing") is None
        repo.save_edition(ed1, render_edition_markdown(ed1))
        repo.save_edition(ed2, render_edition_markdown(ed2))

    # Duplicate edition_id must raise StorageError cleanly
    with pytest.raises(StorageError, match="Duplicate edition_id"):
        with db.session_scope() as session:
            NewsRepository(session).save_edition(ed1, render_edition_markdown(ed1))

    with db.session_scope() as session:
        repo = NewsRepository(session)
        assert repo.count_editions() == 2
        latest = repo.get_latest_edition()
        first = repo.get_edition_by_id("edition-2026-12-10-001")
        assert latest is not None and latest.edition.edition_id == "edition-2026-12-10-002"
        assert first is not None and first.edition.edition_id == "edition-2026-12-10-001"
        assert repo.get_edition_by_id("edition-unknown") is None

    db.dispose()


def test_edition_api_lifecycle_offline_without_gemini_key_and_error_cases(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'edition_api.db').as_posix()}"
    settings = Settings(
        _env_file=None,
        DATABASE_URL=db_url,
        LOG_FILE=str(tmp_path / "api.log"),
        LLM_MOCK_MODE=True,
    )
    app = create_app(settings=settings)

    with TestClient(app) as client:
        # 1. GET /editions/latest returns 404 before any edition exists
        resp_missing_latest = client.get("/editions/latest")
        assert resp_missing_latest.status_code == 404

        # 2. POST /editions/generate on empty database produces a valid 0-story edition
        resp_empty = client.post("/editions/generate")
        assert resp_empty.status_code == 200
        empty_body = resp_empty.json()
        assert empty_body["status"] == "success"
        assert empty_body["total_stories"] == 0
        first_id = empty_body["edition_id"]

        # 3. Seed Phase 2 extractions across all 4 categories and generate second edition
        _seed_all_four_categories(app.state.db_manager)
        resp_full = client.post(
            "/editions/generate",
            json={"title": "Custom Test Digest", "include_needs_review": True},
        )
        assert resp_full.status_code == 200
        full_body = resp_full.json()
        assert full_body["status"] == "success"
        assert full_body["total_stories"] == 4
        assert full_body["section_counts"] == {
            "fundraising": 1,
            "talent_leadership_moves": 1,
            "startups_hiring": 1,
            "company_spotlight": 1,
        }
        second_id = full_body["edition_id"]
        assert second_id != first_id

        # 4. GET /editions/latest returns the newly generated 4-story edition
        resp_latest = client.get("/editions/latest")
        assert resp_latest.status_code == 200
        latest_json = resp_latest.json()
        assert latest_json["edition_id"] == second_id
        assert latest_json["title"] == "Custom Test Digest"
        assert latest_json["total_stories"] == 4
        assert latest_json["sections"]["company_spotlight"][0]["needs_review"] is True
        assert latest_json["sections"]["company_spotlight"][0]["verification_status"] == "needs_review"
        assert "## 1. Fundraising" in latest_json["markdown"]

        # 5. Historical first edition remains retrievable by ID
        resp_hist = client.get(f"/editions/{first_id}")
        assert resp_hist.status_code == 200
        assert resp_hist.json()["total_stories"] == 0

        # 6. Unknown edition ID returns 404; invalid/malformed POST bodies return 422
        assert client.get("/editions/edition-does-not-exist").status_code == 404
        assert client.post("/editions/generate", json={"unknown_param": 123}).status_code == 422
        assert (
            client.post(
                "/editions/generate",
                content="{malformed-json",
                headers={"Content-Type": "application/json"},
            ).status_code
            == 422
        )

        # 7. Partial empty sections: exclude needs_review -> Company Spotlight becomes empty (0), other 3 populated
        resp_verified_only = client.post(
            "/editions/generate",
            json={"include_needs_review": False},
        )
        assert resp_verified_only.status_code == 200
        assert resp_verified_only.json()["section_counts"]["company_spotlight"] == 0
        assert resp_verified_only.json()["total_stories"] == 3
        verified_only_id = resp_verified_only.json()["edition_id"]

        # 8. Unintended repeated identical POST /editions/generate reuses latest unchanged edition without duplicate DB row
        resp_repeat = client.post(
            "/editions/generate",
            json={"include_needs_review": False},
        )
        assert resp_repeat.status_code == 200
        assert resp_repeat.json()["edition_id"] == verified_only_id


def test_live_mode_edition_generation_excludes_mock_extractions(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'live_mode_editions.db').as_posix()}"
    settings = Settings(
        _env_file=None,
        DATABASE_URL=db_url,
        LOG_FILE=str(tmp_path / "live_api.log"),
        LLM_MOCK_MODE=False,
        GEMINI_API_KEY="test-key",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        _seed_all_four_categories(app.state.db_manager)
        # Insert one synthetic mock cluster + extraction that must never enter a live edition
        mock_time = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
        mock_url = "https://s1.example.com/mock-a"
        mock_art = ArticleRecord(
            title="A synthetic mock title",
            url=mock_url,
            normalized_url=mock_url,
            published_at=mock_time,
            source_name="Mock Source",
            clean_text="Synthetic mock artifact.",
            fetched_at=mock_time,
            content_hash=compute_content_hash("A synthetic mock title", "Synthetic mock artifact."),
        )
        with app.state.db_manager.session_scope() as session:
            repo = NewsRepository(session)
            repo.save_clusters(
                [
                    StoryCluster(
                        cluster_id="c-mock-artifact",
                        representative_title=mock_art.title,
                        representative_url=mock_url,
                        representative_clean_text=mock_art.clean_text,
                        article_count=1,
                        source_names=["Mock Source"],
                        source_urls=[mock_url],
                        normalized_urls=[mock_url],
                        published_dates=[mock_time],
                        earliest_published_at=mock_time,
                        latest_published_at=mock_time,
                        articles=[mock_art],
                        cluster_reason="Mock seed",
                    )
                ]
            )
            repo.save_extractions(
                [
                    ExtractedStoryRecord(
                        story_cluster_id="c-mock-artifact",
                        status="extracted",
                        category=ExtractionCategory.FUNDRAISING,
                        extracted_data=FundraisingData(
                            company="A",
                            round=None,
                            amount="$10M",
                            investors=[],
                            summary="Synthetic mock artifact.",
                        ),
                        source_urls=["https://s1.example.com/mock-a"],
                        confidence=0.90,
                        needs_review=False,
                        extraction_model="mock:gemini-3.5-flash",
                        verification=VerificationResult(verified=True, needs_review=False),
                        ranking=RankingResult(rank_score=85.0, recency_score=40.0, signal_quality_score=45.0),
                    )
                ]
            )

        resp = client.post("/editions/generate")
        assert resp.status_code == 200
        assert resp.json()["total_stories"] == 4
        latest = client.get("/editions/latest").json()
        companies = [item["company"] for item in latest["sections"]["fundraising"]]
        assert "VectorScale" in companies
        assert "A" not in companies


def test_edition_api_handles_database_failure_cleanly(tmp_path: Path) -> None:
    class BrokenDatabaseManager(DatabaseManager):
        def init_db(self) -> None:
            return None

        def check_connection(self) -> bool:
            return False

    broken_db = BrokenDatabaseManager("sqlite:///:memory:")
    settings = Settings(
        _env_file=None,
        DATABASE_URL="sqlite:///:memory:",
        LOG_FILE=str(tmp_path / "broken_api.log"),
    )
    app = create_app(settings=settings, db_manager=broken_db)

    with TestClient(app) as client:
        for method, path in [
            ("post", "/editions/generate"),
            ("get", "/editions/latest"),
            ("get", "/editions/edition-2026-12-10-001"),
        ]:
            resp = getattr(client, method)(path)
            assert resp.status_code == 503
            detail = resp.json()["detail"]
            assert "Traceback" not in detail

    broken_db.dispose()
