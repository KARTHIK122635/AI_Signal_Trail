"""Clean text extraction from HTML fragments and raw feed descriptions."""

from __future__ import annotations

import html
import re
from typing import Optional
import unicodedata

from bs4 import BeautifulSoup, Tag

from app.processing.models import CleanedTextResult

_HTML_TAG_RE = re.compile(r"<[a-zA-Z!/][^>]*>")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")
_MULTI_SPACE_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

_NOISE_TAGS = (
    "script",
    "style",
    "noscript",
    "template",
    "iframe",
    "svg",
    "canvas",
    "nav",
    "footer",
    "aside",
    "form",
    "button",
)

_NOISE_ATTR_RE = re.compile(
    r"\b("
    r"nav|navbar|navigation|menu|breadcrumbs?|footer|sidebar|rail|"
    r"ad|ads|advert|advertisement|ad-slot|ad-banner|sponsored|promo|"
    r"cookie|consent|gdpr|newsletter|subscribe|signup|social-share|share-buttons|"
    r"comments?|related-posts|recommended"
    r")\b",
    re.IGNORECASE,
)

_BOILERPLATE_LINE_RE = re.compile(
    r"^(?:"
    r"advertisement|sponsored|read more\.?|continue reading\.?|share this(?: article)?|"
    r"subscribe(?: now)?|sign up(?: for.*)?|cookie policy|accept cookies|"
    r"skip to(?: main)? content|follow us on.*"
    r")$",
    re.IGNORECASE,
)

_BLOCK_TAGS = ("p", "h1", "h2", "h3", "h4", "li", "blockquote")


def normalize_whitespace_and_unicode(text: str) -> str:
    """Unescape HTML entities, normalize unicode characters, and tidy whitespace."""
    unescaped = html.unescape(text)
    normalized = unicodedata.normalize("NFKC", unescaped)
    normalized = _ZERO_WIDTH_RE.sub("", normalized)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\xa0", " ")

    cleaned_lines: list[str] = []
    for raw_line in normalized.split("\n"):
        collapsed = _MULTI_SPACE_RE.sub(" ", raw_line).strip()
        if collapsed and _BOILERPLATE_LINE_RE.match(collapsed):
            continue
        cleaned_lines.append(collapsed)

    joined = "\n".join(cleaned_lines)
    joined = _MULTI_NEWLINE_RE.sub("\n\n", joined).strip()
    return joined


def _remove_noise_elements(soup: BeautifulSoup) -> None:
    """Decompose scripts, styles, navigation bars, ads, footers, and chrome."""
    for tag in soup(list(_NOISE_TAGS)):
        tag.decompose()

    for selector in (
        "[role='navigation']",
        "[role='contentinfo']",
        "[role='banner']",
        "[aria-hidden='true']",
    ):
        for tag in soup.select(selector):
            tag.decompose()

    for header in list(soup.find_all("header")):
        if header.find_parent(["article", "main"]) is None:
            header.decompose()

    for tag in list(soup.find_all(True)):
        if not isinstance(tag, Tag) or tag.attrs is None:
            continue
        if tag.name in {"html", "body", "main", "article"}:
            continue
        classes = " ".join(tag.get("class") or [])
        elem_id = str(tag.get("id") or "")
        combined = f"{classes} {elem_id}".strip()
        if combined and _NOISE_ATTR_RE.search(combined):
            tag.decompose()


def _extract_paragraphs_from_container(container: Tag) -> list[str]:
    """Extract ordered, non-duplicated paragraphs from block-level HTML elements."""
    paragraphs: list[str] = []
    seen_consecutive: Optional[str] = None

    for el in container.find_all(list(_BLOCK_TAGS)):
        # Skip outer container tags when they wrap inner block elements of the same group
        if el.name == "li" and el.find(["p", "li", "blockquote"]) is not None:
            continue
        if el.name == "blockquote" and el.find(["p"]) is not None:
            continue

        raw_block = el.get_text(" ", strip=True)
        normalized = normalize_whitespace_and_unicode(raw_block)
        if not normalized:
            continue
        if _BOILERPLATE_LINE_RE.match(normalized):
            continue
        if normalized == seen_consecutive:
            continue

        paragraphs.append(normalized)
        seen_consecutive = normalized

    return paragraphs


def clean_html_or_text(raw_input: str) -> tuple[str, list[str], str]:
    """Strip HTML/noise from a single raw text/HTML input and return (text, paragraphs, method)."""
    if not raw_input or not raw_input.strip():
        return "", [], "empty"

    if not _HTML_TAG_RE.search(raw_input):
        plain = normalize_whitespace_and_unicode(raw_input)
        paras = [p.strip() for p in plain.split("\n\n") if p.strip()]
        return plain, paras, "plain_text"

    soup = BeautifulSoup(raw_input, "lxml")
    _remove_noise_elements(soup)

    container: Tag | BeautifulSoup = soup
    for candidate_selector in ("article", "main", "[role='main']", "body"):
        found = soup.select_one(candidate_selector)
        if found is not None and len(found.get_text(" ", strip=True)) >= 30:
            container = found
            break

    paragraphs = _extract_paragraphs_from_container(container)
    if paragraphs:
        joined = "\n\n".join(paragraphs)
        return joined, paragraphs, "html_blocks"

    fallback_raw = container.get_text("\n", strip=True)
    normalized = normalize_whitespace_and_unicode(fallback_raw)
    paras = [p.strip() for p in normalized.split("\n\n") if p.strip()]
    return normalized, paras, "html_text_fallback"


def clean_article_text(
    raw_content: Optional[str],
    *,
    fallback_summary: Optional[str] = None,
    fallback_title: Optional[str] = None,
) -> CleanedTextResult:
    """Extract readable, normalized article text with graceful fallbacks and zero fabrication."""
    normalized_title = (
        normalize_whitespace_and_unicode(fallback_title).casefold()
        if fallback_title
        else None
    )

    if raw_content:
        cleaned, paragraphs, method = clean_html_or_text(raw_content)
        is_only_title = bool(normalized_title and cleaned.casefold() == normalized_title)
        if cleaned and not is_only_title:
            status = "complete" if len(cleaned.split()) >= 12 else "partial"
            return CleanedTextResult(
                clean_text=cleaned,
                paragraphs=paragraphs,
                extraction_method=method,
                extraction_status=status,
                word_count=len(cleaned.split()),
            )

    if fallback_summary:
        cleaned, paragraphs, method = clean_html_or_text(fallback_summary)
        if cleaned:
            return CleanedTextResult(
                clean_text=cleaned,
                paragraphs=paragraphs,
                extraction_method=f"summary_{method}",
                extraction_status="partial",
                word_count=len(cleaned.split()),
            )

    if fallback_title:
        cleaned = normalize_whitespace_and_unicode(fallback_title)
        if cleaned:
            return CleanedTextResult(
                clean_text=cleaned,
                paragraphs=[cleaned],
                extraction_method="title_fallback",
                extraction_status="fallback",
                word_count=len(cleaned.split()),
            )

    return CleanedTextResult(
        clean_text="",
        paragraphs=[],
        extraction_method="none",
        extraction_status="fallback",
        word_count=0,
    )
