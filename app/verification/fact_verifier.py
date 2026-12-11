"""Independent deterministic entity-relationship fact verification engine for Phase 2.

Verifies extracted facts against original Phase 1 article text and exact cluster source URLs
using per-article sentence structure, grammatical role checks, and bounded adjacent context.
Never relies on LLM self-verification or lets high confidence override verification failures.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional

from app.extraction.schemas import (
    CompanySpotlightData,
    ExtractedDataUnion,
    ExtractionCategory,
    FundraisingData,
    StartupsHiringData,
    TalentLeadershipMovesData,
    VerificationResult,
)
from app.processing.url_normalizer import normalize_url
from app.schemas.story import StoryCluster

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]")
_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|pbc|plc|gmbh|co)\b\.?",
    re.IGNORECASE,
)
_HONORIFIC_RE = re.compile(r"^(?:dr|mr|ms|mrs|prof)\.?\s+", re.IGNORECASE)

_FUNDING_CUE_RE = re.compile(
    r"\b(?:raises?|raised|secures?|secured|closes?|closed|nabs?|nabbed|lands?|landed|"
    r"bags?|bagged|funding|round|series\s+[a-z0-9]+|seed|pre-?seed|angel|"
    r"investment|investor|investors|valuation|valued|values|capital|financing|led\s+by|"
    r"co-led\s+by|backs|backed|deal|ipo)\b",
    re.IGNORECASE,
)
_RECIPIENT_VERB_RE = re.compile(
    r"\b(?:raises?|raised|secures?|secured|closes?|closed|nabs?|nabbed|lands?|landed|"
    r"bags?|bagged|completes?|completed|wins?|won|announces?|announced)\b",
    re.IGNORECASE,
)

_CURRENCY_WORD_RE = re.compile(
    r"(?:\$|usd\s*)?(\d+(?:,\d{3})*(?:\.\d+)?)\s*(billion|million|thousand|bn|mn|m|b|k)\b",
    re.IGNORECASE,
)
_PLAIN_DOLLAR_RE = re.compile(r"\$\s*(\d+(?:,\d{3})*(?:\.\d+)?)\b")
_STANDALONE_NUMBER_RE = re.compile(r"\b(\d+(?:,\d{3})*(?:\.\d+)?)\b")

_VALUATION_SPAN_RE = re.compile(
    r"(?:"
    r"(?:at\s+(?:a|an)\s+)?(?:\$|usd\s*)?\d+(?:,\d{3})*(?:\.\d+)?\s*(?:billion|million|thousand|bn|mn|m|b|k)?\s*(?:pre-money\s+|post-money\s+)?valuation\b"
    r"|\b(?:valued|values\s+[^.!?;]{1,60}?)\s+at\s+(?:about\s+|around\s+|nearly\s+|over\s+)?(?:\$|usd\s*)?\d+(?:,\d{3})*(?:\.\d+)?\s*(?:billion|million|thousand|bn|mn|m|b|k)?\b"
    r"|\b(?:pre-money\s+|post-money\s+)?valuation\s+(?:of|at|above|near)\s+(?:\$|usd\s*)?\d+(?:,\d{3})*(?:\.\d+)?\s*(?:billion|million|thousand|bn|mn|m|b|k)?\b"
    r")",
    re.IGNORECASE,
)

_ROUND_LABEL_RE = re.compile(
    r"\b(pre-?seed|seed|angel|bridge|growth|series\s+[a-z0-9]+|ipo)\b",
    re.IGNORECASE,
)
_HISTORICAL_FUNDING_RE = re.compile(
    r"\b(?:previously|prior\s+(?:round|funding|financing|seed|series)|earlier\s+(?:this\s+year|round|funding|raise)|"
    r"(?:\d+|two|three|four|five)\s+(?:years?|months?)\s+ago|last\s+year|in\s+20(?:1\d|2[0-5]))\b",
    re.IGNORECASE,
)
_ANAPHORIC_FUNDING_RE = re.compile(
    r"\b(?:the\s+(?:round|financing|funding|deal|investment|startup|company|capital|raise)|"
    r"this\s+(?:round|financing|funding|deal)|(?:also\s+)?participated\s+in|joined\s+(?:the\s+)?(?:round|board)|"
    r"it\s+(?:plans|will|raised|secured|closed))\b",
    re.IGNORECASE,
)
_SEPARATE_EVENT_OPENER_RE = re.compile(
    r"\b(?:rival|competitor|another\s+(?:[a-z]+\s+){0,2}(?:startup|company|firm|maker)|unrelated)\b",
    re.IGNORECASE,
)
_UNNAMED_FUNDING_SUBJECT_RE = re.compile(
    r"^(?:a|an|the|this)\s+[a-z][a-z\s-]{1,40}\s+(?:raises?|raised|secures?|secured|closes?|closed)\b",
    re.IGNORECASE,
)

_INVESTOR_PREP_SPAN_RE = re.compile(
    r"\b(?:co-led\s+by|led\s+by|backed\s+by|funded\s+by|financed\s+by|"
    r"with\s+participation\s+from|participation\s+from|joined\s+by|"
    r"angel\s+investors?\s+(?:including|like|such\s+as)|"
    r"(?:funding|financing|capital|investment|checks|backing)\s+from|"
    r"(?:raises?|raised|secures?|secured|closes?|closed|nabs?|nabbed|lands?|landed|bags?|bagged)\b[^.!?;]{0,60}?\bfrom)\s+"
    r"([^.!?;]+?)(?=(?:\s+to\s+[a-z]|\s+for\s+(?:the|its|a|an)\b|\s+in\s+(?:a|an|its)\b|\s+at\s+\$|[.;!?]|$))",
    re.IGNORECASE,
)
_INVESTOR_SUBJECT_VERB_RE = re.compile(
    r"([A-Z0-9][A-Za-z0-9&.'-]*(?:\s+[A-Z0-9][A-Za-z0-9&.'-]*){0,4}"
    r"(?:\s*,\s*[A-Z0-9][A-Za-z0-9&.'-]*(?:\s+[A-Z0-9][A-Za-z0-9&.'-]*){0,3})*"
    r"(?:\s*(?:,\s*)?\band\s+[A-Z0-9][A-Za-z0-9&.'-]*(?:\s+[A-Z0-9][A-Za-z0-9&.'-]*){0,3})?)"
    r"\s+(?:also\s+)?(?:led\s+(?:the|a|an|this|its|series|seed)\b|co-led\s+(?:the|a|an|this|its)\b|"
    r"backs\b|backed\s+(?!by\b)|invested\s+in\b|invests\s+in\b|"
    r"participated\s+in\s+(?:the\s+|this\s+)?(?:funding|financing|round|deal|investment)\b)",
)
_INVESTOR_HYPHEN_LED_RE = re.compile(
    r"\b(?:the\s+)?([A-Z][A-Za-z0-9&.'-]*(?:\s+[A-Z][A-Za-z0-9&.'-]*){0,2})-led\b"
)

_LEADERSHIP_CUE_RE = re.compile(
    r"\b(?:appoints?|appointed|hires?|hired|names?|named|promotes?|promoted|"
    r"joins?|joined|joining|taps?|tapped|named\s+as|steps?\s+down|"
    r"departs?|departed|resigns?|resigned|succeeds?|succeeded|serving\s+as|served\s+as|"
    r"new\s+(?:ceo|cto|cfo|coo|cro|cpo|cmo|ciso|chief|vp|head|president))\b",
    re.IGNORECASE,
)
_PAST_ROLE_CUE_RE = re.compile(
    r"\b(?:former|formerly|previously|prior\s+to|before\s+joining|ex-|left|departed|outgoing)\b",
    re.IGNORECASE,
)
_NEW_ROLE_CUE_RE = re.compile(
    r"\b(?:appoints?|appointed|hires?|hired|names?|named|promotes?|promoted|"
    r"joins?|joined|joining|as\s+(?:new\s+)?(?:the\s+)?|new\s+(?:ceo|cto|cfo|coo|cro|cpo|cmo|ciso|chief|vp)|now\s+)\b",
    re.IGNORECASE,
)
_PERSON_ANAPHORA_RE = re.compile(r"\b(?:he|she|they|his|her|their)\b", re.IGNORECASE)

_ACTIVE_HIRING_CUE_RE = re.compile(
    r"\b(?:(?:is|are|now|currently|actively)\s+hiring|"
    r"hiring\s+(?:for|\d+|across|engineers?|developers?|designers?|scientists?|roles?|positions?|team|talent)|"
    r"(?:we(?:'re|\s+are)|they(?:'re|\s+are)|startup\s+is)\s+(?:hiring|recruiting)|"
    r"(?:actively\s+)?recruiting\b|"
    r"open\s+(?:roles?|positions?|jobs?|engineering\s+roles?)|job\s+openings?|"
    r"opens?\s+\d*\s*(?:new\s+|engineering\s+|technical\s+)?(?:roles?|positions?)|"
    r"careers?\s+page|join\s+our\s+team|looking\s+to\s+hire|"
    r"plans?\s+to\s+(?:use\s+the\s+funding\s+to\s+)?hire|"
    r"expanding\s+its?\s+(?:engineering|technical|product)?\s*team\s+(?:and\s+)?hiring|"
    r"apply\s+(?:via|at|on|here|now))\b",
    re.IGNORECASE,
)
_NEGATIVE_OR_UNCERTAIN_HIRING_RE = re.compile(
    r"\b(?:laid\s+off|layoffs?|job\s+cuts?|hiring\s+freeze|paused\s+hiring|froze\s+hiring|"
    r"downsized|cutting\s+\d+%?\s*(?:of\s+)?(?:staff|workforce|roles|jobs)|"
    r"might\s+hire|could\s+hire|may\s+hire|debating\s+whether\s+to\s+(?:hire|add)|"
    r"rumored\s+to\s+hire|not\s+(?:currently\s+)?hiring|no\s+open\s+roles|"
    r"formerly|former\s+\w+\s+engineers?)\b",
    re.IGNORECASE,
)

_ROLE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "ceo": ("ceo", "chief executive officer"),
    "cto": ("cto", "chief technology officer"),
    "cfo": ("cfo", "chief financial officer"),
    "coo": ("coo", "chief operating officer"),
    "cro": ("cro", "chief revenue officer"),
    "cpo": ("cpo", "chief product officer"),
    "ciso": ("ciso", "chief information security officer"),
    "cmo": ("cmo", "chief marketing officer"),
    "vp": ("vp", "vice president"),
}
_TECH_ROLE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "ml": ("ml", "machine learning"),
    "ai": ("ai", "artificial intelligence"),
    "swe": ("swe", "software engineer", "software engineering"),
    "pm": ("pm", "product manager"),
    "sre": ("sre", "site reliability engineer"),
    "devops": ("devops", "dev ops"),
}

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>'\"\)\]]+")
_CLAUSE_SPLIT_RE = re.compile(
    r"\s*(?:;|,\s*(?:while|whereas|meanwhile|compared\s+to)\s+|\b(?:while|whereas)\b)\s*",
    re.IGNORECASE,
)
_RELATIVE_OTHER_FUNDING_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,2})\s*,?\s*(?:which|who|that)\s+"
    r"(?:(?:had|has|have|also|recently|previously|reportedly|earlier)\s+){0,3}"
    r"(?:raises?|raised|secures?|secured|closes?|closed|backed\s+by|led\s+by)[^,;.]*",
)
_CAP_PERSON_RE = re.compile(r"\b(?:(?:Dr|Mr|Ms|Mrs|Prof)\.?\s+)?([A-Z][a-z]{2,}\s+[A-Z][a-z]{2,})\b")

_PRONOUN_OR_GENERIC_SUBJECTS: frozenset[str] = frozenset(
    {
        "the",
        "it",
        "they",
        "he",
        "she",
        "startup",
        "company",
        "enterprise",
        "venture",
        "investor",
        "investors",
        "angel",
        "meanwhile",
        "separately",
        "today",
        "earlier",
        "previously",
        "rival",
        "competitor",
        "former",
        "new",
        "this",
        "that",
    }
)


@dataclass(frozen=True)
class SourceSentence:
    """Sentence unit preserving article, paragraph, and headline vs. body provenance."""

    article_idx: int
    paragraph_idx: int
    sent_idx_in_article: int
    is_headline: bool
    raw: str
    norm: str


def _norm_tokens(text: str) -> list[str]:
    cleaned = _NON_ALNUM_RE.sub(" ", text.lower())
    return [tok for tok in cleaned.split() if tok]


def _norm_phrase(text: str) -> str:
    return " ".join(_norm_tokens(text))


def _contains_normalized_phrase(haystack_norm: str, needle: str) -> bool:
    needle_norm = _norm_phrase(needle)
    if not needle_norm:
        return False
    return f" {needle_norm} " in f" {haystack_norm} "


def _normalize_company_variants(company: str) -> list[str]:
    base = _norm_phrase(company)
    stripped = _norm_phrase(_LEGAL_SUFFIX_RE.sub(" ", company))
    variants: list[str] = []
    for candidate in (base, stripped):
        if candidate and candidate not in variants:
            variants.append(candidate)
    return variants


def _entity_in_text(entity: str, text_norm: str) -> bool:
    for variant in _normalize_company_variants(entity):
        if _contains_normalized_phrase(text_norm, variant):
            return True
    return False


def _entity_variants_for_raw_match(entity: str) -> list[str]:
    cleaned = " ".join(entity.split()).strip()
    stripped = " ".join(_LEGAL_SUFFIX_RE.sub(" ", cleaned).split()).strip(" ,.")
    out: list[str] = []
    for v in (cleaned, stripped):
        if v and v not in out:
            out.append(v)
    return out


def _build_entity_regex(entity: str) -> re.Pattern[str]:
    alternatives: list[str] = []
    for variant in _entity_variants_for_raw_match(entity):
        toks = variant.split()
        if not toks:
            continue
        pat = r"\s+".join(re.escape(tok) for tok in toks)
        alternatives.append(pat)
    joined = "|".join(alternatives) or re.escape(entity.strip())
    return re.compile(rf"(?:^|(?<=\W))(?:{joined})(?=$|\W)", re.IGNORECASE)


def _strip_valuation_spans(text: str) -> str:
    """Remove valuation expressions so valuation figures are never treated as capital raised."""
    return _VALUATION_SPAN_RE.sub(" ", text)


def _normalize_amount_tuples(text: str) -> set[tuple[str, str]]:
    """Convert '$20 million', '$20M', '$1.5B', etc. into canonical (number, scale) tuples."""
    results: set[tuple[str, str]] = set()
    scale_map = {
        "m": "million",
        "mn": "million",
        "million": "million",
        "b": "billion",
        "bn": "billion",
        "billion": "billion",
        "k": "thousand",
        "thousand": "thousand",
    }
    for raw_num, raw_scale in _CURRENCY_WORD_RE.findall(text):
        num = raw_num.replace(",", "").rstrip("0").rstrip(".") if "." in raw_num else raw_num.replace(",", "")
        scale = scale_map.get(raw_scale.lower())
        if num and scale:
            results.add((num, scale))

    if not results:
        for raw_num in _PLAIN_DOLLAR_RE.findall(text):
            num = raw_num.replace(",", "")
            if num:
                results.add((num, "dollars"))
    return results


def _build_sentence_records(cluster: StoryCluster) -> tuple[str, str, list[SourceSentence]]:
    """Split each cluster article into structured headline and body sentences."""
    raw_chunks: list[str] = []
    records: list[SourceSentence] = []

    articles = cluster.articles
    if not articles:
        sources = [(cluster.representative_title, cluster.representative_clean_text)]
    else:
        sources = [(a.title, a.clean_text) for a in articles]

    for a_idx, (title, body) in enumerate(sources):
        raw_chunks.append(f"{title}\n{body}")
        s_idx = 0
        title_clean = " ".join((title or "").split()).strip()
        if title_clean:
            records.append(
                SourceSentence(
                    article_idx=a_idx,
                    paragraph_idx=-1,
                    sent_idx_in_article=s_idx,
                    is_headline=True,
                    raw=title_clean,
                    norm=_norm_phrase(title_clean),
                )
            )
            s_idx += 1

        paragraphs = [p.strip() for p in re.split(r"\n{2,}", body or "") if p.strip()]
        if not paragraphs and (body or "").strip():
            paragraphs = [(body or "").strip()]
        for p_idx, para in enumerate(paragraphs):
            for sent in _SENTENCE_SPLIT_RE.split(para):
                s = " ".join(sent.split()).strip()
                if s:
                    records.append(
                        SourceSentence(
                            article_idx=a_idx,
                            paragraph_idx=p_idx,
                            sent_idx_in_article=s_idx,
                            is_headline=False,
                            raw=s,
                            norm=_norm_phrase(s),
                        )
                    )
                    s_idx += 1

    combined_raw = "\n\n".join(raw_chunks)
    combined_norm = _norm_phrase(combined_raw)
    return combined_raw, combined_norm, records


def _extract_other_funding_subjects(text: str, expected_company: str) -> list[str]:
    """Return distinct capitalized company subjects owning a raise/close verb in text."""
    subjects: list[str] = []
    # 1. Active subjects: "<Company> raised/secured/closed ..."
    for match in re.finditer(
        r"\b([A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,2})\s+"
        r"(?:,[^,;]{0,40},\s+)?(?:has\s+|have\s+)?"
        r"(?:raises?|raised|secures?|secured|closes?|closed|nabs?|nabbed|lands?|landed|bags?|bagged)\b",
        text,
    ):
        cand = match.group(1).strip()
        if cand.lower() in _PRONOUN_OR_GENERIC_SUBJECTS:
            continue
        if not _entity_in_text(expected_company, _norm_phrase(cand)):
            subjects.append(cand)
    # 2. Passive/object targets: "backs/backed/values <Company>"
    for match in re.finditer(
        r"\b(?:backs|backed(?!\s+by)|values|valued)\s+(?:[A-Z][A-Za-z']*\s+){0,4}?startup\s+([A-Z][A-Za-z0-9]*)\b",
        text,
    ):
        cand = match.group(1).strip()
        if not _entity_in_text(expected_company, _norm_phrase(cand)):
            subjects.append(cand)
    return subjects


def _mentions_other_funding_subject(text: str, expected_company: str) -> bool:
    return bool(_extract_other_funding_subjects(text, expected_company))


def _split_clauses_owned_by_company(sent_raw: str, company: str) -> list[str]:
    """Split compound/relative funding sentences so competitor clauses never leak into company checks."""
    working = sent_raw
    # Remove relative clauses attached to OTHER companies (e.g. "RivalY which raised $50M")
    for rel_match in reversed(list(_RELATIVE_OTHER_FUNDING_RE.finditer(working))):
        antecedent = rel_match.group(1).strip()
        if antecedent.lower() not in _PRONOUN_OR_GENERIC_SUBJECTS and not _entity_in_text(
            company, _norm_phrase(antecedent)
        ):
            working = working[: rel_match.start()] + " " + working[rel_match.end() :]

    raw_clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(working) if c.strip()]
    owned: list[str] = []
    for clause in raw_clauses:
        if _mentions_other_funding_subject(clause, company) and not _entity_in_text(
            company, _norm_phrase(clause)
        ):
            continue
        # If clause explicitly contains BOTH another subject with its own raise verb AND not company's raise verb:
        if _mentions_other_funding_subject(clause, company) and not _entity_in_recipient_clause(
            clause, company
        ):
            continue
        owned.append(clause)
    return owned


def _entity_in_investor_clause(sent_raw: str, entity: str) -> bool:
    """Return True if sentence grammatical structure places entity in an investor/backer role."""
    ent_re = _build_entity_regex(entity)
    if not ent_re.search(sent_raw):
        return False

    for m in _INVESTOR_PREP_SPAN_RE.finditer(sent_raw):
        span = m.group(1)
        if ent_re.search(span):
            return True

    for m in _INVESTOR_SUBJECT_VERB_RE.finditer(sent_raw):
        subj = m.group(1)
        if ent_re.search(subj):
            return True

    for m in _INVESTOR_HYPHEN_LED_RE.finditer(sent_raw):
        if ent_re.search(m.group(1)):
            return True

    return False


def _entity_in_recipient_clause(sent_raw: str, company: str) -> bool:
    """Return True if sentence places company in a funded-recipient role (not investor/affiliation)."""
    comp_pat = r"(?:" + "|".join(
        r"\s+".join(re.escape(t) for t in v.split())
        for v in _entity_variants_for_raw_match(company)
        if v.split()
    ) + r")"
    if not comp_pat:
        return False

    # 1. Explicit active recipient subject: "<Company> [, appositive ,] (has)? raises/raised/secured/closed..."
    active_re = re.compile(
        rf"(?:^|(?<=\W)){comp_pat}\b(?:\s*,\s*[^.!?]{{1,90}}?,)?\s+(?:today\s+|reportedly\s+|exclusively\s+)?"
        rf"(?:has\s+|have\s+)?(?:raises?|raised|secures?|secured|closes?|closed|nabs?|nabbed|lands?|landed|bags?|bagged|completes?|completed|wins?|won|"
        rf"announces?|announced\s+(?:it\s+has\s+|a\s+|its\s+)?(?:[^.!?]{{0,50}}?\b(?:round|series|seed|funding|financing)))\b",
        re.IGNORECASE,
    )
    if active_re.search(sent_raw):
        return True

    # 2. Possessive round: "<Company>'s ... funding/round/financing/deal"
    poss_re = re.compile(
        rf"(?:^|(?<=\W)){comp_pat}'s\s+(?:latest\s+|new\s+|first\s+|outside\s+|series\s+[a-z0-9]+\s+|seed\s+)?"
        rf"(?:funding|financing|round|seed|series|raise|deal)\b",
        re.IGNORECASE,
    )
    if poss_re.search(sent_raw):
        return True

    # 3. Object/passive backing: "backs/backed/values <... Company>" or "investment/funding in/for <Company>"
    passive_re = re.compile(
        rf"\b(?:backs|backed(?!\s+by\b)|values|valued|investment\s+in|funding\s+(?:for|in)|financing\s+for|stake\s+in)"
        rf"\b[^.!?;]{{0,70}}?(?:(?<=^\W)|(?<=\W)){comp_pat}\b",
        re.IGNORECASE,
    )
    if passive_re.search(sent_raw) and not _entity_in_investor_clause(sent_raw, company):
        return True

    # 4. Same-sentence unambiguous startup funding cue where company is NOT in an investor/employer/other-subject role
    if _FUNDING_CUE_RE.search(sent_raw) and _entity_in_text(company, _norm_phrase(sent_raw)):
        if (
            not _entity_in_investor_clause(sent_raw, company)
            and not _entity_in_non_funding_affiliation(sent_raw, company)
            and not _mentions_other_funding_subject(sent_raw, company)
            and _RECIPIENT_VERB_RE.search(sent_raw)
        ):
            return True

    return False


def _entity_in_non_funding_affiliation(sent_raw: str, company: str) -> bool:
    """Detect when a company appears only as a former employer or executive affiliation (e.g., 'former CEO of MuleSoft')."""
    comp_re = _build_entity_regex(company)
    if not comp_re.search(sent_raw):
        return False
    for m in comp_re.finditer(sent_raw):
        prefix = sent_raw[max(0, m.start() - 45) : m.start()]
        if re.search(
            r"\b(?:former|ex-|previously|head\s+of\s+[a-z\s]+at|partner\s+at|founder\s+(?:and\s+)?(?:former\s+)?\w+\s+of|"
            r"(?:ceo|cto|cfo|vp|director|engineer|engineers)\s+(?:of|at)|from\s+(?:meta|google|microsoft|amazon|apple))\s*$",
            prefix,
            re.IGNORECASE,
        ) or re.search(r"\b(?:former|ex-)\s+" + comp_re.pattern, sent_raw, re.IGNORECASE):
            return True
    return False


def _role_matches_in_text(role_str: str, target_norm: str) -> bool:
    """Verify a leadership or hiring role string against normalized source text using synonyms."""
    at_match = re.match(r"^(.*?)\s+at\s+(.+)$", role_str.strip(), re.IGNORECASE)
    if at_match:
        title_part, org_part = at_match.group(1).strip(), at_match.group(2).strip()
        if not _entity_in_text(org_part, target_norm):
            return False
        return _role_matches_in_text(title_part, target_norm)

    role_norm = _norm_phrase(role_str)
    if not role_norm:
        return False
    if _contains_normalized_phrase(target_norm, role_norm) or _contains_normalized_phrase(
        target_norm, f"{role_norm}s"
    ):
        return True

    role_tokens = [tok for tok in role_norm.split() if tok not in {"of", "the", "and", "for"}]
    if not role_tokens:
        return False

    all_syn = {**_ROLE_SYNONYMS, **_TECH_ROLE_SYNONYMS}
    for tok in role_tokens:
        if tok in all_syn:
            options = all_syn[tok]
            if not any(_contains_normalized_phrase(target_norm, opt) for opt in options):
                return False
        else:
            candidates = [tok]
            if tok.endswith("s") and len(tok) > 3:
                candidates.append(tok.rstrip("s"))
            elif len(tok) >= 3:
                candidates.append(f"{tok}s")
            if not any(_contains_normalized_phrase(target_norm, c) for c in candidates):
                return False
    return True


def _verify_fundraising(
    data: FundraisingData,
    sent_records: list[SourceSentence],
) -> tuple[dict[str, bool], list[str], list[str]]:
    checked: dict[str, bool] = {}
    unsupported: list[str] = []
    warnings: list[str] = []

    by_article: dict[int, list[SourceSentence]] = {}
    for sr in sent_records:
        by_article.setdefault(sr.article_idx, []).append(sr)

    # 1. Identify anchor funding sentences tied explicitly to data.company as the recipient
    anchor_keys: set[tuple[int, int]] = set()
    headline_only_company = False
    investor_role_company_hits = 0
    neutral_company_hits = 0

    for sr in sent_records:
        has_comp = _entity_in_text(data.company, sr.norm)
        if has_comp and _entity_in_investor_clause(sr.raw, data.company) and not _entity_in_recipient_clause(sr.raw, data.company):
            investor_role_company_hits += 1
        elif has_comp:
            neutral_company_hits += 1

        if _entity_in_recipient_clause(sr.raw, data.company) and not _entity_in_non_funding_affiliation(sr.raw, data.company):
            anchor_keys.add((sr.article_idx, sr.sent_idx_in_article))

    # Support Case B carefully: headline has unnamed subject funding event + lead body sentence introduces startup
    for a_idx, art_sents in by_article.items():
        if len(art_sents) >= 2 and art_sents[0].is_headline and not art_sents[1].is_headline:
            head, lead = art_sents[0], art_sents[1]
            if (
                _FUNDING_CUE_RE.search(head.raw)
                and _UNNAMED_FUNDING_SUBJECT_RE.search(head.raw)
                and _entity_in_text(data.company, lead.norm)
                and not _entity_in_investor_clause(head.raw, data.company)
                and not _entity_in_investor_clause(lead.raw, data.company)
                and not _entity_in_non_funding_affiliation(lead.raw, data.company)
                and not _mentions_other_funding_subject(lead.raw, data.company)
            ):
                anchor_keys.add((a_idx, 0))
                anchor_keys.add((a_idx, 1))

    # Do not treat an uncorroborated headline mention alone as proof of company recipient role
    body_company_mentions = any(
        not sr.is_headline and _entity_in_text(data.company, sr.norm) for sr in sent_records
    )
    anchor_sents_raw = [sr for sr in sent_records if (sr.article_idx, sr.sent_idx_in_article) in anchor_keys]
    if anchor_sents_raw and all(sr.is_headline for sr in anchor_sents_raw) and not body_company_mentions:
        headline_only_company = True
        warnings.append(
            f"Company '{data.company}' fundraising role appears only in headline without body-text corroboration."
        )

    company_ok = bool(anchor_keys) and not (investor_role_company_hits > 0 and neutral_company_hits == 0)
    checked["company"] = company_ok
    if not company_ok:
        if investor_role_company_hits > 0:
            unsupported.append(
                f"Company '{data.company}' appears in an investor/backer role rather than as the funded company."
            )
        else:
            unsupported.append(
                f"Company '{data.company}' is not explicitly connected to a fundraising event in source articles."
            )

    # 2. Expand bounded same-article adjacent context from verified company funding anchors
    window_keys: set[tuple[int, int]] = set(anchor_keys)
    # Link same-article headline back when body text already anchors data.company's funding event
    for a_idx, art_sents in by_article.items():
        if (a_idx, 0) not in window_keys and art_sents and art_sents[0].is_headline:
            has_body_anchor = any(ai == a_idx and si >= 1 for ai, si in anchor_keys)
            head = art_sents[0]
            if (
                has_body_anchor
                and _entity_in_text(data.company, head.norm)
                and (_FUNDING_CUE_RE.search(head.raw) or _INVESTOR_PREP_SPAN_RE.search(head.raw))
                and not _entity_in_investor_clause(head.raw, data.company)
                and not _entity_in_non_funding_affiliation(head.raw, data.company)
                and not _mentions_other_funding_subject(head.raw, data.company)
            ):
                window_keys.add((a_idx, 0))
    for a_idx, s_idx in sorted(anchor_keys):
        art_sents = by_article[a_idx]
        art_map = {sr.sent_idx_in_article: sr for sr in art_sents}
        anchor_para = art_map[s_idx].paragraph_idx
        for step in (1, 2, 3, 4):
            nxt = art_map.get(s_idx + step)
            if nxt is None or nxt.is_headline:
                break
            # Stop if paragraph is beyond anchor_para + 1
            if nxt.paragraph_idx > anchor_para + 1:
                break
            # Stop immediately if sentence attributes funding to another company or rival without data.company as recipient
            if not _entity_in_text(data.company, nxt.norm) and (
                _mentions_other_funding_subject(nxt.raw, data.company)
                or _SEPARATE_EVENT_OPENER_RE.search(nxt.raw)
            ):
                break
            if _mentions_other_funding_subject(nxt.raw, data.company) and not _entity_in_recipient_clause(
                nxt.raw, data.company
            ):
                break
            has_comp = _entity_in_text(data.company, nxt.norm)
            has_anaphoric_funding = bool(_ANAPHORIC_FUNDING_RE.search(nxt.raw)) and bool(_FUNDING_CUE_RE.search(nxt.raw))
            # Allow traversing 1 same-paragraph descriptive bridge sentence ("The startup is making its public debut...")
            is_same_para_company_bridge = (
                nxt.paragraph_idx == anchor_para
                and (has_comp or bool(re.search(r"\b(?:the\s+startup|the\s+company|it)\b", nxt.raw, re.I)))
            )
            if has_comp or has_anaphoric_funding or is_same_para_company_bridge:
                window_keys.add((a_idx, s_idx + step))
            else:
                break

    event_sents = [sr for sr in sent_records if (sr.article_idx, sr.sent_idx_in_article) in window_keys]

    # Collect clean clauses belonging strictly to data.company's funding event
    event_clauses: list[tuple[SourceSentence, str]] = []
    for sr in event_sents:
        for clause in _split_clauses_owned_by_company(sr.raw, data.company):
            event_clauses.append((sr, clause))

    # 3. Verify funding round inside company event clauses
    if data.round is not None:
        round_norm = _norm_phrase(data.round)
        round_ok = any(
            _contains_normalized_phrase(_norm_phrase(clause), round_norm)
            for _, clause in event_clauses
        )
        checked["round"] = round_ok
        if not round_ok:
            unsupported.append(
                f"Funding round '{data.round}' is not connected to '{data.company}'s funding event in source articles."
            )

    # 4. Verify funding amount (rejecting valuations, competitors, and historical-only raises)
    if data.amount is not None:
        extracted_amounts = _normalize_amount_tuples(data.amount)
        matched_non_historical = False
        matched_historical_only = False

        if not extracted_amounts:
            matched_non_historical = any(
                _contains_normalized_phrase(_norm_phrase(_strip_valuation_spans(clause)), data.amount)
                for _, clause in event_clauses
            )
        else:
            for _, clause in event_clauses:
                clause_no_val = _strip_valuation_spans(clause)
                clause_amounts = _normalize_amount_tuples(clause_no_val)
                if not (clause_amounts & extracted_amounts):
                    continue
                if not _FUNDING_CUE_RE.search(clause_no_val):
                    continue
                if _HISTORICAL_FUNDING_RE.search(clause):
                    matched_historical_only = True
                else:
                    matched_non_historical = True
                    break

        amount_ok = matched_non_historical
        checked["amount"] = amount_ok
        if matched_historical_only and not matched_non_historical:
            unsupported.append(
                f"Funding amount '{data.amount}' appears tied to a historical round rather than the current funding event for '{data.company}'."
            )
        elif not amount_ok:
            unsupported.append(
                f"Funding amount '{data.amount}' is not supported as money raised for '{data.company}' (excluded valuation or other-company amounts)."
            )

    # 5. Detect multi-amount / multi-round contradictions across ALL sentences mentioning data.company + funding cue
    company_funding_amounts: set[tuple[str, str]] = set()
    company_rounds: set[str] = set()
    for sr in sent_records:
        for clause in _split_clauses_owned_by_company(sr.raw, data.company):
            if _entity_in_text(data.company, _norm_phrase(clause)) and _FUNDING_CUE_RE.search(clause):
                clause_no_val = _strip_valuation_spans(clause)
                company_funding_amounts |= _normalize_amount_tuples(clause_no_val)
                for rnd in _ROUND_LABEL_RE.findall(clause):
                    company_rounds.add(_norm_phrase(rnd))

    if len(company_funding_amounts) > 1:
        warnings.append(
            f"Multiple distinct funding amounts mentioned alongside '{data.company}': {sorted(company_funding_amounts)}"
        )
    if len(company_rounds) > 1:
        warnings.append(
            f"Multiple distinct funding rounds mentioned alongside '{data.company}': {sorted(company_rounds)}"
        )

    # 6. Verify each investor in explicit investor role within data.company's funding event window
    if data.investors:
        all_investors_ok = True
        for investor in data.investors:
            if _entity_in_text(data.company, _norm_phrase(investor)):
                all_investors_ok = False
                unsupported.append(
                    f"Entity '{investor}' listed as investor is the same as the funded company '{data.company}'."
                )
                continue

            matched_clauses = [
                (sr, clause)
                for sr, clause in event_clauses
                if _entity_in_investor_clause(clause, investor)
            ]
            if not matched_clauses:
                # Allow short-form investor firm match without trailing suffix inside explicit investor clause
                trimmed = re.sub(
                    r"\b(?:capital|ventures|partners|fund|management)\b$",
                    "",
                    investor,
                    flags=re.IGNORECASE,
                ).strip()
                if trimmed and len(trimmed) >= 4:
                    matched_clauses = [
                        (sr, clause)
                        for sr, clause in event_clauses
                        if _entity_in_investor_clause(clause, trimmed)
                    ]

            if not matched_clauses:
                all_investors_ok = False
                unsupported.append(
                    f"Investor '{investor}' is not explicitly connected to '{data.company}'s funding event in source articles."
                )
            elif all(sr.is_headline for sr, _ in matched_clauses):
                # Headline-only investor mention: only allow without warning if body also corroborates the investor name
                body_inv_seen = any(
                    not sr.is_headline and _entity_in_text(investor, sr.norm)
                    for sr in event_sents
                )
                if not body_inv_seen and not body_company_mentions:
                    all_investors_ok = False
                    unsupported.append(
                        f"Investor '{investor}' appears only in headline without body-text corroboration."
                    )
        checked["investors"] = all_investors_ok

    if data.amount is None and data.round is None:
        warnings.append("Fundraising item lacks both funding amount and round stage.")
    if headline_only_company:
        checked["headline_corroborated"] = False

    return checked, unsupported, warnings


def _mentions_other_person(sentence: str, expected_person: str) -> bool:
    """Return True if sentence introduces a named person distinct from expected_person."""
    clean_expected = _norm_phrase(_HONORIFIC_RE.sub("", expected_person))
    exp_tokens = set(clean_expected.split())
    for match in _CAP_PERSON_RE.finditer(sentence):
        cand_norm = _norm_phrase(match.group(1))
        cand_tokens = set(cand_norm.split())
        if not (cand_tokens <= exp_tokens or exp_tokens <= cand_tokens):
            # Ignore common title pairs like "Chief Technology", "Systems Engineering", "Cloud Core"
            if not any(
                title_word in cand_tokens
                for title_word in {
                    "chief",
                    "vice",
                    "president",
                    "officer",
                    "engineering",
                    "systems",
                    "technology",
                    "product",
                    "financial",
                    "revenue",
                    "operating",
                    "executive",
                    "venture",
                    "partners",
                    "capital",
                    "series",
                }
            ):
                return True
    return False


def _person_in_sentence(person: str, sr: SourceSentence) -> bool:
    clean_person = _HONORIFIC_RE.sub("", person).strip()
    person_tokens = _norm_tokens(clean_person)
    if not person_tokens:
        return False
    if _contains_normalized_phrase(sr.norm, clean_person):
        return True
    return all(_contains_normalized_phrase(sr.norm, tok) for tok in person_tokens)


def _split_clauses_for_person(sent_raw: str, expected_person: str) -> list[str]:
    """Extract clauses within a sentence not primarily owned by another named person."""
    raw_clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(sent_raw) if c.strip()]
    kept: list[str] = []
    for clause in raw_clauses:
        if _mentions_other_person(clause, expected_person) and not _contains_normalized_phrase(
            _norm_phrase(clause), _HONORIC_STRIPPED(expected_person)
        ):
            continue
        kept.append(clause)
    return kept


def _HONORIC_STRIPPED(person: str) -> str:
    return _HONORIFIC_RE.sub("", person).strip()


def _verify_talent_move(
    data: TalentLeadershipMovesData,
    sent_records: list[SourceSentence],
) -> tuple[dict[str, bool], list[str], list[str]]:
    checked: dict[str, bool] = {}
    unsupported: list[str] = []
    warnings: list[str] = []

    by_article: dict[int, list[SourceSentence]] = {}
    for sr in sent_records:
        by_article.setdefault(sr.article_idx, []).append(sr)

    # 1. Person must be tied to a leadership/role sentence (not just quoted on unrelated topics)
    person_anchor_keys: set[tuple[int, int]] = set()
    any_person_seen = False
    for sr in sent_records:
        if _person_in_sentence(data.person, sr):
            any_person_seen = True
            if _LEADERSHIP_CUE_RE.search(sr.raw) or _PAST_ROLE_CUE_RE.search(sr.raw):
                person_anchor_keys.add((sr.article_idx, sr.sent_idx_in_article))

    # Also allow anchor if sentence i introduces person and i+1 uses pronoun + leadership cue (no other person)
    for a_idx, art_sents in by_article.items():
        for i, sr in enumerate(art_sents[:-1]):
            if _person_in_sentence(data.person, sr):
                nxt = art_sents[i + 1]
                if (
                    not nxt.is_headline
                    and _PERSON_ANAPHORA_RE.search(nxt.raw)
                    and (_LEADERSHIP_CUE_RE.search(nxt.raw) or _PAST_ROLE_CUE_RE.search(nxt.raw))
                    and not _mentions_other_person(nxt.raw, data.person)
                ):
                    person_anchor_keys.add((a_idx, sr.sent_idx_in_article))
                    person_anchor_keys.add((a_idx, nxt.sent_idx_in_article))

    person_ok = bool(person_anchor_keys)
    checked["person"] = person_ok
    if not person_ok:
        if any_person_seen:
            unsupported.append(
                f"Person '{data.person}' is mentioned in source articles but not connected to a leadership move announcement."
            )
        else:
            unsupported.append(f"Person '{data.person}' was not found in source articles.")

    # 2. Expand bounded same-article adjacent sentences belonging strictly to this person's move
    person_window_keys: set[tuple[int, int]] = set(person_anchor_keys)
    for a_idx, s_idx in sorted(person_anchor_keys):
        art_map = {sr.sent_idx_in_article: sr for sr in by_article[a_idx]}
        for step in (1, 2):
            nxt = art_map.get(s_idx + step)
            if nxt is None or nxt.is_headline:
                break
            if _mentions_other_person(nxt.raw, data.person) and not _person_in_sentence(data.person, nxt):
                break
            if _person_in_sentence(data.person, nxt) or (
                _PERSON_ANAPHORA_RE.search(nxt.raw)
                and (_LEADERSHIP_CUE_RE.search(nxt.raw) or _PAST_ROLE_CUE_RE.search(nxt.raw))
            ):
                person_window_keys.add((a_idx, s_idx + step))
            else:
                break

    person_sents = [sr for sr in sent_records if (sr.article_idx, sr.sent_idx_in_article) in person_window_keys]

    # Build clauses bound to this person inside person_sents
    person_clauses: list[tuple[SourceSentence, str]] = []
    for sr in person_sents:
        for clause in _split_clauses_for_person(sr.raw, data.person):
            person_clauses.append((sr, clause))

    # 3. Verify previous_role inside same leadership announcement clauses (Title + Company together!)
    if data.previous_role is not None:
        prev_matched_clauses = [
            (sr, cl) for sr, cl in person_clauses if _role_matches_in_text(data.previous_role, _norm_phrase(cl))
        ]
        prev_ok = bool(prev_matched_clauses)
        checked["previous_role"] = prev_ok
        if not prev_ok:
            unsupported.append(
                f"Previous role '{data.previous_role}' is not connected to '{data.person}' in the leadership announcement."
            )
        else:
            # Ensure previous_role wasn't wrongly extracted from a purely new-appointment sentence
            if all(
                _NEW_ROLE_CUE_RE.search(cl) and not _PAST_ROLE_CUE_RE.search(cl)
                for _, cl in prev_matched_clauses
            ):
                warnings.append(
                    f"Previous role '{data.previous_role}' lacks past-role evidence and may reflect current appointment."
                )

    # 4. Verify new_role inside same leadership announcement clauses (Title + Company together!)
    if data.new_role is not None:
        new_matched_clauses = [
            (sr, cl) for sr, cl in person_clauses if _role_matches_in_text(data.new_role, _norm_phrase(cl))
        ]
        new_ok = bool(new_matched_clauses)
        checked["new_role"] = new_ok
        if not new_ok:
            unsupported.append(
                f"New role '{data.new_role}' is not connected to '{data.person}' in the leadership announcement."
            )
        else:
            if all(
                _PAST_ROLE_CUE_RE.search(cl) and not _NEW_ROLE_CUE_RE.search(cl)
                for _, cl in new_matched_clauses
            ):
                warnings.append(
                    f"New role '{data.new_role}' appears only in a past/former context rather than a new appointment."
                )
    else:
        warnings.append("Talent move item is missing new_role.")

    # 5. If summary names an appointing company ("Acme appointed ..."), ensure that company is in the same announcement
    summary_org_m = re.match(
        r"^([A-Z][A-Za-z0-9]*(?:\s+[A-Z0-9][A-Za-z0-9]*){0,2})\s+(?:appointed|hired|named|promoted)\b",
        data.summary.strip(),
    )
    if summary_org_m and person_sents:
        summary_org = summary_org_m.group(1).strip()
        if not any(_entity_in_text(summary_org, sr.norm) for sr in person_sents):
            checked["company"] = False
            unsupported.append(
                f"Company '{summary_org}' named in summary is not connected to '{data.person}'s leadership announcement."
            )

    return checked, unsupported, warnings


def _verify_startups_hiring(
    data: StartupsHiringData,
    cluster: StoryCluster,
    combined_raw: str,
    sent_records: list[SourceSentence],
) -> tuple[dict[str, bool], list[str], list[str]]:
    checked: dict[str, bool] = {}
    unsupported: list[str] = []
    warnings: list[str] = []

    by_article: dict[int, list[SourceSentence]] = {}
    for sr in sent_records:
        by_article.setdefault(sr.article_idx, []).append(sr)

    # 1. Collect sentences tied to data.company and active hiring evidence
    company_sents = [sr for sr in sent_records if _entity_in_text(data.company, sr.norm)]
    checked["company"] = bool(company_sents)
    if not company_sents:
        unsupported.append(f"Company '{data.company}' was not found in source articles.")

    hiring_window_keys: set[tuple[int, int]] = set()
    for sr in company_sents:
        if _ACTIVE_HIRING_CUE_RE.search(sr.raw):
            hiring_window_keys.add((sr.article_idx, sr.sent_idx_in_article))
        # Also include immediate next sentence in same article (e.g. "Apply via ...", "Open roles include...")
        art_map = {s.sent_idx_in_article: s for s in by_article[sr.article_idx]}
        nxt = art_map.get(sr.sent_idx_in_article + 1)
        if nxt is not None and not nxt.is_headline and _ACTIVE_HIRING_CUE_RE.search(nxt.raw):
            hiring_window_keys.add((sr.article_idx, sr.sent_idx_in_article))
            hiring_window_keys.add((sr.article_idx, nxt.sent_idx_in_article))

    # Filter out negative/uncertain sentences unless explicit confirmed active hiring is also present
    confirmed_hiring_sents = []
    uncertain_hiring_hits = 0
    for sr in sent_records:
        if (sr.article_idx, sr.sent_idx_in_article) not in hiring_window_keys:
            continue
        if _NEGATIVE_OR_UNCERTAIN_HIRING_RE.search(sr.raw) and not re.search(
            r"\b(?:is|are|now|actively)\s+hiring\b|\bopen\s+(?:roles?|positions?)\b",
            sr.raw,
            re.IGNORECASE,
        ):
            uncertain_hiring_hits += 1
        else:
            confirmed_hiring_sents.append(sr)

    active_hiring_ok = bool(confirmed_hiring_sents)
    checked["active_hiring"] = active_hiring_ok
    if not active_hiring_ok:
        if uncertain_hiring_hits > 0:
            unsupported.append(
                f"Hiring activity for '{data.company}' is uncertain, speculative, or relates to layoffs/freezes rather than confirmed openings."
            )
        else:
            unsupported.append(
                f"Article mentions '{data.company}' or role names without confirmed active recruitment or job openings."
            )

    if data.stage is not None:
        stage_ok = any(_contains_normalized_phrase(sr.norm, data.stage) for sr in company_sents)
        checked["stage"] = stage_ok
        if not stage_ok:
            unsupported.append(f"Company stage '{data.stage}' was not found with '{data.company}' in source articles.")

    if data.notable_roles:
        roles_ok = True
        role_search_sents = confirmed_hiring_sents or company_sents
        for role in data.notable_roles:
            role_matched = False
            for sr in role_search_sents:
                if _role_matches_in_text(role, sr.norm):
                    # Reject if this role match ONLY occurs inside a past-role/layoff sentence
                    if _NEGATIVE_OR_UNCERTAIN_HIRING_RE.search(sr.raw) and not _ACTIVE_HIRING_CUE_RE.search(sr.raw):
                        continue
                    role_matched = True
                    break
            if not role_matched:
                roles_ok = False
                unsupported.append(
                    f"Hiring role '{role}' is not connected to confirmed active hiring for '{data.company}'."
                )
        checked["notable_roles"] = roles_ok
    else:
        checked["notable_roles"] = False
        warnings.append("Startups Hiring item lists no notable_roles.")

    if data.apply_or_source_url is not None:
        allowed_urls = set(cluster.source_urls)
        for text_url in _URL_IN_TEXT_RE.findall(combined_raw):
            allowed_urls.add(text_url.rstrip(".,;"))

        norm_target = normalize_url(data.apply_or_source_url).normalized_url
        allowed_norms = {normalize_url(u).normalized_url for u in allowed_urls}
        url_ok = data.apply_or_source_url in allowed_urls or norm_target in allowed_norms
        checked["apply_or_source_url"] = url_ok
        if not url_ok:
            unsupported.append(
                f"apply_or_source_url '{data.apply_or_source_url}' does not match cluster URLs or source text."
            )

    return checked, unsupported, warnings


def _verify_company_spotlight(
    data: CompanySpotlightData,
    cluster: StoryCluster,
    combined_raw: str,
    combined_norm: str,
) -> tuple[dict[str, bool], list[str], list[str]]:
    checked: dict[str, bool] = {}
    unsupported: list[str] = []
    warnings: list[str] = []

    company_ok = _entity_in_text(data.company, combined_norm)
    checked["company"] = company_ok
    if not company_ok:
        unsupported.append(f"Company '{data.company}' was not found in source articles.")

    source_nums = set(_STANDALONE_NUMBER_RE.findall(combined_raw.replace(",", "")))
    spotlight_text = f"{data.what_they_do} {data.why_it_matters}"
    spotlight_nums = set(_STANDALONE_NUMBER_RE.findall(spotlight_text.replace(",", "")))
    missing_nums = sorted(n for n in spotlight_nums if n not in source_nums)
    if missing_nums:
        checked["numeric_claims"] = False
        unsupported.append(
            f"Company Spotlight mentions numeric figure(s) {missing_nums} not present in source text."
        )
    else:
        checked["numeric_claims"] = True

    total_words = len(combined_raw.split())
    if cluster.article_count < 2 and total_words < 50:
        warnings.append(
            "Company Spotlight generated from single short source without multi-source depth."
        )

    return checked, unsupported, warnings


class FactVerifier:
    """Independent deterministic entity-relationship verifier enforcing URL completeness and claim grounding."""

    def __init__(self, *, low_confidence_threshold: float = 0.70) -> None:
        self.low_confidence_threshold = low_confidence_threshold

    def verify(
        self,
        *,
        category: ExtractionCategory,
        extracted_data: Optional[ExtractedDataUnion],
        source_urls: list[str],
        model_confidence: float,
        cluster: StoryCluster,
    ) -> VerificationResult:
        """Verify extracted structured data and complete source URL preservation against the input StoryCluster."""
        checked: dict[str, bool] = {}
        unsupported: list[str] = []
        warnings: list[str] = []
        review_reasons: list[str] = []

        # 1. Exact & complete source URL integrity (must match full cluster URL set without additions/edits/omissions)
        expected_urls: list[str] = []
        expected_set: set[str] = set()
        for url in [*cluster.source_urls, *(a.url for a in cluster.articles)]:
            if url and url not in expected_set:
                expected_urls.append(url)
                expected_set.add(url)

        urls_present = bool(source_urls)
        provided_set = set(source_urls)
        extra_urls = [u for u in source_urls if u not in expected_set]
        missing_urls = [u for u in expected_urls if u not in provided_set]
        urls_complete_and_exact = urls_present and not extra_urls and not missing_urls
        checked["source_urls"] = urls_complete_and_exact

        if not urls_present:
            unsupported.append("Missing source_urls on extracted record.")
        if extra_urls:
            unsupported.append(f"Source URL(s) do not belong to input story cluster: {extra_urls}")
        if missing_urls:
            unsupported.append(f"Source URL(s) silently omitted from input story cluster: {missing_urls}")

        if category == ExtractionCategory.IRRELEVANT or extracted_data is None:
            return VerificationResult(
                verified=urls_complete_and_exact and category == ExtractionCategory.IRRELEVANT,
                unsupported_facts=unsupported,
                verification_warnings=warnings,
                needs_review=not urls_complete_and_exact,
                review_reasons=unsupported if not urls_complete_and_exact else [],
                checked_claims=checked,
            )

        combined_raw, combined_norm, sent_records = _build_sentence_records(cluster)

        if isinstance(extracted_data, FundraisingData):
            cat_checked, cat_unsup, cat_warn = _verify_fundraising(extracted_data, sent_records)
        elif isinstance(extracted_data, TalentLeadershipMovesData):
            cat_checked, cat_unsup, cat_warn = _verify_talent_move(extracted_data, sent_records)
        elif isinstance(extracted_data, StartupsHiringData):
            cat_checked, cat_unsup, cat_warn = _verify_startups_hiring(
                extracted_data, cluster, combined_raw, sent_records
            )
        elif isinstance(extracted_data, CompanySpotlightData):
            cat_checked, cat_unsup, cat_warn = _verify_company_spotlight(
                extracted_data, cluster, combined_raw, combined_norm
            )
        else:
            cat_checked, cat_unsup, cat_warn = {}, ["Unsupported extracted_data payload type."], []

        checked.update(cat_checked)
        unsupported.extend(cat_unsup)
        warnings.extend(cat_warn)

        verified = len(unsupported) == 0 and urls_complete_and_exact

        if unsupported:
            review_reasons.extend(unsupported)
        if warnings:
            review_reasons.extend(warnings)
        if model_confidence < self.low_confidence_threshold:
            review_reasons.append(
                f"Low model confidence ({model_confidence:.2f} < {self.low_confidence_threshold:.2f})"
            )

        # Conservative policy: NEVER let high model confidence override verification failures or warnings
        needs_review = (
            not verified
            or len(warnings) > 0
            or model_confidence < self.low_confidence_threshold
        )

        return VerificationResult(
            verified=verified,
            unsupported_facts=unsupported,
            verification_warnings=warnings,
            needs_review=needs_review,
            review_reasons=review_reasons,
            checked_claims=checked,
        )
