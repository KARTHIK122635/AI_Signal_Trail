"""Lightweight, explainable story deduplication using URL matching and RapidFuzz."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import re
from typing import Iterable, Optional

from rapidfuzz import fuzz

from app.processing.models import DeduplicationResult, DuplicateEvaluation
from app.schemas.article import ArticleRecord

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "in",
        "on",
        "at",
        "by",
        "for",
        "of",
        "to",
        "with",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "and",
        "or",
        "but",
        "new",
        "its",
        "their",
        "this",
        "that",
        "these",
        "those",
        "today",
        "now",
        "announces",
        "announced",
        "reveals",
        "revealed",
        "reports",
        "reported",
        "says",
        "said",
        "exclusive",
        "update",
        "how",
        "why",
        "what",
        "when",
        "where",
        "who",
        "became",
        "become",
        "becomes",
        "making",
        "sense",
        "joint",
        "statement",
        "announcement",
        "press",
        "release",
        "recent",
    }
)

_EVENT_CATEGORIES: dict[str, frozenset[str]] = {
    "funding": frozenset(
        {
            "raises",
            "raised",
            "raise",
            "secures",
            "secured",
            "funding",
            "seed",
            "series",
            "investment",
            "investor",
            "investors",
            "valuation",
            "round",
            "venture",
            "capital",
            "led",
            "financing",
            "closes",
            "closed",
            "ipo",
        }
    ),
    "hiring_leadership": frozenset(
        {
            "hires",
            "hired",
            "hiring",
            "appoints",
            "appointed",
            "names",
            "named",
            "joins",
            "joined",
            "ceo",
            "cto",
            "cfo",
            "coo",
            "cro",
            "cpo",
            "ciso",
            "cmo",
            "vp",
            "chief",
            "executive",
            "leadership",
            "layoffs",
            "cuts",
            "workforce",
            "job",
            "jobs",
            "recruiting",
            "engineer",
        }
    ),
    "product_launch": frozenset(
        {
            "launches",
            "launched",
            "launch",
            "releases",
            "released",
            "release",
            "introduces",
            "introduced",
            "unveils",
            "unveiled",
            "sdk",
            "api",
            "model",
            "version",
            "feature",
            "platform",
            "rollout",
            "suite",
            "engine",
        }
    ),
    "incident_legal": frozenset(
        {
            "outage",
            "downtime",
            "breach",
            "hack",
            "vulnerability",
            "lawsuit",
            "sued",
            "antitrust",
            "fine",
            "fined",
            "regulator",
            "investigation",
            "incident",
        }
    ),
    "acquisition": frozenset(
        {
            "acquires",
            "acquired",
            "acquisition",
            "acquire",
            "merger",
            "merges",
            "merged",
            "buyout",
        }
    ),
    "partnership": frozenset(
        {
            "partners",
            "partnered",
            "partnership",
            "collaboration",
            "collaborates",
            "alliance",
        }
    ),
}

_ROLE_MAP: dict[str, str] = {
    "chief executive officer": "ceo",
    "ceo": "ceo",
    "chief technology officer": "cto",
    "cto": "cto",
    "chief financial officer": "cfo",
    "cfo": "cfo",
    "chief operating officer": "coo",
    "coo": "coo",
    "chief revenue officer": "cro",
    "cro": "cro",
    "chief product officer": "cpo",
    "cpo": "cpo",
    "chief information security officer": "ciso",
    "ciso": "ciso",
    "chief marketing officer": "cmo",
    "cmo": "cmo",
}

_LOCATIONS: frozenset[str] = frozenset(
    {
        "us-east",
        "us-west",
        "eu-west",
        "eu-central",
        "ap-south",
        "ap-northeast",
        "london",
        "tokyo",
        "paris",
        "berlin",
        "singapore",
        "bangalore",
        "bengaluru",
        "san francisco",
        "new york",
        "nyc",
        "austin",
        "seattle",
        "boston",
        "toronto",
        "dublin",
        "sydney",
        "tel aviv",
        "europe",
        "asia",
        "india",
        "china",
        "uk",
    }
)

_GENERIC_PROPER_TOKENS: frozenset[str] = frozenset(
    {
        "the",
        "a",
        "an",
        "new",
        "how",
        "why",
        "what",
        "when",
        "where",
        "who",
        "breaking",
        "exclusive",
        "update",
        "series",
        "seed",
        "pre",
        "round",
        "million",
        "billion",
        "thousand",
        "ceo",
        "cto",
        "cfo",
        "coo",
        "cro",
        "cpo",
        "ciso",
        "cmo",
        "vp",
        "dr",
        "mr",
        "ms",
        "ai",
        "ml",
        "api",
        "sdk",
        "ipo",
        "us",
        "eu",
        "east",
        "west",
        "north",
        "south",
        "inc",
        "corp",
        "llc",
        "labs",
        "joint",
        "early",
        "inside",
        "introducing",
        "announcing",
        "meet",
        "building",
        "scaling",
        "researchers",
        "scientists",
        "engineers",
        "founders",
        "startups",
        "companies",
        "analysts",
        "regulators",
        "experts",
        "developers",
        "users",
        "customers",
        "joint",
        "statement",
        "announcement",
        "press",
        "release",
    }
)

_MILESTONE_PATTERNS: dict[str, re.Pattern[str]] = {
    "ipo_filing": re.compile(
        r"\b(?:files?|filing|submitted)\b.*\b(?:ipo|initial public offering|s-1)\b|\b(?:ipo|s-1)\s+filing\b",
        re.IGNORECASE,
    ),
    "ipo_pricing": re.compile(
        r"\b(?:prices?|pricing)\b.*\b(?:ipo|initial public offering)\b",
        re.IGNORECASE,
    ),
    "ipo_closing": re.compile(
        r"\b(?:closes?|closing|completed?)\b.*\b(?:ipo|initial public offering)\b",
        re.IGNORECASE,
    ),
    "ipo_debut": re.compile(
        r"\b(?:debuts?|begins trading|starts trading|lists?)\b.*\b(?:ipo|public|nasdaq|nyse)\b",
        re.IGNORECASE,
    ),
    "deal_announced": re.compile(
        r"\b(?:announces?|agreed|agrees|plans?)\b.*\b(?:acqui(?:re|sition)|merger|buyout)\b",
        re.IGNORECASE,
    ),
    "deal_completed": re.compile(
        r"\b(?:completes?|completed|closes?|closing|finalizes?)\b.*\b(?:acqui(?:re|sition)|merger|buyout)\b",
        re.IGNORECASE,
    ),
    "beta_preview": re.compile(
        r"\b(?:beta|developer preview|early access|waitlist)\b",
        re.IGNORECASE,
    ),
    "general_availability": re.compile(
        r"\b(?:general availability|generally available|\bga\b)\b",
        re.IGNORECASE,
    ),
}

_MILLION_SHORTHAND_RE = re.compile(r"\$(\d+(?:\.\d+)?)\s*m\b", re.IGNORECASE)
_BILLION_SHORTHAND_RE = re.compile(r"\$(\d+(?:\.\d+)?)\s*b\b", re.IGNORECASE)
_THOUSAND_SHORTHAND_RE = re.compile(r"\$(\d+(?:\.\d+)?)\s*k\b", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]")
_SERIES_ROUND_RE = re.compile(r"\bseries\s+([a-z0-9]+)\b", re.IGNORECASE)
_MONEY_TOKEN_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:million|billion|thousand)\b")
_PRE_SEED_RE = re.compile(r"\bpre[-\s]?seed\b", re.IGNORECASE)
_SEED_RE = re.compile(r"\bseed\b", re.IGNORECASE)
_ANGEL_RE = re.compile(r"\bangel\b", re.IGNORECASE)
_IPO_RE = re.compile(r"\b(?:initial public offering|ipo)\b", re.IGNORECASE)
_MONEY_SCRUB_RE = re.compile(
    r"\$\s*\d+(?:\.\d+)?\s*(?:[mkb]|million|billion|thousand)?\b", re.IGNORECASE
)
_UNIT_SCRUB_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|percent|million|billion|thousand|minute|minutes|hour|hours)\b",
    re.IGNORECASE,
)
_V_VERSION_RE = re.compile(r"\bv(?:ersion)?\s*(\d+(?:\.\d+)*)\b", re.IGNORECASE)
_DECIMAL_VERSION_RE = re.compile(r"\b(\d+\.\d+(?:\.\d+)*)\b")
_DEPT_LEAD_RE = re.compile(r"\b(?:vp|vice president|head)\s+(?:of\s+)?([a-z]+)\b", re.IGNORECASE)
_QUANTITY_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)[-\s]+(minutes?|hours?|days?|weeks?|months?|years?|roles?|employees?|percent)\b",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"\b(\d+(?:\.\d+)?)%")
_ENTITY_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
_WORD_RE = re.compile(r"[a-z0-9]+")


def normalize_text_for_similarity(text: str) -> str:
    """Normalize shorthand amounts, punctuation, and filler stopwords for fair comparison."""
    lowered = text.lower()
    lowered = _MILLION_SHORTHAND_RE.sub(r"\1 million", lowered)
    lowered = _BILLION_SHORTHAND_RE.sub(r"\1 billion", lowered)
    lowered = _THOUSAND_SHORTHAND_RE.sub(r"\1 thousand", lowered)
    cleaned = _NON_ALNUM_RE.sub(" ", lowered)
    tokens = [tok for tok in cleaned.split() if tok not in _STOPWORDS]
    return " ".join(tokens)


def extract_event_categories(text: str) -> set[str]:
    """Identify coarse news event categories present in normalized text."""
    tokens = set(normalize_text_for_similarity(text).split())
    matched: set[str] = set()
    for category, keywords in _EVENT_CATEGORIES.items():
        if tokens & keywords:
            matched.add(category)
    return matched


def _extract_funding_rounds(raw_title: str) -> set[str]:
    low = raw_title.lower()
    found: set[str] = set()
    if _PRE_SEED_RE.search(low):
        found.add("pre_seed")
    elif _SEED_RE.search(low):
        found.add("seed")
    if _ANGEL_RE.search(low):
        found.add("angel")
    for match in _SERIES_ROUND_RE.findall(low):
        found.add(f"series_{match}")
    if _IPO_RE.search(low):
        found.add("ipo")
    return found


def _extract_version_tokens(raw_title: str) -> set[str]:
    scrubbed = _MONEY_SCRUB_RE.sub(" ", raw_title)
    scrubbed = _UNIT_SCRUB_RE.sub(" ", scrubbed)
    versions: set[str] = set()
    for ver in _V_VERSION_RE.findall(scrubbed):
        versions.add(ver.lstrip("0") or "0")
    for ver in _DECIMAL_VERSION_RE.findall(scrubbed):
        versions.add(ver)
    return versions


def _extract_leadership_roles(raw_title: str) -> set[str]:
    low = raw_title.lower()
    roles: set[str] = set()
    for phrase, code in _ROLE_MAP.items():
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            roles.add(code)
    for dept in _DEPT_LEAD_RE.findall(low):
        roles.add(f"lead_{dept}")
    return roles


def _extract_locations(raw_title: str) -> set[str]:
    low = raw_title.lower()
    return {loc for loc in _LOCATIONS if re.search(rf"\b{re.escape(loc)}\b", low)}


def _extract_quantities(raw_title: str) -> set[str]:
    low = raw_title.lower()
    found = {f"{num}_{unit.rstrip('s')}" for num, unit in _QUANTITY_RE.findall(low)}
    for num in _PERCENT_RE.findall(low):
        found.add(f"{num}_percent")
    return found


def _extract_event_milestones(raw_title: str) -> set[str]:
    """Identify lifecycle/transaction milestones such as IPO filing vs pricing vs closing."""
    return {
        label
        for label, pattern in _MILESTONE_PATTERNS.items()
        if pattern.search(raw_title)
    }


def _extract_capitalized_entities(raw_title: str) -> set[str]:
    entities: set[str] = set()
    for idx, tok in enumerate(_ENTITY_TOKEN_RE.findall(raw_title)):
        low = tok.lower()
        if low in _STOPWORDS or low in _GENERIC_PROPER_TOKENS or low in _LOCATIONS:
            continue
        if any(ch.isupper() for ch in tok):
            if idx == 0 and low in {"report", "analysis", "opinion"}:
                continue
            entities.add(low)
    return entities


def has_conflicting_event_facts(article_a: ArticleRecord, article_b: ArticleRecord) -> Optional[str]:
    """Return a conflict reason if two articles likely describe distinct events (even for the same company)."""
    title_a = normalize_text_for_similarity(article_a.title)
    title_b = normalize_text_for_similarity(article_b.title)

    cats_a = extract_event_categories(article_a.title)
    cats_b = extract_event_categories(article_b.title)
    if cats_a and cats_b and not (cats_a & cats_b):
        return (
            f"Conflicting headline event categories: {sorted(cats_a)} vs {sorted(cats_b)}"
        )

    rounds_a = _extract_funding_rounds(article_a.title)
    rounds_b = _extract_funding_rounds(article_b.title)
    if rounds_a and rounds_b and rounds_a != rounds_b:
        return f"Conflicting funding round identifiers: {sorted(rounds_a)} vs {sorted(rounds_b)}"

    money_a = set(_MONEY_TOKEN_RE.findall(title_a))
    money_b = set(_MONEY_TOKEN_RE.findall(title_b))
    if money_a and money_b and not (money_a & money_b):
        return f"Conflicting monetary figures: {sorted(money_a)} vs {sorted(money_b)}"

    versions_a = _extract_version_tokens(article_a.title)
    versions_b = _extract_version_tokens(article_b.title)
    if versions_a and versions_b and versions_a != versions_b:
        return f"Conflicting version/model numbers: {sorted(versions_a)} vs {sorted(versions_b)}"

    roles_a = _extract_leadership_roles(article_a.title)
    roles_b = _extract_leadership_roles(article_b.title)
    if roles_a and roles_b and not (roles_a & roles_b):
        return f"Conflicting leadership roles: {sorted(roles_a)} vs {sorted(roles_b)}"

    locs_a = _extract_locations(article_a.title)
    locs_b = _extract_locations(article_b.title)
    if locs_a and locs_b and not (locs_a & locs_b):
        return f"Conflicting geographic references: {sorted(locs_a)} vs {sorted(locs_b)}"

    qty_a = _extract_quantities(article_a.title)
    qty_b = _extract_quantities(article_b.title)
    if qty_a and qty_b and not (qty_a & qty_b):
        return f"Conflicting event quantities/durations: {sorted(qty_a)} vs {sorted(qty_b)}"

    milestones_a = _extract_event_milestones(article_a.title)
    milestones_b = _extract_event_milestones(article_b.title)
    if milestones_a and milestones_b and milestones_a != milestones_b:
        return f"Conflicting event milestones: {sorted(milestones_a)} vs {sorted(milestones_b)}"

    entities_a = _extract_capitalized_entities(article_a.title)
    entities_b = _extract_capitalized_entities(article_b.title)
    if entities_a and entities_b and not (entities_a & entities_b):
        return f"Zero shared named entities: {sorted(entities_a)} vs {sorted(entities_b)}"

    shared_cats = cats_a & cats_b
    if shared_cats & {"hiring_leadership", "product_launch", "acquisition", "partnership", "incident_legal"}:
        words_a = set(_WORD_RE.findall(article_a.title.lower()))
        words_b = set(_WORD_RE.findall(article_b.title.lower()))
        excl_a = {e for e in entities_a if e not in words_b}
        excl_b = {e for e in entities_b if e not in words_a}
        if excl_a and excl_b:
            return f"Distinct proper-noun subjects within {sorted(shared_cats)}: {sorted(excl_a)} vs {sorted(excl_b)}"

    # Require more than a single shared token in headline unless body similarity strongly corroborates
    tokens_a = set(title_a.split())
    tokens_b = set(title_b.split())
    shared_title = tokens_a & tokens_b
    if len(shared_title) <= 1:
        _, _, text_sim = compute_article_similarity(article_a, article_b)
        if text_sim < 65.0:
            return (
                f"Insufficient headline/body overlap beyond single token ({sorted(shared_title)}, text_sim={text_sim:.1f})"
            )

    return None


def compute_article_similarity(
    article_a: ArticleRecord,
    article_b: ArticleRecord,
) -> tuple[float, float, float]:
    """Compute (combined_score, title_similarity, text_similarity) on a 0-100 scale."""
    norm_title_a = normalize_text_for_similarity(article_a.title)
    norm_title_b = normalize_text_for_similarity(article_b.title)

    if not norm_title_a or not norm_title_b:
        title_sim = 0.0
    else:
        sort_score = fuzz.token_sort_ratio(norm_title_a, norm_title_b)
        set_score = fuzz.token_set_ratio(norm_title_a, norm_title_b)
        title_sim = round(0.55 * sort_score + 0.45 * set_score, 2)

    norm_body_a = normalize_text_for_similarity(article_a.clean_text[:2500])
    norm_body_b = normalize_text_for_similarity(article_b.clean_text[:2500])

    if not norm_body_a or not norm_body_b:
        text_sim = 0.0
    else:
        body_sort = fuzz.token_sort_ratio(norm_body_a[:1200], norm_body_b[:1200])
        body_set = fuzz.token_set_ratio(norm_body_a, norm_body_b)
        text_sim = round(0.45 * body_sort + 0.55 * body_set, 2)

    combined = round(0.55 * title_sim + 0.45 * text_sim, 2)
    return combined, title_sim, text_sim


def _deterministic_group_id(canonical_url: str) -> str:
    digest = hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()[:12]
    return f"dup-{digest}"


def _article_sort_key(article: ArticleRecord) -> tuple:
    max_dt = datetime.max.replace(tzinfo=timezone.utc)
    return (
        article.published_at or max_dt,
        -len(article.clean_text),
        article.normalized_url,
        article.source_name,
    )


class ArticleDeduplicator:
    """Identifies duplicate articles via normalized URLs and explainable RapidFuzz scoring."""

    def __init__(
        self,
        *,
        title_threshold: float = 84.0,
        text_threshold: float = 72.0,
        combined_threshold: float = 80.0,
    ) -> None:
        self.title_threshold = title_threshold
        self.text_threshold = text_threshold
        self.combined_threshold = combined_threshold

    def evaluate_pair(
        self,
        candidate: ArticleRecord,
        canonical: ArticleRecord,
        group_id: str,
    ) -> DuplicateEvaluation:
        """Evaluate whether a candidate article duplicates a canonical representative."""
        if candidate.normalized_url == canonical.normalized_url:
            return DuplicateEvaluation(
                is_duplicate=True,
                duplicate_group=group_id,
                canonical_article_url=canonical.url,
                similarity_score=100.0,
                title_similarity=100.0,
                text_similarity=100.0,
                duplicate_reason="Exact normalized URL match",
            )

        if candidate.content_hash == canonical.content_hash:
            return DuplicateEvaluation(
                is_duplicate=True,
                duplicate_group=group_id,
                canonical_article_url=canonical.url,
                similarity_score=100.0,
                title_similarity=100.0,
                text_similarity=100.0,
                duplicate_reason="Exact content hash match",
            )

        combined_score, title_sim, text_sim = compute_article_similarity(candidate, canonical)

        conflict = has_conflicting_event_facts(candidate, canonical)
        if conflict is not None and (
            not conflict.startswith("Insufficient headline/body overlap") or title_sim < 95.0
        ):
            return DuplicateEvaluation(
                is_duplicate=False,
                duplicate_group=group_id,
                canonical_article_url=canonical.url,
                similarity_score=combined_score,
                title_similarity=title_sim,
                text_similarity=text_sim,
                duplicate_reason=f"Not duplicate: {conflict}",
            )

        strict_match = (
            title_sim >= self.title_threshold and text_sim >= self.text_threshold
        )
        combined_match = (
            combined_score >= self.combined_threshold
            and title_sim >= 70.0
            and text_sim >= 65.0
        )

        if strict_match or combined_match:
            reason = (
                f"High title+text similarity (combined={combined_score:.1f}, "
                f"title={title_sim:.1f}, text={text_sim:.1f})"
            )
            return DuplicateEvaluation(
                is_duplicate=True,
                duplicate_group=group_id,
                canonical_article_url=canonical.url,
                similarity_score=combined_score,
                title_similarity=title_sim,
                text_similarity=text_sim,
                duplicate_reason=reason,
            )

        return DuplicateEvaluation(
            is_duplicate=False,
            duplicate_group=group_id,
            canonical_article_url=canonical.url,
            similarity_score=combined_score,
            title_similarity=title_sim,
            text_similarity=text_sim,
            duplicate_reason=(
                f"Below duplicate thresholds (combined={combined_score:.1f}, "
                f"title={title_sim:.1f}, text={text_sim:.1f})"
            ),
        )

    def deduplicate(self, articles: Iterable[ArticleRecord]) -> DeduplicationResult:
        """Annotate all articles with explainable duplicate metadata without discarding sources."""
        ordered = sorted(articles, key=_article_sort_key)
        canonical_entries: list[tuple[ArticleRecord, str]] = []
        annotated: list[ArticleRecord] = []
        duplicate_groups: dict[str, list[str]] = {}
        duplicates_identified = 0

        for article in ordered:
            best_eval: Optional[DuplicateEvaluation] = None
            for canonical, group_id in canonical_entries:
                evaluation = self.evaluate_pair(article, canonical, group_id)
                if evaluation.is_duplicate:
                    if best_eval is None or evaluation.similarity_score > best_eval.similarity_score:
                        best_eval = evaluation

            if best_eval is not None:
                duplicates_identified += 1
                updated = article.model_copy(
                    update={
                        "duplicate_group": best_eval.duplicate_group,
                        "similarity_score": best_eval.similarity_score,
                        "duplicate_reason": best_eval.duplicate_reason,
                        "is_duplicate": True,
                        "canonical_article_url": best_eval.canonical_article_url,
                    }
                )
                annotated.append(updated)
                duplicate_groups.setdefault(best_eval.duplicate_group, []).append(updated.url)
            else:
                group_id = _deterministic_group_id(article.normalized_url)
                updated = article.model_copy(
                    update={
                        "duplicate_group": group_id,
                        "similarity_score": 100.0,
                        "duplicate_reason": "Canonical article",
                        "is_duplicate": False,
                        "canonical_article_url": article.url,
                    }
                )
                canonical_entries.append((updated, group_id))
                annotated.append(updated)
                duplicate_groups[group_id] = [updated.url]

        groups_merged = sum(1 for urls in duplicate_groups.values() if len(urls) > 1)
        canonical_articles = [canonical for canonical, _ in canonical_entries]

        return DeduplicationResult(
            articles=annotated,
            canonical_articles=canonical_articles,
            duplicate_groups=duplicate_groups,
            duplicate_articles_identified=duplicates_identified,
            duplicate_groups_merged=groups_merged,
        )
