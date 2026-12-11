"""Synchronous HTTPX client communicating exclusively with the FastAPI backend."""

from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from frontend.config import get_frontend_config


class BackendAPIError(Exception):
    """Structured client error raised when the FastAPI backend is unreachable or returns an error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        is_connection_error: bool = False,
        is_timeout: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.is_connection_error = is_connection_error
        self.is_timeout = is_timeout


class BackendAPIClient:
    """Reusable HTTPX wrapper around all AI News Intelligence FastAPI endpoints."""

    def __init__(
        self,
        *,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        ingestion_timeout: Optional[float] = None,
        extraction_timeout: Optional[float] = None,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        cfg = get_frontend_config()
        self.base_url = (base_url or cfg.backend_url).rstrip("/")
        self.timeout = cfg.request_timeout if timeout is None else timeout
        self.ingestion_timeout = (
            cfg.ingestion_timeout if ingestion_timeout is None else ingestion_timeout
        )
        self.extraction_timeout = (
            cfg.extraction_timeout if extraction_timeout is None else extraction_timeout
        )
        self._external_client = http_client

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
        allow_404: bool = False,
    ) -> Optional[dict[str, Any]]:
        url = f"{self.base_url}{path}"
        eff_timeout = self.timeout if timeout is None else timeout

        try:
            if self._external_client is not None:
                resp = self._external_client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    timeout=eff_timeout,
                )
            else:
                with httpx.Client(timeout=eff_timeout) as client:
                    resp = client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                    )
        except httpx.TimeoutException as exc:
            raise BackendAPIError(
                f"Request to {path} timed out after {eff_timeout:.0f}s.",
                is_timeout=True,
            ) from exc
        except httpx.RequestError as exc:
            raise BackendAPIError(
                f"Cannot reach FastAPI backend at {self.base_url} ({type(exc).__name__}).",
                is_connection_error=True,
            ) from exc

        if allow_404 and resp.status_code == 404:
            return None

        if resp.status_code >= 400:
            detail = self._extract_error_detail(resp)
            raise BackendAPIError(
                detail,
                status_code=resp.status_code,
            )

        try:
            payload = resp.json()
        except ValueError as exc:
            raise BackendAPIError(
                f"Backend endpoint {path} returned invalid JSON.",
                status_code=resp.status_code,
            ) from exc

        if not isinstance(payload, dict):
            raise BackendAPIError(
                f"Unexpected response format from {path}.",
                status_code=resp.status_code,
            )
        return payload

    @staticmethod
    def _extract_error_detail(resp: httpx.Response) -> str:
        try:
            body = resp.json()
            if isinstance(body, dict) and body.get("detail"):
                return str(body["detail"])
        except ValueError:
            pass
        return f"Backend returned HTTP {resp.status_code}."

    def measure_health(self) -> tuple[bool, Optional[dict[str, Any]], Optional[float], Optional[str]]:
        """Check GET /health and measure round-trip latency in milliseconds cleanly."""
        t0 = time.perf_counter()
        try:
            data = self._request("GET", "/health", timeout=min(self.timeout, 5.0))
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return True, data, elapsed_ms, None
        except BackendAPIError as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            return False, None, elapsed_ms, exc.message

    def get_system_status(self, *, check_llm: bool = True) -> dict[str, Any]:
        result = self._request(
            "GET",
            "/system/status",
            params={"check_llm": str(check_llm).lower()},
        )
        assert result is not None
        return result

    def get_sources(self) -> dict[str, Any]:
        result = self._request("GET", "/sources")
        assert result is not None
        return result

    def get_articles(self, *, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        result = self._request(
            "GET",
            "/articles",
            params={"limit": limit, "offset": offset},
        )
        assert result is not None
        return result

    def trigger_ingestion(self) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/ingestion/run",
            timeout=self.ingestion_timeout,
        )
        assert result is not None
        return result

    def get_scheduler_status(self) -> dict[str, Any]:
        result = self._request("GET", "/scheduler/status")
        assert result is not None
        return result

    def start_scheduler(self) -> dict[str, Any]:
        result = self._request("POST", "/scheduler/start")
        assert result is not None
        return result

    def pause_scheduler(self) -> dict[str, Any]:
        result = self._request("POST", "/scheduler/pause")
        assert result is not None
        return result

    def resume_scheduler(self) -> dict[str, Any]:
        result = self._request("POST", "/scheduler/resume")
        assert result is not None
        return result

    def stop_scheduler(self) -> dict[str, Any]:
        result = self._request("POST", "/scheduler/stop")
        assert result is not None
        return result

    def run_scheduler_now(self) -> dict[str, Any]:
        result = self._request(
            "POST",
            "/scheduler/run-now",
            timeout=self.ingestion_timeout,
        )
        assert result is not None
        return result

    def get_extractions(
        self,
        *,
        category: Optional[str] = None,
        review_status: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if category:
            params["category"] = category
        if review_status:
            params["review_status"] = review_status
        result = self._request("GET", "/extractions", params=params)
        assert result is not None
        return result

    def trigger_extraction(
        self,
        *,
        force_reprocess: bool = False,
        mock_mode: Optional[bool] = None,
        limit: Optional[int] = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"force_reprocess": force_reprocess}
        if mock_mode is not None:
            body["mock_mode"] = mock_mode
        if limit is not None:
            body["limit"] = limit
        result = self._request(
            "POST",
            "/extraction/run",
            json_body=body,
            timeout=self.extraction_timeout,
        )
        assert result is not None
        return result

    def list_editions(self, *, limit: int = 50) -> dict[str, Any]:
        result = self._request("GET", "/editions", params={"limit": limit})
        assert result is not None
        return result

    def generate_edition(
        self,
        *,
        title: Optional[str] = None,
        include_needs_review: bool = True,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"include_needs_review": include_needs_review}
        if title:
            body["title"] = title
        result = self._request("POST", "/editions/generate", json_body=body)
        assert result is not None
        return result

    def get_latest_edition(self) -> Optional[dict[str, Any]]:
        return self._request("GET", "/editions/latest", allow_404=True)

    def get_edition_by_id(self, edition_id: str) -> Optional[dict[str, Any]]:
        return self._request("GET", f"/editions/{edition_id}", allow_404=True)
