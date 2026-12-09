"""URL normalization preserving original URLs and meaningful query parameters."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.exceptions import ProcessingError
from app.processing.models import NormalizedURLResult

# Exact tracking parameter names to remove (in addition to any parameter starting with "utm_")
TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "fbclid",
        "gclid",
        "gbraid",
        "wbraid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "yclid",
        "_hsenc",
        "_hsmi",
        "mkt_tok",
        "oly_enc_id",
        "oly_anon_id",
        "vero_id",
        "ref_src",
        "ref_url",
        "spm",
    }
)

_MULTI_SLASH_RE = re.compile(r"/{2,}")


def is_tracking_param(param_name: str) -> bool:
    """Return True if query parameter name is a known tracking/attribution parameter."""
    lower = param_name.strip().lower()
    return lower.startswith("utm_") or lower in TRACKING_QUERY_PARAMS


def normalize_url(raw_url: str) -> NormalizedURLResult:
    """Normalize an article URL by lowercasing scheme/host, removing tracking params and fragments.

    Meaningful query parameters (e.g. ?id=123, ?p=45, ?page=2) are preserved in deterministic
    sorted order. Trailing slashes on non-root paths are removed consistently while preserving "/".
    """
    if not raw_url or not isinstance(raw_url, str) or not raw_url.strip():
        raise ProcessingError("Cannot normalize an empty URL.")

    original_url = raw_url.strip()
    parsed = urlsplit(original_url)

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        raise ProcessingError(f"Invalid http/https URL for normalization: {raw_url!r}")

    hostname = parsed.hostname.lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ProcessingError(f"Invalid port in URL: {raw_url!r}") from exc

    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None

    # Handle IPv6 brackets cleanly if present
    host_formatted = f"[{hostname}]" if ":" in hostname else hostname
    netloc = f"{host_formatted}:{port}" if port is not None else host_formatted

    # Collapse repeated slashes and remove trailing slash except for root "/"
    path = _MULTI_SLASH_RE.sub("/", parsed.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    if not path:
        path = "/"

    # Filter tracking parameters while preserving meaningful query parameters
    removed_params: list[str] = []
    kept_pairs: list[tuple[str, str]] = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if is_tracking_param(key):
            removed_params.append(key)
        else:
            kept_pairs.append((key, value))

    kept_pairs.sort(key=lambda pair: (pair[0], pair[1]))
    normalized_query = urlencode(kept_pairs, doseq=True)
    preserved_params = [key for key, _ in kept_pairs]

    # Strip unnecessary URL fragments
    normalized_url = urlunsplit((scheme, netloc, path, normalized_query, ""))

    return NormalizedURLResult(
        original_url=original_url,
        normalized_url=normalized_url,
        removed_params=removed_params,
        preserved_params=preserved_params,
        scheme=scheme,
        host=hostname,
        path=path,
    )
