"""Deterministic pre-extraction and post-extraction off-topic relevance filtering."""

from __future__ import annotations

import re

from app.extraction.schemas import RelevanceDecision
from app.schemas.story import StoryCluster

_TECH_STARTUP_SIGNALS: frozenset[str] = frozenset(
    {
        "ai",
        "artificial intelligence",
        "startup",
        "startups",
        "funding",
        "seed",
        "series",
        "raises",
        "raised",
        "secures",
        "investment",
        "investor",
        "investors",
        "venture",
        "capital",
        "valuation",
        "ipo",
        "acquisition",
        "acquires",
        "acquired",
        "hiring",
        "hires",
        "hired",
        "appoints",
        "appointed",
        "cto",
        "ceo",
        "cfo",
        "coo",
        "cro",
        "vp",
        "executive",
        "leadership",
        "engineer",
        "engineers",
        "engineering",
        "developer",
        "developers",
        "software",
        "cloud",
        "saas",
        "model",
        "models",
        "llm",
        "gpu",
        "chip",
        "chips",
        "semiconductor",
        "robotics",
        "cybersecurity",
        "cryptography",
        "encryption",
        "open-source",
        "api",
        "sdk",
        "database",
        "fintech",
        "biotech",
        "tech",
        "technology",
        "layoffs",
        "workforce",
        "careers",
        "y combinator",
        "yc",
        "anthropic",
        "openai",
        "microsoft",
        "google",
        "meta",
        "nvidia",
    }
)

_OFF_TOPIC_SIGNALS: frozenset[str] = frozenset(
    {
        "celebrity",
        "gossip",
        "red carpet",
        "box office",
        "movie review",
        "film festival",
        "reality tv",
        "kardashian",
        "recipe",
        "cooking",
        "horoscope",
        "astrology",
        "nfl",
        "nba",
        "mlb",
        "premier league",
        "world cup",
        "touchdown",
        "playoffs",
        "playstation",
        "xbox",
        "nintendo",
        "disc games",
        "video game",
        "trailer",
        "album review",
        "concert tour",
        "grammy",
        "oscar",
        "fashion week",
        "skincare",
        "travel deal",
        "powerball",
        "lottery",
    }
)

_WORD_BOUNDARY_CACHE: dict[str, re.Pattern[str]] = {}


def _contains_phrase(text_lower: str, phrase: str) -> bool:
    pattern = _WORD_BOUNDARY_CACHE.get(phrase)
    if pattern is None:
        pattern = re.compile(rf"\b{re.escape(phrase)}\b")
        _WORD_BOUNDARY_CACHE[phrase] = pattern
    return bool(pattern.search(text_lower))


def evaluate_cluster_relevance(cluster: StoryCluster) -> RelevanceDecision:
    """Determine whether a Phase 1 StoryCluster has tech/startup/hiring relevance.

    Drops clear off-topic entertainment, celebrity, sports, and consumer lifestyle items
    while never deleting the underlying Phase 1 article or cluster records.
    """
    combined = f"{cluster.representative_title}\n{cluster.representative_clean_text[:2000]}".lower()
    for article in cluster.articles:
        combined += f"\n{article.title.lower()}"

    matched_tech = [kw for kw in _TECH_STARTUP_SIGNALS if _contains_phrase(combined, kw)]
    matched_off_topic = [kw for kw in _OFF_TOPIC_SIGNALS if _contains_phrase(combined, kw)]

    # Strong off-topic signals without meaningful startup/funding/hiring/AI context
    core_business_signals = {
        "funding",
        "seed",
        "series",
        "raises",
        "raised",
        "investment",
        "ipo",
        "acquisition",
        "hiring",
        "hires",
        "appointed",
        "cto",
        "ceo",
        "cfo",
        "startup",
        "startups",
        "ai",
        "artificial intelligence",
        "llm",
        "venture",
        "layoffs",
    }
    has_core_business = any(_contains_phrase(combined, kw) for kw in core_business_signals)

    if matched_off_topic and not has_core_business:
        return RelevanceDecision(
            is_relevant=False,
            reason=(
                f"Off-topic entertainment/lifestyle/sports signals detected ({matched_off_topic[:4]}) "
                "without core technology, startup, funding, or hiring relevance"
            ),
            matched_signals=matched_off_topic[:6],
        )

    if not matched_tech:
        return RelevanceDecision(
            is_relevant=False,
            reason="No meaningful technology, AI, startup, funding, or hiring signals found in cluster",
            matched_signals=[],
        )

    return RelevanceDecision(
        is_relevant=True,
        reason=f"Matched tech/startup signals: {', '.join(sorted(set(matched_tech))[:6])}",
        matched_signals=sorted(set(matched_tech))[:10],
    )
