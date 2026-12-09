"""Tests for URL normalization, tracking removal, and query preservation."""

from __future__ import annotations

import pytest

from app.core.exceptions import ProcessingError
from app.processing.url_normalizer import normalize_url


def test_removes_utm_and_tracking_parameters() -> None:
    raw = (
        "https://techwire.example.com/news/vectorscale-series-b/"
        "?utm_source=newsletter&utm_medium=email&utm_campaign=daily"
        "&utm_term=ai&fbclid=IwAR123&gclid=xyz987&mc_cid=abc#comments"
    )
    res = normalize_url(raw)
    assert res.original_url == raw
    assert res.normalized_url == "https://techwire.example.com/news/vectorscale-series-b"
    assert set(res.removed_params) == {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "fbclid",
        "gclid",
        "mc_cid",
    }


def test_preserves_meaningful_query_parameters_and_sorts_consistently() -> None:
    url_a = "HTTPS://News.YCombinator.com:443/item?page=2&id=50654353&utm_source=digest#bottom"
    url_b = "https://news.ycombinator.com/item/?id=50654353&page=2&fbclid=999"

    res_a = normalize_url(url_a)
    res_b = normalize_url(url_b)

    assert res_a.normalized_url == "https://news.ycombinator.com/item?id=50654353&page=2"
    assert res_a.normalized_url == res_b.normalized_url
    assert res_a.preserved_params == ["id", "page"]


def test_root_slash_preserved_and_invalid_url_rejected() -> None:
    root_res = normalize_url("https://example.com/?utm_source=test")
    assert root_res.normalized_url == "https://example.com/"

    non_default_port = normalize_url("HTTP://Example.COM:8080/api/news/?utm_campaign=x")
    assert non_default_port.normalized_url == "http://example.com:8080/api/news"

    with pytest.raises(ProcessingError):
        normalize_url("not-a-valid-url")
