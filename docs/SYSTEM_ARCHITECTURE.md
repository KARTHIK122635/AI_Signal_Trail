# System Architecture — AI News Intelligence Platform

This document describes the active architecture of the **AI News Intelligence Platform** (Phases 1–3 backend + Google Gemini extraction + Streamlit dashboard).

---

## 1. High-Level Architecture

The platform is a modular pipeline backed by SQLite (SQLAlchemy 2.0), Google Gemini API extraction (`google-genai` / `gemini-3.5-flash`) with token/cost telemetry (`api_metadata`), an explicit offline mock mode, FastAPI REST endpoints, an APScheduler hourly ingestion loop, and a Streamlit dashboard:

```mermaid
flowchart LR
    CFG["config/sources.yaml and .env"] --> ING["Phase 1: IngestionService"]
    ING --> PROC["Phase 1: TextCleaner, UrlNormalizer, Deduplicator, StoryClusterer"]
    PROC --> DB[("SQLite DB")]
    DB --> REL["Phase 2: relevance_filter"]
    REL --> EXT["Phase 2: ExtractionService and GeminiClient (gemini-3.5-flash)"]
    EXT --> VER["Phase 2: FactVerifier (Deterministic)"]
    VER --> RNK["Phase 2: Deterministic Ranker"]
    RNK --> DB
    DB --> DIG["Phase 3: DigestGenerator and Markdown Renderer"]
    DIG --> DB
    DB --> API["FastAPI REST API (/editions/*, /system/status, /ingestion/*, /extraction/*)"]
    API --> UI["Streamlit Three-Page Dashboard"]
```

---

## 2. Component Architecture

| Package / Module | Core Classes & Functions | Responsibility |
| --- | --- | --- |
| `app/core/` | `Settings`, `get_settings`, `load_sources_config`, `setup_logging`, custom exceptions | Centralized Pydantic Settings, YAML source loader, rotating logs with `SecretRedactingFilter` (redacting `GEMINI_API_KEY`), and typed exception hierarchy (`IngestionError`, `LLMConfigurationError`, `LLMRateLimitError`, `LLMTimeoutError`, `LLMUnavailableError`, `StorageError`). |
| `app/ingestion/` | `BaseConnector`, `RSSConnector`, `HTMLConnector`, `IngestionService` | Async HTTPX connectors fetching RSS 2.0, Atom 1.0, and static HTML pages with retry/timeout handling and independent source-level failure isolation. |
| `app/processing/` | `clean_article_text`, `normalize_url`, `ArticleDeduplicator`, `StoryClusterer` | Noise-stripped multi-paragraph extraction, UTM/tracking query removal, explainable duplicate grouping (`duplicate_group`), and deterministic SHA-256 event clustering (`StoryCluster`). |
| `app/extraction/` | `GeminiClient`, `ExtractionService`, `evaluate_cluster_relevance`, `prompts.py`, `schemas.py` | Official `google-genai` SDK structured JSON extraction (`FUNDRAISING`, `TALENT_LEADERSHIP_MOVES`, `STARTUPS_HIRING`, `COMPANY_SPOTLIGHT`, `IRRELEVANT`), injection-fenced prompts, bounded exponential backoff retries, explicit mock mode, and SHA-256 cluster cache skipping. |
| `app/verification/` | `FactVerifier` | Independent deterministic entity-relationship verifier checking complete `source_urls`, company vs. investor roles, valuation/competitor/historical exclusion, leadership links, active hiring cues, and conservative `needs_review` flagging. |
| `app/ranking/` | `score_extraction`, `rank_extractions`, `compute_recency_score` | Deterministic `0–100` ranking combining Phase 1 `published_at` recency (`0–40`) and signal quality (`0–60`). |
| `app/digest/` | `DigestGenerator`, `render_edition_markdown`, `write_edition_files` | Phase 3 edition assembly, deduplication, verification-gated filtering, Pydantic validation, and safe Markdown rendering (`edition.json`, `edition.md`). |
| `app/storage/` | `DatabaseManager`, `NewsRepository`, ORM tables | Transactional SQLite persistence across all 6 tables with idempotent upserts and historical edition preservation. |
| `app/api/` & `app/main.py` | `create_app`, `router`, `dashboard_router`, `scheduler_router` | FastAPI lifespan management, DB & APScheduler startup/shutdown, concurrency locks (`ingestion_lock`, `extraction_lock`), edition routes, scheduler controls, and dashboard endpoints. |
| `app/scheduler/` | `IngestionSchedulerService` | APScheduler 3.x `AsyncIOScheduler` orchestrating 60-minute Phase 1 ingestion (`max_instances=1`, `coalesce=True`), shared `asyncio.Lock` concurrency guard, multi-worker protection, and SQLite run-history hydration. |
| `frontend/` | `dashboard.py`, `BackendAPIClient`, components & 3 pages (`Dashboard`, `News Digest`, `Settings`) | Minimal light-theme multipage Streamlit SaaS dashboard communicating exclusively via HTTPX to FastAPI. |
| `app/pipeline.py` & `run.py` | `run_ingestion_pipeline`, `run_phase2_pipeline`, `run_phase3_pipeline` | Sequential pipeline orchestrators and CLI entrypoint (`serve`, `init-db`, `ingest`, `model-status`, `extract`, `generate-edition`). |

