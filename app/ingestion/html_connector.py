"""HTML news/blog page connector using HTTPX, BeautifulSoup4, and lxml."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import re
from typing import Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from app.core.config import HtmlSelectorConfig
from app.core.exceptions import ConnectorError
from app.core.logging import get_logger
from app.ingestion.base import BaseConnector
from app.schemas.article import RawArticleItem

logger = get_logger(__name__)

_DEFAULT_LINK_SELECTORS = [
    "article a[href]",
    "main h2 a[href]",
    "main h3 a[href]",
    "main a[href]",
    ".post a[href]",
    ".article a[href]",
    "h2 a[href]",
    "h3 a[href]",
]

_DEFAULT_TITLE_SELECTORS = [
    "article h1",
    "main h1",
    "h1",
]

_DEFAULT_CONTENT_SELECTORS = [
    "article",
    "main",
    "[role='main']",
    ".post-content",
    ".article-content",
    ".entry-content",
    ".prose",
]

_DEFAULT_DATE_SELECTORS = [
    "time[datetime]",
    "time",
    "meta[property='article:published_time']",
    "meta[name='publish_date']",
    "meta[name='date']",
]

_NOISE_ATTR_PATTERN = re.compile(
    r"\b(nav|navbar|footer|sidebar|advert|advertisement|sponsored|cookie|banner|menu|breadcrumb|social-share)\b",
    re.IGNORECASE,
)

_DATE_TEXT_PATTERN = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{1,2},\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b"
)

_NON_ARTICLE_PATH_SEGMENTS = {
    "/login",
    "/signup",
    "/sign-up",
    "/register",
    "/privacy",
    "/terms",
    "/contact",
    "/about",
    "/subscribe",
    "/tag/",
    "/category/",
    "/author/",
}


def _strip_navigation_and_ads(soup: BeautifulSoup, extra_exclude_selectors: list[str]) -> None:
    """Remove navigation, scripts, styles, footers, sidebars, and ad blocks from soup in place."""
    for tag in soup(["script", "style", "noscript", "iframe", "svg", "nav", "footer", "aside"]):
        tag.decompose()

    for selector in ("[role='navigation']", "[role='contentinfo']", "[role='banner']"):
        for tag in soup.select(selector):
            tag.decompose()

    for selector in extra_exclude_selectors:
        try:
            for tag in soup.select(selector):
                tag.decompose()
        except Exception:
            continue

    # Remove top-level header chrome outside <article> / <main>
    for header in list(soup.find_all("header")):
        if header.find_parent(["article", "main"]) is None:
            header.decompose()

    for tag in list(soup.find_all(True)):
        if not isinstance(tag, Tag) or tag.attrs is None:
            continue
        # Never drop the main document/article container itself
        if tag.name in {"html", "body", "main", "article"}:
            continue
        classes = " ".join(tag.get("class") or [])
        elem_id = str(tag.get("id") or "")
        combined = f"{classes} {elem_id}".strip()
        if combined and _NOISE_ATTR_PATTERN.search(combined):
            tag.decompose()


def _extract_date_from_soup(soup: BeautifulSoup, date_selectors: list[str]) -> Optional[str]:
    """Extract publication date string from <time>, <meta>, JSON-LD, or explicit date selectors."""
    for selector in date_selectors + _DEFAULT_DATE_SELECTORS:
        is_explicit_date_selector = any(
            token in selector.lower() for token in ("time", "date", "meta")
        )
        for el in soup.select(selector):
            if el.name == "meta":
                content = el.get("content")
                if isinstance(content, str) and content.strip():
                    return content.strip()
            else:
                dt_attr = el.get("datetime")
                if isinstance(dt_attr, str) and dt_attr.strip():
                    return dt_attr.strip()
                text = " ".join(el.get_text(" ", strip=True).split())
                if text:
                    match = _DATE_TEXT_PATTERN.search(text)
                    if match:
                        return match.group(0)
                    if is_explicit_date_selector and el.name == "time" and len(text) <= 40:
                        return text

    # Check JSON-LD scripts if present in raw soup before stripping
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_json = script.string or script.get_text()
        if not raw_json:
            continue
        try:
            data = json.loads(raw_json)
            candidates = data if isinstance(data, list) else [data]
            for obj in candidates:
                if isinstance(obj, dict) and isinstance(obj.get("datePublished"), str):
                    return obj["datePublished"].strip()
        except Exception:
            continue

    return None


def _is_candidate_article_url(
    absolute_url: str,
    index_url: str,
    selectors: HtmlSelectorConfig,
) -> bool:
    """Validate whether a discovered URL looks like an article rather than utility chrome."""
    parsed = urlparse(absolute_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False

    # Ignore exact self-links to the listing page
    if absolute_url.rstrip("/") == index_url.rstrip("/"):
        return False

    path_lower = parsed.path.lower()
    if any(seg in path_lower for seg in _NON_ARTICLE_PATH_SEGMENTS):
        return False

    if selectors.excluded_url_patterns:
        for pattern in selectors.excluded_url_patterns:
            if re.search(pattern, parsed.path):
                return False

    if selectors.allowed_url_patterns:
        if not any(re.search(pattern, parsed.path) for pattern in selectors.allowed_url_patterns):
            return False

    return True


def _extract_card_context(anchor: Tag) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Extract fallback title, summary snippet, and date string from a listing card around an anchor."""
    anchor_text = " ".join(anchor.get_text(" ", strip=True).split())
    heading = anchor.find(["h1", "h2", "h3", "h4"])
    title = " ".join(heading.get_text(" ", strip=True).split()) if heading else anchor_text

    container = anchor.find_parent(["article", "li", "section", "div"])
    snippet: Optional[str] = None
    card_date: Optional[str] = None

    if container is not None:
        if not title or len(title) < 8:
            container_heading = container.find(["h1", "h2", "h3", "h4"])
            if container_heading:
                title = " ".join(container_heading.get_text(" ", strip=True).split())

        time_el = container.find("time")
        if time_el:
            card_date = time_el.get("datetime") or " ".join(time_el.get_text(" ", strip=True).split())

        paragraphs = [
            " ".join(p.get_text(" ", strip=True).split())
            for p in container.find_all("p")
        ]
        non_empty = [p for p in paragraphs if p and p != title]
        if non_empty:
            snippet = "\n\n".join(non_empty)

    return (title or None), snippet, card_date


