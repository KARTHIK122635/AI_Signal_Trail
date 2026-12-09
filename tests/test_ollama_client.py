"""Tests for local Ollama client connectivity, error handling, and structured JSON parsing."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.core.exceptions import (
    ExtractionError,
    LLMResponseError,
    ModelNotFoundError,
    OllamaUnavailableError,
)
from app.extraction.ollama_client import OllamaClient


@respx.mock
async def test_ollama_successful_connection_and_chat_json() -> None:
    respx.get("http://localhost:11434/api/tags").mock(
        return_value=httpx.Response(
            200,
            json={"models": [{"name": "qwen3:8b"}, {"name": "qwen3:4b"}]},
        )
    )
    respx.post("http://localhost:11434/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={
                "model": "qwen3:8b",
                "message": {
                    "role": "assistant",
                    "content": '<think>checking facts</think>{"category": "FUNDRAISING", "confidence": 0.9, "reasoning": "ok", "extracted_data": {"company": "Acme", "round": "Seed", "amount": "$5M", "investors": [], "summary": "Acme raised $5M."}}',
                },
            },
        )
    )

    async with OllamaClient(base_url="http://localhost:11434", model="qwen3:8b") as client:
        status = await client.check_model_available()
        assert status.service_reachable is True
        assert status.model_available is True
        assert "qwen3:8b" in status.available_models

        result = await client.chat_json("sys", "user")
        assert result.model == "qwen3:8b"
        assert result.parsed_json["category"] == "FUNDRAISING"
        assert result.parsed_json["extracted_data"]["company"] == "Acme"


@respx.mock
async def test_ollama_model_unavailable_detected_and_chat_raises_model_not_found() -> None:
    respx.get("http://localhost:11434/api/tags").mock(
        return_value=httpx.Response(200, json={"models": [{"name": "llama3:8b"}]})
    )
    respx.post("http://localhost:11434/api/chat").mock(
        return_value=httpx.Response(404, json={"error": "model 'qwen3:8b' not found"})
    )

    async with OllamaClient(base_url="http://localhost:11434", model="qwen3:8b") as client:
        status = await client.check_model_available()
        assert status.service_reachable is True
        assert status.model_available is False
        assert "not found" in (status.error_message or "")

        with pytest.raises(ModelNotFoundError):
            await client.chat_json("sys", "user")


@respx.mock
async def test_ollama_service_unavailable_and_timeout() -> None:
    respx.get("http://localhost:11434/api/tags").mock(
        side_effect=httpx.ConnectError("Connection refused")
    )
    respx.post("http://localhost:11434/api/chat").mock(
        side_effect=httpx.ReadTimeout("Timed out")
    )

    async with OllamaClient(base_url="http://localhost:11434", model="qwen3:8b", timeout=5.0) as client:
        reachable, err = await client.check_service_reachable()
        assert reachable is False
        assert err is not None

        status = await client.check_model_available()
        assert status.service_reachable is False
        assert status.model_available is False

        with pytest.raises(OllamaUnavailableError, match="timed out"):
            await client.chat_json("sys", "user")


@respx.mock
async def test_ollama_invalid_malformed_and_empty_responses() -> None:
    client = OllamaClient(base_url="http://localhost:11434", model="qwen3:8b")

    # 1. Non-JSON HTTP 500 error
    respx.post("http://localhost:11434/api/chat").mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )
    with pytest.raises(ExtractionError):
        await client.chat_json("sys", "user")

    # 2. Malformed JSON inside message.content
    respx.post("http://localhost:11434/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={"model": "qwen3:8b", "message": {"content": "{not valid json"}},
        )
    )
    with pytest.raises(LLMResponseError, match="malformed JSON"):
        await client.chat_json("sys", "user")

    # 3. Empty model content
    respx.post("http://localhost:11434/api/chat").mock(
        return_value=httpx.Response(
            200,
            json={"model": "qwen3:8b", "message": {"content": "   "}},
        )
    )
    with pytest.raises(LLMResponseError, match="empty"):
        await client.chat_json("sys", "user")

    await client.aclose()
