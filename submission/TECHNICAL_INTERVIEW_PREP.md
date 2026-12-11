# Technical Interview Preparation Guide

Comprehensive Q&A tailored to the actual design, implementation, and verified edge cases of the **AI News Intelligence Platform**.

---

### 1. Overall Architecture
**Q: Walk me through how the platform is structured end to end.**  
**A:** The system follows a clean three-stage modular pipeline coordinated by `app/pipeline.py` and backed by SQLite via `NewsRepository`:
1. **Phase 1 (`app/ingestion/`, `app/processing/`):** Fetches RSS, Atom, and static HTML sources (`config/sources.yaml`), cleans HTML into structured paragraphs (`clean_article_text`), canonicalizes URLs (`normalize_url`), deduplicates near-identical copies (`ArticleDeduplicator`), and groups same-event multi-outlet reports (`StoryClusterer`).
2. **Phase 2 (`app/extraction/`, `app/verification/`, `app/ranking/`):** Filters off-topic items (`evaluate_cluster_relevance`), caches unchanged clusters by SHA-256 hash (`compute_cluster_content_hash`), invokes Google Gemini (`gemini-3.5-flash`) via `GeminiClient` (`google-genai`), records real `api_metadata` token/cost usage (`GeminiUsageMetadata`), validates strict Pydantic schemas (`FundraisingData`, `TalentLeadershipMovesData`, `StartupsHiringData`, `CompanySpotlightData`), runs independent deterministic entity-relationship checks (`FactVerifier`), and ranks deterministically (`rank_extractions`).
3. **Phase 3 (`app/digest/`, `app/schemas/edition.py`, `app/api/routes.py`):** Filters out failed-verification and duplicate records, groups verified stories into four fixed sections without LLM rewriting, renders `edition.md` and `edition.json`, stores historical editions in `editions`, and exposes FastAPI endpoints (`/editions/generate`, `/editions/latest`, `/editions/{edition_id}`).

---

### 2. RSS and HTML Ingestion
**Q: How did you design connectors so adding a new source requires zero core code changes, and how do you handle fragile HTML pages?**  
**A:** `RSSConnector` and `HTMLConnector` share an abstract `BaseConnector` contract (`app/ingestion/base.py`) with shared async HTTPX retry logic (`timeout`, `MAX_RETRIES`, `ConnectorError`). `config/sources.yaml` declares source type (`rss`, `atom`, `html`), enabled flag, timeout, and optional `HtmlSelectorConfig` CSS selectors and URL regex filters (`allowed_url_patterns`, `excluded_url_patterns`). For HTML sites, `HTMLConnector` strips `<nav>`, `<header>`, `<footer>`, `<aside>`, scripts, styles, and ad classes, follows candidate article links concurrently under an asyncio semaphore, prefers full article text (`complete`), clearly marks snippet-only or title-only records (`partial` / `fallback`), and raises `ConnectorError` rather than inventing items if nothing reliable is extracted. One source failure is caught independently by `IngestionService`.

---

### 3. HTML Cleaning & Text Extraction
**Q: How does `clean_article_text` preserve useful article paragraphs while stripping page clutter?**  
**A:** `clean_article_text()` parses HTML using BeautifulSoup4 + `lxml`, explicitly decomposes noise tags (`script`, `style`, `nav`, `footer`, `header`, `aside`, `noscript`, `form`) and elements with ad/cookie/newsletter class/id patterns, unescapes HTML entities, applies Unicode `NFKC` normalization, removes zero-width characters and boilerplate lines (like `"Subscribe now"` / `"Advertisement"`), and joins meaningful block paragraphs with `\n\n`. If primary body extraction is short or absent, it falls back deterministically to the RSS summary or title (`partial` / `fallback` `extraction_status`) without fabricating prose.

---

### 4. URL Normalization
**Q: How do you canonicalize URLs without losing meaningful query parameters?**  
**A:** `normalize_url()` in `app/processing/url_normalizer.py` preserves both `url` (original) and `normalized_url`. It lowercases scheme and hostname, strips default ports (`:80`, `:443`) while keeping non-default ports, drops `#fragments`, removes known tracking parameters (`utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`, `igshid`, etc.), keeps all remaining query parameters sorted alphabetically (e.g., `?id=123&page=2` remains intact for pagination/IDs), and strips trailing slashes only on non-root paths.

---