class HTMLConnector(BaseConnector):
    """Connector that extracts news articles from HTML listing/blog pages."""

    async def fetch_articles(self) -> list[RawArticleItem]:
        index_html = await self._fetch_text(self.source.url)
        if not index_html or not index_html.strip():
            raise ConnectorError(
                f"Empty HTML response from {self.source.url}",
                source_name=self.source.name,
                source_url=self.source.url,
            )

        soup = BeautifulSoup(index_html, "lxml")
        if soup.find("body") is None and not soup.find_all("a"):
            raise ConnectorError(
                f"Malformed or non-HTML content received from {self.source.url}",
                source_name=self.source.name,
                source_url=self.source.url,
            )

        selectors = self.source.selectors or HtmlSelectorConfig()
        _strip_navigation_and_ads(soup, selectors.exclude_selectors)

        discovered: list[tuple[str, Optional[str], Optional[str], Optional[str]]] = []
        seen_urls: set[str] = set()

        link_selectors = selectors.article_link_selectors or _DEFAULT_LINK_SELECTORS
        for css in link_selectors:
            for anchor in soup.select(css):
                href = anchor.get("href")
                if not isinstance(href, str) or not href.strip():
                    continue
                href = href.strip()
                if href.startswith(("#", "mailto:", "javascript:", "tel:")):
                    continue

                absolute_url = urljoin(self.source.url, href).split("#", 1)[0]
                if absolute_url in seen_urls:
                    continue
                if not _is_candidate_article_url(absolute_url, self.source.url, selectors):
                    continue

                title, card_snippet, card_date = _extract_card_context(anchor)
                if not title or len(title) < 10 or len(title.split()) < 2:
                    continue

                seen_urls.add(absolute_url)
                discovered.append((absolute_url, title, card_snippet, card_date))
                if len(discovered) >= self.source.max_items:
                    break
            if len(discovered) >= self.source.max_items:
                break

        if not discovered:
            raise ConnectorError(
                f"Could not extract any article links from HTML page {self.source.url}",
                source_name=self.source.name,
                source_url=self.source.url,
            )

        fetched_at = datetime.now(timezone.utc)
        if not selectors.follow_links:
            items = [
                RawArticleItem(
                    title=title,
                    url=article_url,
                    published_at=card_date,
                    source_name=self.source.name,
                    raw_content=None,
                    summary=card_snippet,
                    fetched_at=fetched_at,
                    extraction_status="html_index_only" if card_snippet else "html_title_only",
                )
                for article_url, title, card_snippet, card_date in discovered
            ]
            logger.info("Extracted %d HTML index items from %s", len(items), self.source.name)
            return items

        semaphore = asyncio.Semaphore(4)

        async def _fetch_detail(
            entry: tuple[str, Optional[str], Optional[str], Optional[str]]
        ) -> Optional[RawArticleItem]:
            article_url, card_title, card_snippet, card_date = entry
            async with semaphore:
                try:
                    detail_html = await self._fetch_text(article_url)
                except ConnectorError as exc:
                    logger.warning(
                        "Failed fetching detail page %s for %s (%s); using fallback if available",
                        article_url,
                        self.source.name,
                        exc,
                    )
                    if card_snippet:
                        return RawArticleItem(
                            title=card_title,
                            url=article_url,
                            published_at=card_date,
                            source_name=self.source.name,
                            raw_content=None,
                            summary=card_snippet,
                            fetched_at=fetched_at,
                            extraction_status="html_fallback_snippet",
                        )
                    if card_title:
                        return RawArticleItem(
                            title=card_title,
                            url=article_url,
                            published_at=card_date,
                            source_name=self.source.name,
                            raw_content=None,
                            summary=None,
                            fetched_at=fetched_at,
                            extraction_status="html_title_only",
                        )
                    return None

            raw_soup = BeautifulSoup(detail_html, "lxml")
            # Check JSON-LD date on raw soup before script tags are removed
            detail_date = _extract_date_from_soup(raw_soup, selectors.date_selectors) or card_date
            og_title_tag = raw_soup.find("meta", attrs={"property": "og:title"})
            og_title = (
                og_title_tag.get("content").strip()
                if og_title_tag and isinstance(og_title_tag.get("content"), str)
                else None
            )

            _strip_navigation_and_ads(raw_soup, selectors.exclude_selectors)

            detail_title: Optional[str] = None
            for css in selectors.title_selectors + _DEFAULT_TITLE_SELECTORS:
                h = raw_soup.select_one(css)
                if h:
                    txt = " ".join(h.get_text(" ", strip=True).split())
                    if txt:
                        detail_title = txt
                        break
            resolved_title = detail_title or card_title or og_title

            def _has_body_beyond_title(container: Tag) -> bool:
                full_txt = " ".join(container.get_text(" ", strip=True).split())
                if len(full_txt) < 40:
                    return False
                if resolved_title and full_txt.lower() == resolved_title.lower():
                    return False
                stripped_title = (
                    full_txt[len(resolved_title) :].strip()
                    if resolved_title and full_txt.lower().startswith(resolved_title.lower())
                    else full_txt
                )
                return len(stripped_title) >= 20

            body_html: Optional[str] = None
            for css in selectors.content_selectors + _DEFAULT_CONTENT_SELECTORS:
                container = raw_soup.select_one(css)
                if container and _has_body_beyond_title(container):
                    body_html = str(container)
                    break

            if body_html is None and raw_soup.body is not None and _has_body_beyond_title(raw_soup.body):
                body_html = str(raw_soup.body)

            if body_html:
                detail_status = "html_detail_parsed"
            elif card_snippet:
                detail_status = "html_partial"
            else:
                detail_status = "html_title_only"

            return RawArticleItem(
                title=resolved_title,
                url=article_url,
                published_at=detail_date,
                source_name=self.source.name,
                raw_content=body_html,
                summary=card_snippet,
                fetched_at=fetched_at,
                extraction_status=detail_status,
            )

        results = await asyncio.gather(*(_fetch_detail(item) for item in discovered))
        items = [item for item in results if item is not None]
        if not items:
            raise ConnectorError(
                f"All detail page fetches failed for HTML source {self.source.url}",
                source_name=self.source.name,
                source_url=self.source.url,
            )

        logger.info("Parsed %d articles from HTML source %s", len(items), self.source.name)
        return items
