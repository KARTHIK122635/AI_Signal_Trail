"""Asynchronous Google Gemini API client using the official google-genai SDK."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import re
import time
from typing import Any, Literal, Optional

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.core.exceptions import (
    ExtractionError,
    LLMConfigurationError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
    ModelNotFoundError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)

_CODE_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)

GeminiStatusState = Literal["gemini_live", "config_error", "api_error"]


@dataclass
class GeminiModelStatus:
    """Health and model-availability check result for Google Gemini API."""

    provider: str
    configured_model: str
    api_key_configured: bool
    service_reachable: bool
    model_available: bool
    status_state: GeminiStatusState
    error_message: Optional[str] = None


@dataclass
class GeminiUsageMetadata:
    """Normalized token usage metrics captured from a Gemini generate_content response."""

    prompt_token_count: Optional[int] = None
    candidates_token_count: Optional[int] = None
    total_token_count: Optional[int] = None
    thoughts_token_count: Optional[int] = None
    cached_content_token_count: Optional[int] = None
    usage_source: Literal["api_metadata", "estimated", "unavailable"] = "unavailable"
    raw_metadata: Optional[dict[str, Any]] = None


@dataclass
class GeminiChatResult:
    """Structured JSON extraction response returned from Google Gemini."""

    model: str
    parsed_json: dict[str, Any]
    raw_content: str
    duration_ms: float
    usage: GeminiUsageMetadata = field(default_factory=GeminiUsageMetadata)
    response_metadata: Optional[dict[str, Any]] = None


def _strip_code_fences(raw_text: str) -> str:
    """Remove accidental Markdown JSON fences before strict JSON parsing."""
    cleaned = raw_text.strip()
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return cleaned


def _extract_response_text(response: Any) -> str:
    """Extract final textual output from a Gemini GenerateContentResponse object."""
    text = getattr(response, "text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()
    return ""


def _to_opt_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return max(0, value)
    return None


def _get_field(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _serialize_metadata_object(obj: Any) -> Optional[dict[str, Any]]:
    """Convert SDK response metadata object or namespace to a JSON-safe dict."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return dict(obj)
    model_dump = getattr(obj, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump(mode="json", exclude_none=True)
            if isinstance(dumped, dict):
                return dumped
        except Exception:
            pass
    try:
        raw_vars = vars(obj)
    except TypeError:
        return {"value": str(obj)}
    serialized: dict[str, Any] = {}
    for key, val in raw_vars.items():
        if key.startswith("_") or callable(val):
            continue
        if isinstance(val, (str, int, float, bool, list, dict)) or val is None:
            serialized[key] = val
        else:
            nested = _serialize_metadata_object(val)
            serialized[key] = nested if nested is not None else str(val)
    return serialized or None


def _extract_response_metadata(response: Any) -> Optional[dict[str, Any]]:
    """Preserve non-text response metadata such as response_id, model_version, and usage_metadata."""
    if response is None:
        return None
    meta: dict[str, Any] = {}
    for key in ("response_id", "model_version", "create_time"):
        val = getattr(response, key, None)
        if val is not None:
            meta[key] = val if isinstance(val, (str, int, float, bool)) else str(val)
    for key in ("usage_metadata", "prompt_feedback"):
        val = getattr(response, key, None)
        if val is not None:
            meta[key] = _serialize_metadata_object(val)
    return meta or None


def _extract_usage_metadata(
    response: Any,
    *,
    system_prompt: str,
    user_prompt: str,
    raw_content: str,
) -> GeminiUsageMetadata:
    """Capture official Gemini usage_metadata or compute a clearly marked character estimate."""
    usage_obj = getattr(response, "usage_metadata", None)
    raw_meta = _serialize_metadata_object(usage_obj)

    prompt_tokens = _to_opt_int(_get_field(usage_obj, "prompt_token_count"))
    candidates_tokens = _to_opt_int(_get_field(usage_obj, "candidates_token_count"))
    total_tokens = _to_opt_int(_get_field(usage_obj, "total_token_count"))
    thoughts_tokens = _to_opt_int(_get_field(usage_obj, "thoughts_token_count"))
    cached_tokens = _to_opt_int(_get_field(usage_obj, "cached_content_token_count"))

    if (
        prompt_tokens is not None
        or candidates_tokens is not None
        or total_tokens is not None
    ):
        resolved_total = (
            total_tokens
            if total_tokens is not None
            else ((prompt_tokens or 0) + (candidates_tokens or 0) + (thoughts_tokens or 0))
        )
        return GeminiUsageMetadata(
            prompt_token_count=prompt_tokens,
            candidates_token_count=candidates_tokens,
            total_token_count=resolved_total,
            thoughts_token_count=thoughts_tokens,
            cached_content_token_count=cached_tokens,
            usage_source="api_metadata",
            raw_metadata=raw_meta,
        )

    # Documented ~4 chars/token approximation when API omits usage_metadata
    combined_prompt = f"{system_prompt}\n{user_prompt}".strip()
    est_input = max(1, (len(combined_prompt) + 3) // 4) if combined_prompt else 0
    est_output = max(1, (len(raw_content) + 3) // 4) if raw_content else 0
    return GeminiUsageMetadata(
        prompt_token_count=est_input,
        candidates_token_count=est_output,
        total_token_count=est_input + est_output,
        thoughts_token_count=None,
        cached_content_token_count=None,
        usage_source="estimated",
        raw_metadata=raw_meta,
    )


def _extract_status_code(exc: Exception) -> Optional[int]:
    """Read HTTP status code safely from both standard and Interactions SDK errors."""
    for attr in ("code", "status_code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and val > 0:
            return val
    response = getattr(exc, "response", None)
    if response is not None:
        code = getattr(response, "status_code", None)
        if isinstance(code, int) and code > 0:
            return code
    return None


def _safe_error_summary(exc: Exception) -> str:
    """Summarize SDK exceptions without echoing URLs or API keys."""
    code = _extract_status_code(exc)
    msg = getattr(exc, "message", None) or str(exc)
    clean_msg = " ".join(str(msg).split())[:300]
    if code is not None:
        return f"HTTP {code}: {clean_msg}" if clean_msg else f"HTTP {code}"
    return f"{type(exc).__name__}: {clean_msg}" if clean_msg else type(exc).__name__


class GeminiClient:
    """Async Google Gemini client wrapping `google-genai` GenerateContent & Model APIs."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: str = "gemini-3.5-flash",
        timeout: float = 60.0,
        max_retries: int = 3,
        backoff_seconds: float = 1.0,
        genai_client: Optional[Any] = None,
    ) -> None:
        self.api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self.model = model.strip()
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self.backoff_seconds = max(0.0, float(backoff_seconds))
        self._external_client = genai_client
        self._owned_client: Optional[Any] = None

    def _require_client(self) -> Any:
        """Return active SDK client, failing fast with clear config error if key missing."""
        if self._external_client is not None:
            return self._external_client
        if not self.api_key:
            raise LLMConfigurationError(
                "GEMINI_API_KEY is missing or empty. Set GEMINI_API_KEY in .env to run Gemini live mode."
            )
        if self._owned_client is None:
            http_options = genai_types.HttpOptions(
                timeout=int(max(1.0, self.timeout) * 1000),
                retry_options=genai_types.HttpRetryOptions(attempts=1),
            )
            self._owned_client = genai.Client(api_key=self.api_key, http_options=http_options)
        return self._owned_client

    async def aclose(self) -> None:
        """Close owned async SDK transport resources cleanly."""
        if self._owned_client is not None:
            aio = getattr(self._owned_client, "aio", None)
            if aio is not None and hasattr(aio, "aclose"):
                await aio.aclose()
            self._owned_client = None

    async def __aenter__(self) -> "GeminiClient":
        if self._external_client is not None or self.api_key:
            self._require_client()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def check_model_available(self, model: Optional[str] = None) -> GeminiModelStatus:
        """Verify API key validity and configured Gemini model availability cleanly without billing tokens."""
        target_model = (model or self.model).strip()
        key_configured = bool(self.api_key)

        if self._external_client is None and not key_configured:
            return GeminiModelStatus(
                provider="gemini",
                configured_model=target_model,
                api_key_configured=False,
                service_reachable=False,
                model_available=False,
                status_state="config_error",
                error_message="GEMINI_API_KEY is missing or empty.",
            )

        try:
            client = self._require_client()
            probe_timeout = min(self.timeout, 15.0)
            await asyncio.wait_for(
                client.aio.models.get(model=target_model),
                timeout=probe_timeout,
            )
            return GeminiModelStatus(
                provider="gemini",
                configured_model=target_model,
                api_key_configured=key_configured or self._external_client is not None,
                service_reachable=True,
                model_available=True,
                status_state="gemini_live",
                error_message=None,
            )
        except LLMConfigurationError as exc:
            return GeminiModelStatus(
                provider="gemini",
                configured_model=target_model,
                api_key_configured=False,
                service_reachable=False,
                model_available=False,
                status_state="config_error",
                error_message=str(exc),
            )
        except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException):
            return GeminiModelStatus(
                provider="gemini",
                configured_model=target_model,
                api_key_configured=key_configured or self._external_client is not None,
                service_reachable=False,
                model_available=False,
                status_state="api_error",
                error_message=f"Timed out verifying Gemini model {target_model!r}.",
            )
        except genai_errors.APIError as exc:
            code = _extract_status_code(exc)
            summary = _safe_error_summary(exc)
            logger.warning("Gemini model probe failed for %r: %s", target_model, summary)
            if code in {401, 403} or "api key" in summary.lower():
                return GeminiModelStatus(
                    provider="gemini",
                    configured_model=target_model,
                    api_key_configured=key_configured,
                    service_reachable=True,
                    model_available=False,
                    status_state="config_error",
                    error_message="Gemini API authentication failed. Verify GEMINI_API_KEY.",
                )
            if code == 404:
                return GeminiModelStatus(
                    provider="gemini",
                    configured_model=target_model,
                    api_key_configured=key_configured or self._external_client is not None,
                    service_reachable=True,
                    model_available=False,
                    status_state="api_error",
                    error_message=f"Gemini model {target_model!r} was not found or is not enabled.",
                )
            return GeminiModelStatus(
                provider="gemini",
                configured_model=target_model,
                api_key_configured=key_configured or self._external_client is not None,
                service_reachable=False,
                model_available=False,
                status_state="api_error",
                error_message=f"Gemini API probe error: {summary}",
            )
        except Exception as exc:
            summary = _safe_error_summary(exc)
            logger.warning("Unexpected Gemini probe failure: %s", summary)
            return GeminiModelStatus(
                provider="gemini",
                configured_model=target_model,
                api_key_configured=key_configured or self._external_client is not None,
                service_reachable=False,
                model_available=False,
                status_state="api_error",
                error_message=f"Gemini service check failed: {summary}",
            )

    def _classify_and_wrap_error(self, exc: Exception, target_model: str) -> tuple[bool, ExtractionError]:
        """Return (is_retriable, mapped_application_error) without leaking secrets."""
        if isinstance(exc, (LLMConfigurationError, LLMResponseError, ModelNotFoundError)):
            return False, exc

        if isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
            return True, LLMTimeoutError(
                f"Gemini API request timed out after {self.timeout:.1f}s for model {target_model!r}."
            )

        if isinstance(exc, genai_errors.APIError):
            code = _extract_status_code(exc)
            summary = _safe_error_summary(exc)
            if code == 429:
                full_err = str(exc).lower()
                if (
                    "perday" in full_err
                    or "requests per day" in full_err
                    or "generaterequestsperday" in full_err
                ):
                    return False, LLMRateLimitError(
                        f"Gemini API daily quota exhausted: {summary}"
                    )
                return True, LLMRateLimitError(
                    f"Gemini API rate limit exceeded: {summary}"
                )
            if code in {401, 403} or "api key" in summary.lower():
                return False, LLMConfigurationError(
                    "Gemini API authentication failed. Verify GEMINI_API_KEY."
                )
            if code == 404:
                return False, ModelNotFoundError(
                    f"Configured Gemini model {target_model!r} was not found."
                )
            if code is not None and code >= 500:
                return True, LLMUnavailableError(f"Gemini transient server error: {summary}")
            return False, ExtractionError(f"Gemini API rejected request: {summary}")

        if isinstance(exc, (httpx.RequestError, OSError)):
            return True, LLMUnavailableError(f"Network error contacting Gemini API: {_safe_error_summary(exc)}")

        return False, ExtractionError(f"Unexpected Gemini error: {_safe_error_summary(exc)}")

    async def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        json_schema: Optional[dict[str, Any]] = None,
        model: Optional[str] = None,
    ) -> GeminiChatResult:
        """Invoke Gemini generate_content API with strict JSON schema output and bounded retries."""
        target_model = (model or self.model).strip()
        client = self._require_client()

        config = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_json_schema=json_schema,
        )

        t0 = time.perf_counter()
        last_error: Optional[ExtractionError] = None

        for attempt in range(self.max_retries + 1):
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=target_model,
                        contents=user_prompt,
                        config=config,
                    ),
                    timeout=self.timeout + 5.0,
                )
            except Exception as exc:
                retriable, mapped = self._classify_and_wrap_error(exc, target_model)
                last_error = mapped
                if retriable and attempt < self.max_retries:
                    delay = self.backoff_seconds * (2**attempt)
                    logger.warning(
                        "Transient Gemini failure (%s); retrying in %.2fs (attempt %d/%d)",
                        type(mapped).__name__,
                        delay,
                        attempt + 1,
                        self.max_retries,
                    )
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                raise mapped from exc

            raw_content = _extract_response_text(response)
            if not raw_content:
                raise LLMResponseError("Gemini returned an empty response body.")

            cleaned = _strip_code_fences(raw_content)
            try:
                parsed = json.loads(cleaned)
            except json.JSONDecodeError as exc:
                raise LLMResponseError(
                    f"Gemini returned malformed JSON content: {exc}"
                ) from exc

            if not isinstance(parsed, dict):
                raise LLMResponseError(
                    f"Gemini returned {type(parsed).__name__}; expected JSON object."
                )

            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            actual_model = str(getattr(response, "model_version", None) or target_model)
            usage = _extract_usage_metadata(
                response,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                raw_content=raw_content,
            )
            response_meta = _extract_response_metadata(response)
            logger.info(
                "Gemini extraction completed (model=%s, attempts=%d, duration_ms=%.1f, "
                "usage_source=%s, input_tokens=%s, output_tokens=%s, total_tokens=%s)",
                actual_model,
                attempt + 1,
                elapsed_ms,
                usage.usage_source,
                usage.prompt_token_count,
                usage.candidates_token_count,
                usage.total_token_count,
            )
            return GeminiChatResult(
                model=actual_model,
                parsed_json=parsed,
                raw_content=raw_content,
                duration_ms=elapsed_ms,
                usage=usage,
                response_metadata=response_meta,
            )

        assert last_error is not None
        raise last_error
