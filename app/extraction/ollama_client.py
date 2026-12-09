"""Asynchronous HTTPX client for local Qwen inference via the Ollama REST API."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import time
from typing import Any, Optional

import httpx

from app.core.exceptions import (
    ExtractionError,
    LLMResponseError,
    ModelNotFoundError,
    OllamaUnavailableError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


@dataclass
class OllamaModelStatus:
    """Health and model-availability check result for local Ollama."""

    base_url: str
    configured_model: str
    service_reachable: bool
    model_available: bool
    available_models: list[str] = field(default_factory=list)
    error_message: Optional[str] = None


@dataclass
class OllamaChatResult:
    """Structured response returned from Ollama POST /api/chat."""

    model: str
    parsed_json: dict[str, Any]
    raw_content: str
    duration_ms: float


def _strip_thinking_and_fences(raw_text: str) -> str:
    """Strip optional <think> blocks and markdown code fences before JSON decoding."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return cleaned


def _model_matches(configured: str, available: list[str]) -> bool:
    """Check whether configured model name matches any installed Ollama model tag."""
    target = configured.strip().lower()
    for name in available:
        candidate = name.strip().lower()
        if candidate == target:
            return True
        if ":" not in target and candidate == f"{target}:latest":
            return True
    return False


class OllamaClient:
    """Async HTTPX wrapper around local Ollama (/api/tags and /api/chat)."""

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:11434",
        model: str = "qwen3:8b",
        timeout: float = 180.0,
        num_ctx: int = 8192,
        think: bool = False,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.think = think
        self._external_client = http_client
        self._owned_client: Optional[httpx.AsyncClient] = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None:
            self._owned_client = httpx.AsyncClient(timeout=self.timeout)
        return self._owned_client

    async def aclose(self) -> None:
        """Close owned HTTPX client resources cleanly."""
        if self._owned_client is not None:
            await self._owned_client.aclose()
            self._owned_client = None

    async def __aenter__(self) -> "OllamaClient":
        self._get_client()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def check_service_reachable(self) -> tuple[bool, Optional[str]]:
        """Check whether the local Ollama HTTP daemon responds on /api/tags."""
        client = self._get_client()
        url = f"{self.base_url}/api/tags"
        try:
            response = await client.get(url, timeout=min(self.timeout, 10.0))
            if response.status_code == 200:
                return True, None
            return False, f"Ollama returned HTTP {response.status_code} from {url}"
        except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError) as exc:
            return False, f"Cannot reach Ollama at {self.base_url}: {type(exc).__name__}"
        except Exception as exc:
            return False, f"Unexpected error checking Ollama: {type(exc).__name__}"

    async def list_models(self) -> list[str]:
        """Return installed model identifiers reported by GET /api/tags."""
        client = self._get_client()
        url = f"{self.base_url}/api/tags"
        try:
            response = await client.get(url, timeout=min(self.timeout, 10.0))
        except httpx.TimeoutException as exc:
            raise OllamaUnavailableError(f"Timed out connecting to Ollama at {url}") from exc
        except httpx.RequestError as exc:
            raise OllamaUnavailableError(
                f"Failed to connect to Ollama at {url}: {type(exc).__name__}"
            ) from exc

        if response.status_code != 200:
            raise OllamaUnavailableError(
                f"Ollama /api/tags returned HTTP {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise LLMResponseError("Ollama /api/tags returned invalid JSON") from exc

        models = payload.get("models")
        if not isinstance(models, list):
            raise LLMResponseError("Ollama /api/tags response missing 'models' list")

        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict):
                name = entry.get("name") or entry.get("model")
                if isinstance(name, str) and name.strip():
                    names.append(name.strip())
        return names

    async def check_model_available(self, model: Optional[str] = None) -> OllamaModelStatus:
        """Check Ollama connectivity and verify that the configured Qwen model is present."""
        target_model = (model or self.model).strip()
        try:
            available = await self.list_models()
        except (OllamaUnavailableError, LLMResponseError) as exc:
            logger.warning("Ollama model availability check failed: %s", exc)
            return OllamaModelStatus(
                base_url=self.base_url,
                configured_model=target_model,
                service_reachable=False,
                model_available=False,
                available_models=[],
                error_message=str(exc),
            )

        found = _model_matches(target_model, available)
        error_msg = (
            None
            if found
            else f"Configured model {target_model!r} not found in local Ollama (installed: {available})"
        )
        return OllamaModelStatus(
            base_url=self.base_url,
            configured_model=target_model,
            service_reachable=True,
            model_available=found,
            available_models=available,
            error_message=error_msg,
        )

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        json_schema: Optional[dict[str, Any]] = None,
        model: Optional[str] = None,
        temperature: float = 0.0,
    ) -> OllamaChatResult:
        """Send a structured JSON chat completion request to local Ollama /api/chat."""
        target_model = (model or self.model).strip()
        client = self._get_client()
        url = f"{self.base_url}/api/chat"

        payload: dict[str, Any] = {
            "model": target_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "format": json_schema if json_schema is not None else "json",
            "options": {
                "temperature": temperature,
                "num_ctx": self.num_ctx,
            },
            "think": self.think,
        }

        started = time.perf_counter()
        try:
            response = await client.post(url, json=payload, timeout=self.timeout)
        except httpx.TimeoutException as exc:
            logger.error("Ollama request timed out after %.1fs for model %s", self.timeout, target_model)
            raise OllamaUnavailableError(
                f"Ollama /api/chat timed out after {self.timeout}s for model {target_model!r}"
            ) from exc
        except httpx.RequestError as exc:
            logger.error("Ollama connection failed at %s: %s", self.base_url, type(exc).__name__)
            raise OllamaUnavailableError(
                f"Unable to connect to Ollama at {self.base_url}: {type(exc).__name__}"
            ) from exc

        duration_ms = round((time.perf_counter() - started) * 1000, 2)

        if response.status_code == 404:
            detail = self._safe_extract_error(response)
            raise ModelNotFoundError(
                f"Ollama model {target_model!r} was not found: {detail}"
            )

        if response.status_code >= 400:
            detail = self._safe_extract_error(response)
            if "not found" in detail.lower() and "model" in detail.lower():
                raise ModelNotFoundError(
                    f"Ollama model {target_model!r} was not found: {detail}"
                )
            raise ExtractionError(
                f"Ollama /api/chat failed with HTTP {response.status_code}: {detail}"
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise LLMResponseError("Ollama /api/chat returned non-JSON HTTP body") from exc

        if not isinstance(body, dict):
            raise LLMResponseError("Ollama /api/chat returned unexpected JSON root type")

        if isinstance(body.get("error"), str) and body["error"].strip():
            err_text = body["error"].strip()
            if "not found" in err_text.lower():
                raise ModelNotFoundError(err_text)
            raise ExtractionError(f"Ollama returned error: {err_text}")

        message = body.get("message")
        if not isinstance(message, dict):
            raise LLMResponseError("Ollama /api/chat response missing 'message' object")

        raw_content = message.get("content")
        if not isinstance(raw_content, str) or not raw_content.strip():
            raise LLMResponseError("Ollama /api/chat returned empty model content")

        cleaned_content = _strip_thinking_and_fences(raw_content)
        if not cleaned_content:
            raise LLMResponseError("Ollama /api/chat content was empty after stripping think tags")

        try:
            parsed_json = json.loads(cleaned_content)
        except ValueError as exc:
            raise LLMResponseError(
                f"Model returned malformed JSON content: {exc}"
            ) from exc

        if not isinstance(parsed_json, dict):
            raise LLMResponseError("Model JSON output must be a top-level JSON object")

        return OllamaChatResult(
            model=str(body.get("model") or target_model),
            parsed_json=parsed_json,
            raw_content=raw_content,
            duration_ms=duration_ms,
        )

    @staticmethod
    def _safe_extract_error(response: httpx.Response) -> str:
        try:
            data = response.json()
            if isinstance(data, dict) and isinstance(data.get("error"), str):
                return data["error"].strip()
        except Exception:
            pass
        return response.text[:250].strip() or f"HTTP {response.status_code}"