---

## 3. End-to-End Data Flow

```mermaid
sequenceDiagram
    participant CLI as "CLI / UI Trigger"
    participant P1 as "Phase 1 Ingestion and Clustering"
    participant DB as "SQLite (NewsRepository)"
    participant P2 as "Phase 2 Extraction, Verifier, Ranker"
    participant Gemini as "Google Gemini API (gemini-3.5-flash)"
    participant P3 as "Phase 3 DigestGenerator and API"

    CLI->>P1: ingest (CLI or POST /ingestion/run)
    P1->>P1: Fetch RSS/Atom/HTML -> Clean Text -> Normalize URLs
    P1->>P1: Deduplicate -> Cluster with conflict guards
    P1->>DB: Save articles, story_clusters, ingestion_runs

    CLI->>P2: extract --live (or POST /extraction/run)
    P2->>DB: Load StoryClusters and check content hash cache
    P2->>P2: Deterministic off-topic relevance_filter
    P2->>Gemini: client.aio.models.generate_content(response_json_schema=schema)
    Gemini-->>P2: Structured JSON payload + usage_metadata
    P2->>P2: Strip model URLs, bind exact Phase 1 cluster URLs
    P2->>P2: Independent FactVerifier + deterministic Ranker
    P2->>DB: Save story_extractions and extraction_runs

    P3->>DB: POST /editions/generate reads verified extractions
    P3->>P3: Deduplicate, preserve needs_review badges, render edition.md
    P3->>DB: Save EditionORM (edition_json, edition_markdown)
    P3-->>CLI: Return EditionGenerateResponse / EditionDetailResponse
```

---

## 4. Pipeline Stage Details