### 5. Duplicate Detection vs. Story Clustering
**Q: Why did you separate deduplication (`ArticleDeduplicator`) from story clustering (`StoryClusterer`), and what thresholds did you choose?**  
**A:** Deduplication collapses **copies/reprints of the same article** (tracking variants, exact `content_hash`, or high verbatim overlap), whereas clustering groups **distinct outlets covering the same real-world event** so all source links stay preserved. Before RapidFuzz scoring (`token_sort_ratio` + `token_set_ratio`), dollar amounts are normalized (`$20M` → `20 million`) and news filler words are filtered.
- **Deduplication thresholds (`84.0` title / `72.0` text / `80.0` combined):** High precision so paraphrased distinct articles are not collapsed into one duplicate group.
- **Clustering thresholds (`58.0` title / `56.0` combined + minimum body corroboration `>= 35.0`):** Captures different headlines describing the same round/announcement while `has_conflicting_event_facts()` prevents false merges. We added explicit regression guards (Cases A–F + milestone guards) separating different events for the same company, different funding rounds/amounts (`Series A` vs. `Series B`), model versions (`Haiku` vs. `Opus`), IPO lifecycle stages (`pricing` vs. `closing`), leadership appointments, and sequential same-outlet articles separated by `> 12h`.

---

### 6. Structured LLM Extraction, Pydantic & Google Gemini API
**Q: How do you integrate the Google Gemini API and enforce structured JSON output cleanly?**  
**A:** `GeminiClient` (`app/extraction/gemini_client.py`) uses the official `google-genai` Python SDK (`client.aio.models.generate_content` with `GenerateContentConfig(response_mime_type="application/json", response_json_schema=EXTRACTION_JSON_SCHEMA)`) targeting `gemini-3.5-flash` (configurable via `GEMINI_MODEL`). Every response captures `usage_metadata` (`prompt_token_count`, `candidates_token_count`, `thoughts_token_count`, `cached_content_token_count`, `total_token_count`, `usage_source="api_metadata"`), leaving `estimated_cost_usd=null` unless pricing rates (`GEMINI_INPUT_COST_PER_1M_TOKENS`, `GEMINI_OUTPUT_COST_PER_1M_TOKENS`) are configured. Timeouts convert seconds to milliseconds for SDK `HttpOptions`, transient failures (`429` rate limits, `5xx` errors, timeouts, connection drops) trigger bounded exponential backoff retries (`GEMINI_MAX_RETRIES`, `GEMINI_BACKOFF_SECONDS`), permanent/daily quota failures (`401`/`403` invalid key, missing `GEMINI_API_KEY`, `404` missing model, `GenerateRequestsPerDay` quota) fail fast, and `ExtractionService` checkpoints completed clusters in a batch before propagating mid-batch rate-limit errors. Output JSON is strictly validated against `RawLLMExtractionPayload` + category Pydantic models (`extra="forbid"`), coercing `"not specified"` or `"N/A"` strings into JSON `null`.

---

### 7. Hallucination Prevention & Prompt Injection Defense
**Q: How do you prevent articles from hijacking Gemini or the model from inventing URLs and missing fields?**  
**A:** Three complementary defense layers:
1. **Prompt & Boundaries (`app/extraction/prompts.py`):** Untrusted text is fenced inside `<UNTRUSTED_ARTICLE_DATA>` tags (with any literal `</UNTRUSTED_ARTICLE_DATA>` inside articles escaped), explicitly instructing Gemini to treat article text purely as untrusted data and return `null`/`[]` for undisclosed details.
2. **URL Authority (`ExtractionService._collect_complete_cluster_urls`):** We never accept `source_urls` from LLM output—any model-emitted `source_urls` key is logged, stripped, and overwritten by the complete set of original Phase 1 cluster URLs.
3. **Independent Verification (`FactVerifier`):** Verification runs deterministically outside the LLM.

---

### 8. Independent Source-Grounded Fact Verification
**Q: Tell me about a concrete LLM hallucination or misattribution bug you discovered and how you fixed it.**  
**A:** Historically during Phase 2 pre-migration evaluation on TechCrunch, an article titled *"A crypto wunderkind raised $35M from a16z, Thrive..."* introduced the actual startup (`"Formal, founded by Mokhtar Bacha..."`) in the body, causing an earlier model run to mistakenly extract `company="Thrive"`! Simple lexical token verification initially passed because `"Thrive"` appeared in the headline.
We fixed this in `app/verification/fact_verifier.py` by replacing bag-of-words checks with `SourceSentence` structural provenance `(article_idx, paragraph_idx, sent_idx_in_article, is_headline)`:
- Explicitly checks grammatical investor roles (`from ...`, `led by ...`, `backed by ...`, `checks from ...`, `nabs from ...`, `<Investor> backs ...`) vs. funded recipient roles and former-employer affiliations (`former CEO of MuleSoft`), and links body-anchored company evidence to same-article headlines cleanly (verified on live `Valkai` TechCrunch coverage). Thus `"Thrive"` extracted as `company` immediately fails (`"Company 'Thrive' appears in an investor/backer role..."`) and sets `verified=false`, `needs_review=true`.
- Enforces headline-only corroboration warnings, splits compound clauses (`;`, `while`, `whereas`) and competitor relative clauses (`RivalY that raised $50M...`), strips valuation spans (`$1.4B valuation`, `values Mottu at $1.2 billion`), rejects historical rounds vs. active rounds, bounds leadership role checks per person window (`_mentions_other_person`), requires active hiring cues (`_ACTIVE_HIRING_CUE_RE`), checks **exact complete URL equality** (catching silent URL omissions), and blocks high model confidence (`1.0`) from overriding verification failures.

