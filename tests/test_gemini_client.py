"""Tests for Google Gemini API client initialization, structured output, errors, and retries."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from google.genai import errors as genai_errors
import pytest

from app.core.exceptions import (
    ExtractionError,
    LLMConfigurationError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
    ModelNotFoundError,
)
from app.extraction.gemini_client import GeminiClient
from app.extraction.schemas import FundraisingData, RawLLMExtractionPayload


def _make_fake_response(
    *,
    text: str | None = None,
    model_version: str = "gemini-3.5-flash",
    usage_metadata: Any = None,
    response_id: str = "resp-test-1",
) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        model_version=model_version,
        usage_metadata=usage_metadata,
        response_id=response_id,
    )


def _make_fake_client(
    *,
    get_model_side_effect: Any = None,
    generate_side_effect: Any = None,
) -> MagicMock:
    aio_models = MagicMock()
    aio_models.get = AsyncMock(side_effect=get_model_side_effect)
    aio_models.generate_content = AsyncMock(side_effect=generate_side_effect)

    aio = MagicMock()
    aio.models = aio_models
    aio.aclose = AsyncMock(return_value=None)

    sdk_client = MagicMock()
    sdk_client.aio = aio
    return sdk_client


async def test_gemini_client_initialization_and_missing_api_key() -> None:
    client = GeminiClient(api_key="", model="gemini-3.5-flash", timeout=30.0, max_retries=2)
    assert client.api_key is None
    assert client.model == "gemini-3.5-flash"

    probe = await client.check_model_available()
    assert probe.status_state == "config_error"
    assert probe.api_key_configured is False
    assert probe.service_reachable is False
    assert "GEMINI_API_KEY" in (probe.error_message or "")

    with pytest.raises(LLMConfigurationError, match="GEMINI_API_KEY"):
        await client.chat_json("sys", "user")


async def test_gemini_successful_structured_extraction_and_pydantic_validation() -> None:
    valid_json = (
        '{"category": "FUNDRAISING", "confidence": 0.94, "reasoning": "Explicit funding report.", '
        '"extracted_data": {"company": "Acme", "round": "Seed", "amount": "$5M", '
        '"investors": ["Sequoia"], "summary": "Acme raised $5M seed funding."}}'
    )
    fake_sdk = _make_fake_client(
        get_model_side_effect=lambda **_kw: SimpleNamespace(name="models/gemini-3.5-flash"),
        generate_side_effect=lambda **_kw: _make_fake_response(text=valid_json),
    )

    async with GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        genai_client=fake_sdk,
    ) as client:
        status = await client.check_model_available()
        assert status.status_state == "gemini_live"
        assert status.service_reachable is True
        assert status.model_available is True

        result = await client.chat_json(
            "sys prompt",
            "user prompt",
            json_schema={"type": "object"},
        )
        assert result.model == "gemini-3.5-flash"
        assert result.parsed_json["category"] == "FUNDRAISING"

        # Verify GenerateContent structured JSON output options
        call_kwargs = fake_sdk.aio.models.generate_content.call_args.kwargs
        assert call_kwargs["config"].response_mime_type == "application/json"
        assert call_kwargs["config"].response_json_schema == {"type": "object"}
        assert call_kwargs["config"].system_instruction == "sys prompt"

        validated = RawLLMExtractionPayload.model_validate(result.parsed_json).validate_typed_data()
        assert isinstance(validated, FundraisingData)
        assert validated.company == "Acme"


async def test_gemini_invalid_malformed_and_empty_responses() -> None:
    fake_bad_json = _make_fake_client(
        generate_side_effect=lambda **_kw: _make_fake_response(text="{broken json"),
    )
    client_bad = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        max_retries=2,
        genai_client=fake_bad_json,
    )
    with pytest.raises(LLMResponseError, match="malformed JSON"):
        await client_bad.chat_json("sys", "user")
    assert fake_bad_json.aio.models.generate_content.call_count == 1  # No futile retries on bad JSON

    fake_empty = _make_fake_client(
        generate_side_effect=lambda **_kw: _make_fake_response(text="   "),
    )
    client_empty = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        max_retries=2,
        genai_client=fake_empty,
    )
    with pytest.raises(LLMResponseError, match="empty response"):
        await client_empty.chat_json("sys", "user")


async def test_gemini_timeout_and_exponential_backoff_retries() -> None:
    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    fake_timeout = _make_fake_client(
        generate_side_effect=asyncio.TimeoutError("Request timed out"),
    )
    client = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        timeout=5.0,
        max_retries=2,
        backoff_seconds=0.5,
        genai_client=fake_timeout,
    )

    with patch("app.extraction.gemini_client.asyncio.sleep", side_effect=fake_sleep):
        with pytest.raises(LLMTimeoutError, match="timed out"):
            await client.chat_json("sys", "user")

    assert fake_timeout.aio.models.generate_content.call_count == 3  # initial + 2 retries
    assert sleep_delays == [0.5, 1.0]


async def test_gemini_rate_limit_retries_and_transient_recovery() -> None:
    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    rate_err = genai_errors.ClientError(
        429,
        {"error": {"code": 429, "message": "Resource exhausted", "status": "RESOURCE_EXHAUSTED"}},
    )

    # Case 1: Exhausts rate limit retries -> LLMRateLimitError
    fake_429 = _make_fake_client(generate_side_effect=rate_err)
    client_429 = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        max_retries=2,
        backoff_seconds=1.0,
        genai_client=fake_429,
    )
    with patch("app.extraction.gemini_client.asyncio.sleep", side_effect=fake_sleep):
        with pytest.raises(LLMRateLimitError):
            await client_429.chat_json("sys", "user")
    assert fake_429.aio.models.generate_content.call_count == 3
    assert sleep_delays == [1.0, 2.0]

    # Case 2: Transient 429 on first try succeeds on retry without dropping data
    sleep_delays.clear()
    calls = 0

    async def _recover_on_second(**_kw: Any) -> SimpleNamespace:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise rate_err
        return _make_fake_response(
            text='{"category": "IRRELEVANT", "confidence": 0.9, "reasoning": "Off-topic", "extracted_data": null}'
        )

    fake_recover = _make_fake_client(generate_side_effect=_recover_on_second)
    client_recover = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        max_retries=2,
        backoff_seconds=0.25,
        genai_client=fake_recover,
    )
    with patch("app.extraction.gemini_client.asyncio.sleep", side_effect=fake_sleep):
        res = await client_recover.chat_json("sys", "user")
    assert res.parsed_json["category"] == "IRRELEVANT"
    assert calls == 2
    assert sleep_delays == [0.25]


async def test_gemini_model_not_found_and_auth_error_fail_fast() -> None:
    not_found_err = genai_errors.ClientError(
        404,
        {"error": {"code": 404, "message": "Model not found", "status": "NOT_FOUND"}},
    )
    fake_404 = _make_fake_client(
        get_model_side_effect=not_found_err,
        generate_side_effect=not_found_err,
    )
    client = GeminiClient(
        api_key="test-key",
        model="gemini-nonexistent",
        max_retries=3,
        genai_client=fake_404,
    )
    probe = await client.check_model_available()
    assert probe.status_state == "api_error"
    assert probe.service_reachable is True
    assert probe.model_available is False

    with pytest.raises(ModelNotFoundError):
        await client.chat_json("sys", "user")
    assert fake_404.aio.models.generate_content.call_count == 1  # No retry on 404

    auth_err = genai_errors.ClientError(
        401,
        {"error": {"code": 401, "message": "API key not valid", "status": "UNAUTHENTICATED"}},
    )
    fake_401 = _make_fake_client(get_model_side_effect=auth_err, generate_side_effect=auth_err)
    client_401 = GeminiClient(
        api_key="bad-key-secret",
        model="gemini-3.5-flash",
        max_retries=3,
        genai_client=fake_401,
    )
    probe_401 = await client_401.check_model_available()
    assert probe_401.status_state == "config_error"
    assert "bad-key-secret" not in (probe_401.error_message or "")

    with pytest.raises(LLMConfigurationError) as exc_info:
        await client_401.chat_json("sys", "user")
    assert "bad-key-secret" not in str(exc_info.value)
    assert isinstance(exc_info.value, ExtractionError)
    assert fake_401.aio.models.generate_content.call_count == 1


async def test_gemini_connection_error_retries() -> None:
    fake_conn = _make_fake_client(
        generate_side_effect=httpx.ConnectError("Connection reset", request=MagicMock())
    )
    client = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        max_retries=1,
        backoff_seconds=0.0,
        genai_client=fake_conn,
    )
    with pytest.raises(ExtractionError, match="Network error contacting Gemini API"):
        await client.chat_json("sys", "user")
    assert fake_conn.aio.models.generate_content.call_count == 2


async def test_gemini_usage_metadata_capture_and_preservation() -> None:
    valid_json = '{"category": "IRRELEVANT", "confidence": 0.9, "reasoning": "Off-topic", "extracted_data": null}'
    sdk_usage = SimpleNamespace(
        prompt_token_count=320,
        candidates_token_count=48,
        total_token_count=418,
        thoughts_token_count=50,
        cached_content_token_count=128,
        traffic_type="ON_DEMAND",
    )
    fake_sdk = _make_fake_client(
        generate_side_effect=lambda **_kw: _make_fake_response(
            text=valid_json,
            model_version="gemini-3.5-flash-001",
            usage_metadata=sdk_usage,
            response_id="resp-usage-123",
        )
    )
    async with GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        genai_client=fake_sdk,
    ) as client:
        res = await client.chat_json("sys", "user")

    assert res.usage.usage_source == "api_metadata"
    assert res.usage.prompt_token_count == 320
    assert res.usage.candidates_token_count == 48
    assert res.usage.total_token_count == 418
    assert res.usage.thoughts_token_count == 50
    assert res.usage.cached_content_token_count == 128
    assert res.usage.raw_metadata is not None
    assert res.usage.raw_metadata["traffic_type"] == "ON_DEMAND"
    assert res.response_metadata is not None
    assert res.response_metadata["response_id"] == "resp-usage-123"
    assert res.response_metadata["usage_metadata"]["prompt_token_count"] == 320


async def test_gemini_missing_usage_metadata_falls_back_to_labeled_estimate() -> None:
    valid_json = '{"category": "IRRELEVANT", "confidence": 0.85, "reasoning": "Off-topic", "extracted_data": null}'
    fake_sdk = _make_fake_client(
        generate_side_effect=lambda **_kw: _make_fake_response(
            text=valid_json,
            usage_metadata=None,
        )
    )
    async with GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        genai_client=fake_sdk,
    ) as client:
        res = await client.chat_json("System prompt text", "User article payload text")

    assert res.usage.usage_source == "estimated"
    assert res.usage.prompt_token_count is not None and res.usage.prompt_token_count > 0
    assert res.usage.candidates_token_count is not None and res.usage.candidates_token_count > 0
    assert res.usage.total_token_count == (
        res.usage.prompt_token_count + res.usage.candidates_token_count
    )
    assert res.usage.thoughts_token_count is None
    assert res.usage.cached_content_token_count is None
    assert res.usage.raw_metadata is None


async def test_gemini_daily_quota_rate_limit_fails_fast() -> None:
    daily_err = genai_errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": "GenerateRequestsPerDayPerProjectPerModel-FreeTier limit exceeded.",
                "status": "RESOURCE_EXHAUSTED",
            }
        },
    )
    fake_daily = _make_fake_client(generate_side_effect=daily_err)
    client = GeminiClient(
        api_key="test-key",
        model="gemini-3.5-flash",
        max_retries=3,
        backoff_seconds=0.1,
        genai_client=fake_daily,
    )
    with pytest.raises(LLMRateLimitError, match="daily quota exhausted"):
        await client.chat_json("sys", "user")
    assert fake_daily.aio.models.generate_content.call_count == 1  # Fails fast without wasting retries