### 4.1 Phase 1: Ingestion, Normalization, Deduplication & Clustering
- **Automated Ingestion Scheduler (`app/scheduler/ingestion_scheduler.py`):** Uses APScheduler 3.x (`AsyncIOScheduler` running in UTC inside FastAPI's asyncio event loop) configured via `INGESTION_SCHEDULER_ENABLED=true`, `INGESTION_AUTO_START=true`, and `INGESTION_INTERVAL_MINUTES=60`. On boot, `DatabaseManager.init_db()` initializes/upgrades SQLite first, then `IngestionSchedulerService` hydrates historical run metadata from `ingestion_runs` and schedules the first automatic ingestion `60` minutes later (no unprompted boot-time run). Manual runs (`/ingestion/run`, `/scheduler/run-now`) and scheduled runs pass through `execute_ingestion()` sharing a single `asyncio.Lock` (`max_instances=1`, `coalesce=True`, `misfire_grace_time=300`): manual requests while active return `HTTP 409 Conflict`, while overlapping scheduled ticks skip cleanly. Deployment note: because this lock is in-process, automated scheduling blocks itself if `WEB_CONCURRENCY > 1` or `UVICORN_WORKERS > 1`; multi-worker deployments must use a single scheduler worker or an external distributed lock. Independent of Gemini API availability.
- **Ingestion (`app/ingestion/`):** Reads enabled sources from `config/sources.yaml` (`rss`, `atom`, `html`). `RSSConnector` uses HTTPX + `feedparser`; `HTMLConnector` uses HTTPX + `BeautifulSoup4` + `lxml` with configurable CSS/URL rules and follows article links concurrently (bounded semaphore). Missing dates remain `None` (never invented).
- **Text & URL Processing (`app/processing/`):**
  - `clean_article_text()` removes `<script>`, `<style>`, `<nav>`, `<footer>`, `<aside>`, ad/cookie blocks, normalizes Unicode (`NFKC`), preserves paragraphs (`\n\n`), and marks incomplete/title-only records explicitly (`partial` / `fallback`).
  - `normalize_url()` lowercases scheme/host, strips default ports and fragments, removes `utm_*` and tracking parameters (`fbclid`, `gclid`, `mc_cid`, etc.), sorts remaining query parameters deterministically, and normalizes trailing slashes.
- **Deduplication vs. Clustering:**
  - `ArticleDeduplicator` identifies copies/syndicated reprints via identical `normalized_url`, `content_hash`, or high RapidFuzz title/text thresholds (`DEDUP_TITLE_THRESHOLD=84.0`, `DEDUP_TEXT_THRESHOLD=72.0`, `DEDUP_COMBINED_THRESHOLD=80.0`) after normalizing `$20M` ↔ `20 million`.
  - `StoryClusterer` groups related multi-outlet reports covering the same real-world event (`CLUSTER_TITLE_THRESHOLD=58.0`, `CLUSTER_COMBINED_THRESHOLD=56.0`), protected by `has_conflicting_event_facts()` (separating distinct events for the same company, conflicting funding rounds/amounts, version numbers, leadership moves, IPO/deal milestones, and single-outlet time/similarity gaps). Each cluster gets a deterministic SHA-256 `cluster_id` and preserves all `source_urls`.

### 4.2 Phase 2: Google Gemini Extraction, Verification & Ranking
- **Gemini API Integration (`app/extraction/gemini_client.py`):** Uses the official `google-genai` Python SDK (`client.aio.models.generate_content` with `GenerateContentConfig(response_mime_type="application/json", response_json_schema=EXTRACTION_JSON_SCHEMA)` and `HttpOptions` millisecond timeout conversion). Probes model availability via free metadata lookup `client.aio.models.get(model=...)` (`0` inference tokens), fails fast with `LLMConfigurationError` when `GEMINI_API_KEY` is missing/invalid in live mode, and applies bounded exponential backoff retries (`GEMINI_MAX_RETRIES`, `GEMINI_BACKOFF_SECONDS`) strictly on transient errors (`429`, `5xx`, timeouts, connection drops). Never leaks `GEMINI_API_KEY` in logs or responses.
- **Prompt & Injection Hardening (`app/extraction/prompts.py`):** Wraps source articles in `<UNTRUSTED_ARTICLE_DATA>` boundaries, neutralizes closing tags inside raw text, and restricts output strictly to `FUNDRAISING`, `TALENT_LEADERSHIP_MOVES`, `STARTUPS_HIRING`, `COMPANY_SPOTLIGHT`, or `IRRELEVANT`.
- **URL Authority (`ExtractionService._collect_complete_cluster_urls`):** Always populates `source_urls` from the Phase 1 `StoryCluster` and logs/strips any unsolicited `source_urls` emitted by the model.
- **Independent Fact Verification (`app/verification/fact_verifier.py`):**
  - Splits every article into `SourceSentence` items preserving `(article_idx, paragraph_idx, sent_idx_in_article, is_headline)`.
  - Verifies **exact complete URL set membership** (no missing, modified, or fabricated URLs).
  - Separates **funded company** vs. **investor role** grammatical clauses (`from ...`, `led by ...`, `backed by ...`, `<Investor> backs ...`, `_entity_in_non_funding_affiliation`) and expands carefully bounded same-article context while halting on competing funded subjects (`_mentions_other_funding_subject`).
  - Splits compound/relative clauses (`RivalY that raised $50M...`), strips valuation spans (`_VALUATION_SPAN_RE`), detects historical raises vs. active rounds, and flags multi-amount/multi-round contradictions.
  - Verifies leadership moves within bounded per-person windows (`_mentions_other_person` stops cross-person leakage) and requires active hiring cues (`_ACTIVE_HIRING_CUE_RE`) for hiring items.
  - Enforces a conservative `needs_review` policy: model `confidence` (`>= 0.70`) **never** overrides failed verification or warnings.
- **Deterministic Ranking (`app/ranking/ranker.py`):** Computes `rank_score` (`0–100`) = `recency_score` (`0–40`, strictly from Phase 1 `published_at`, conservative `10.0` when missing) + `signal_quality_score` (`0–60`, category base + multi-source corroboration + field completeness + `+8.0` clean verified / `-10.0` `needs_review` / `-18.0` failed verification).

### 4.3 Phase 3: Digest Generation & FastAPI Delivery
- **`DigestGenerator` (`app/digest/generator.py`):** Reads persisted `StoryExtractionORM` rows, excludes `status != "extracted"`, `IRRELEVANT`, failed verification (`verified=false`), duplicate clusters/URLs/signatures (`token_sort_ratio >= 85.0` within category+entity), maps verified extractions strictly without LLM calls (grounding `company` for leadership moves and deterministic `summary` for hiring/spotlight items), preserves `needs_review` status (`verification_status: "verified" | "needs_review"`), validates `EditionDocument`, and renders `edition.md` via `render_edition_markdown()`.
- **FastAPI & Streamlit Delivery (`app/api/routes.py`, `app/api/dashboard_routes.py`, `frontend/`):** Exposes `/`, `/health`, `/docs`, `POST /editions/generate`, `GET /editions/latest`, `GET /editions/{edition_id}`, `/system/status`, `/sources`, `/articles`, `POST /ingestion/run`, `/extractions`, `POST /extraction/run`, and `/editions`. `POST /editions/generate` operates solely from SQLite and remains completely decoupled from Gemini API availability.

---

## 5. SQLite Data Persistence Schema

```mermaid
erDiagram
    STORY_CLUSTERS ||--o{ ARTICLES : contains
    STORY_CLUSTERS ||--o| STORY_EXTRACTIONS : produces
    STORY_CLUSTERS {
        int id PK
        string cluster_id UK
        string representative_title
        string source_urls_json
        datetime latest_published_at
    }
    ARTICLES {
        int id PK
        string normalized_url
        string source_name
        string cluster_id FK
        string duplicate_group
    }
    STORY_EXTRACTIONS {
        int id PK
        string story_cluster_id UK,FK
        string status
        string category
        text extracted_data_json
        bool verified
        bool needs_review
        float rank_score
        string cluster_content_hash
    }
    INGESTION_RUNS {
        int id PK
        string run_id UK
        string trigger_type
        string execution_status
        float duration_seconds
        int valid_articles
        int story_clusters_created
        text error_details
    }
    EXTRACTION_RUNS {
        int id PK
        string run_id UK
        int clusters_processed
        int verified_count
        int needs_review_count
    }
    EDITIONS {
        int id PK
        string edition_id UK
        string edition_date
        datetime generated_at
        text edition_json
        text edition_markdown
        int total_stories
        text section_counts_json
    }
```

---

## 6. Error-Handling Flow

```mermaid
flowchart TD
    REQ["Operation / Request"] --> TYPE{"Failure Category"}
    TYPE -->|"RSS / HTML network or parse error"| ISOL["Log warning, increment sources_failed, continue remaining sources"]
    TYPE -->|"Missing GEMINI_API_KEY or 401/403 (live mode)"| CFGERR["Raise LLMConfigurationError -> CLI exit 1 / HTTP 400 / UI 'API Configuration Error'"]
    TYPE -->|"Gemini 429 rate limit, timeout, or 5xx"| GEM["Bounded exponential backoff retry -> LLMRateLimitError (429) or LLMUnavailableError (503)"]
    TYPE -->|"API request while offline or in mock mode"| SAFE["FastAPI and /editions/* continue using persisted SQLite extractions"]
    TYPE -->|"Invalid LLM JSON or hallucinated fact"| FLAG["Exclude failed item from edition or flag verified=false, needs_review=true"]
    TYPE -->|"Missing edition or invalid API payload"| HTTP4["Return HTTP 404 or HTTP 422 without stack trace"]
    TYPE -->|"SQLite unreachable"| HTTP5["Return HTTP 503 with sanitized error detail; log server-side"]
```
