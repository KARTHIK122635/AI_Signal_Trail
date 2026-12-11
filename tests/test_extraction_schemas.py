"""Tests for Phase 2 category schemas, common extraction record, and strict validation."""

from __future__ import annotations

from pydantic import ValidationError
import pytest

from app.extraction.schemas import (
    CompanySpotlightData,
    ExtractedStoryRecord,
    ExtractionCategory,
    FundraisingData,
    RawLLMExtractionPayload,
    StartupsHiringData,
    TalentLeadershipMovesData,
)


def test_valid_four_category_schemas_and_missing_optional_fields() -> None:
    fund = RawLLMExtractionPayload.model_validate(
        {
            "category": "FUNDRAISING",
            "confidence": 0.92,
            "extracted_data": {
                "company": "Example AI",
                "round": "Series B",
                "amount": None,
                "investors": [],
                "summary": "Example AI announced a Series B round.",
            },
        }
    ).validate_typed_data()
    assert isinstance(fund, FundraisingData)
    assert fund.amount is None
    assert fund.investors == []

    talent = RawLLMExtractionPayload.model_validate(
        {
            "category": "TALENT_LEADERSHIP_MOVES",
            "confidence": 0.88,
            "extracted_data": {
                "person": "Example Person",
                "previous_role": None,
                "new_role": "CTO at Company B",
                "summary": "Company B appointed a new CTO.",
            },
        }
    ).validate_typed_data()
    assert isinstance(talent, TalentLeadershipMovesData)
    assert talent.previous_role is None

    hiring = RawLLMExtractionPayload.model_validate(
        {
            "category": "STARTUPS_HIRING",
            "confidence": 0.85,
            "extracted_data": {
                "company": "Example Startup",
                "stage": None,
                "notable_roles": ["ML Engineer", "Backend Engineer"],
                "apply_or_source_url": "https://example.com/careers",
            },
        }
    ).validate_typed_data()
    assert isinstance(hiring, StartupsHiringData)
    assert hiring.stage is None

    spotlight = RawLLMExtractionPayload.model_validate(
        {
            "category": "COMPANY_SPOTLIGHT",
            "confidence": 0.87,
            "extracted_data": {
                "company": "Anthropic",
                "what_they_do": "Develops Claude AI models with safety guardrails.",
                "why_it_matters": "Establishes safety policies against offensive encryption probing.",
            },
        }
    ).validate_typed_data()
    assert isinstance(spotlight, CompanySpotlightData)


def test_invalid_category_incorrect_types_and_malformed_payload_rejected() -> None:
    with pytest.raises(ValidationError):
        RawLLMExtractionPayload.model_validate(
            {"category": "CRYPTO_MEMES", "confidence": 0.8, "extracted_data": {}}
        )

    with pytest.raises(ValidationError):
        RawLLMExtractionPayload.model_validate(
            {
                "category": "FUNDRAISING",
                "confidence": 0.9,
                "extracted_data": {
                    "company": "Acme",
                    "investors": "NotAList",
                    "summary": "Raised funds.",
                },
            }
        ).validate_typed_data()

    with pytest.raises(ValueError):
        RawLLMExtractionPayload.model_validate(
            {"category": "FUNDRAISING", "confidence": 0.9, "extracted_data": None}
        ).validate_typed_data()

    with pytest.raises(ValidationError):
        ExtractedStoryRecord(
            story_cluster_id="cluster-1",
            category=ExtractionCategory.FUNDRAISING,
            extracted_data=None,
            source_urls=["not-a-url"],
            confidence=0.9,
            needs_review=False,
            extraction_model="gemini-3.5-flash",
        )