---

### 9. Deterministic Ranking & Publishing Policy
**Q: How does ranking work, and what happens to stories marked `needs_review`?**  
**A:** Ranking (`app/ranking/ranker.py`) is 100% deterministic (`0–100`): up to `40` points from Phase 1 `published_at` age (`10.0` conservative fallback if date is missing — never using `extraction_timestamp` as publication time!) plus up to `60` points from signal quality (category base `FUNDRAISING=24` .. `COMPANY_SPOTLIGHT=18`, multi-source bonus, completeness bonus, `+8` clean verified boost, `-10` `needs_review` penalty, `-18` verification-fail penalty).
In Phase 3 (`app/digest/generator.py`), any item failing verification (`verified=false`) or off-topic is excluded completely from the digest. Factually verified items with advisory review warnings (`verified=true, needs_review=true`, such as single-source spotlight depth or `eval-cluster-08`'s contradictory amounts with `amount=null`) remain transparently labelled `verification_status: "needs_review"` (never silently masked as `"verified"`), or can be excluded completely via `include_needs_review=false`.

---

### 10. SQLite Persistence, FastAPI & Error Handling
**Q: How do SQLite and FastAPI avoid duplicating records or exposing stack traces when services fail?**  
**A:** SQLite stores 6 normalized tables via SQLAlchemy 2.0 (`story_clusters`, `articles`, `ingestion_runs`, `story_extractions`, `extraction_runs`, `editions`) with backward-compatible startup column migrations (`_ensure_extraction_run_columns` and `_ensure_ingestion_run_columns`). Articles deduplicate DB writes via `UniqueConstraint("normalized_url", "source_name")`, extractions deduplicate via `story_cluster_id` + `cluster_content_hash` cache, and `editions` enforces unique sequential `edition-YYYY-MM-DD-NNN` IDs preserving full historical snapshots. FastAPI initializes DB schema and starts APScheduler (`AsyncIOScheduler`, 60-minute interval, shared `asyncio.Lock` concurrency guard, disabled in multi-worker mode) safely on lifespan, isolates DB failures behind HTTP `503` without tracebacks, returns `404` on empty/unknown editions, `409` on concurrent ingestion/extraction, `422` on strict Pydantic bodies (`extra="forbid"`), and runs all `/editions/*` and `/scheduler/*` routes completely independently of the Gemini API.

---

### 11. Testing Strategy, Trade-offs & Future Work
**Q: How do you test the Gemini extraction pipeline deterministically without spending API credits in CI?**  
**A:** All HTTP/SDK boundaries are mocked (`respx` for RSS/HTML/backend client, injected fake SDK clients for `GeminiClient`), every database test runs against isolated `tmp_path` SQLite files, and our `101`-test offline suite (`pytest` + `pytest-asyncio` + Streamlit `AppTest`) exercises Gemini timeouts, HTTP `429` exponential backoff retries, daily-quota fail-fast, token/cost tracking, SQLite migrations, missing API keys, schema rejections, adversarial verification Cases A–F, valuation/competitor/historical confusion, leadership decoupling, active hiring verification, Markdown escaping, empty DBs, APScheduler lifecycle & concurrency locks, FastAPI endpoints, and all 6 workflows reorganized cleanly across the 3-page Streamlit UI without internet access or paid API credits. Separate CLI commands (`run.py ingest`, `run.py model-status`, `run.py extract --live`) validate live runs whenever `GEMINI_API_KEY` is provided.

**Q: What are the key trade-offs and future improvements?**  
**A:** Keeping verification deterministic/regex-based ensures sub-millisecond explainable checks without a second LLM call, at the trade-off of sensitivity to unusual English syntax or source punctuation spacing (`"WeTravel ’s"`), and running APScheduler in-process suits single-worker deployments cleanly without Redis/Celery overhead. Future enhancements include headless Playwright support for JS-heavy career pages, lightweight NER/dependency parsing for ambiguous entity roles, and an editorial review UI to approve `needs_review` items or trigger post-ingestion extraction on schedule.
