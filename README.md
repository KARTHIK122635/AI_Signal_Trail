# AI_Signal_Trail — AI News Intelligence Platform

Repository: [KARTHIK122635/AI_Signal_Trail](https://github.com/KARTHIK122635/AI_Signal_Trail)

An AI-powered news intelligence platform that automates multi-source tech news ingestion, an hourly APScheduler ingestion loop, deduplication, deterministic story clustering, Google Gemini API (`gemini-3.5-flash`) information extraction with token/cost telemetry, independent entity-relationship fact verification, recency/signal ranking, SQLite persistence, Markdown/JSON digest generation via FastAPI, and a minimal light-theme Streamlit dashboard.

---

## 1. Project Title & Overview

**AI News Intelligence Platform** transforms heterogeneous RSS, Atom, and HTML technology feeds into a verified, source-grounded daily editorial digest organized into four categories:
1. **Fundraising**
2. **Talent / Leadership Moves**
3. **Startups Hiring**
4. **Company Spotlight**

Structured extraction runs through the official **`google-genai` Python SDK** (`gemini-3.5-flash`, configurable via `GEMINI_MODEL`) using environment-variable authentication (`GEMINI_API_KEY`) alongside an explicit offline `LLM_MOCK_MODE=true` toggle for deterministic testing. Every extraction is protected by an independent deterministic `FactVerifier` so unverified claims or hallucinated source URLs never silently publish as verified facts.

---

## 2. Problem Statement

Engineering leaders, founders, and technology analysts face noisy, duplicate coverage spread across dozens of RSS feeds and news sites. Standard summarizers suffer from three major failure modes:
- **Duplicate Clutter:** The same funding round or announcement appears across multiple outlets and tracking-parameter URLs (`?utm_source=...`).
- **LLM Hallucination:** Language models frequently invent missing funding amounts, confuse headline investors with startups, or fabricate citations.
- **Opaque Publishing:** Flat summaries rarely preserve provenance URLs, factual review flags, or reproducible ranking signals.

---

## 3. Objectives

- Collect startup, AI, fundraising, leadership, and hiring coverage reliably from configurable RSS/Atom and HTML sources with isolated per-source error handling.
- Clean HTML boilerplate, normalize canonical URLs cleanly, deduplicate copies, and group related reporting into deterministic `StoryCluster` records without losing source links.
- Run Google Gemini API (`gemini-3.5-flash`) JSON extraction under strict Pydantic v2 validation and injection-hardened prompts (`<UNTRUSTED_ARTICLE_DATA>`).
- Verify extracted entities, entity roles, funding amounts/valuations, leadership moves, hiring activity, and complete `source_urls` deterministically outside the LLM (`FactVerifier`).
- Compile validated `edition.json` and readable `edition.md` digests, preserve historical editions in SQLite, and expose clean FastAPI publishing endpoints.

---

## 4. Key Features

- **Multi-Source Connectors (`app/ingestion/`):** Async HTTPX fetching for RSS 2.0, Atom 1.0 (`feedparser`), and static HTML pages (`BeautifulSoup4` + `lxml`) driven by `config/sources.yaml`.
- **Clean Text & URL Normalization (`app/processing/`):** Strips scripts, styles, navigation, and ads into `\n\n` paragraphs; strips `utm_*`, `fbclid`, `gclid`, and fragments while preserving meaningful query parameters.
- **Deduplication & Conflict-Guarded Clustering (`app/processing/`):** Uses RapidFuzz similarity alongside explicit conflict guards separating distinct events, rounds, versions, and milestones for the same company.
- **Google Gemini API Integration (`app/extraction/`):** Connects via official `google-genai` SDK (`client.aio.models.generate_content` with `GenerateContentConfig` strict `response_json_schema` output), bounded retries with exponential backoff on transient failures/rate limits, SHA-256 unchanged-cluster caching, clear `LLMConfigurationError` when live keys are missing, and explicit `LLM_MOCK_MODE=true` support for offline testing.
- **Automated Ingestion Scheduler (`app/scheduler/`):** Integrates APScheduler 3.x (`AsyncIOScheduler`) into FastAPI lifespan to run Phase 1 multi-source ingestion every 60 minutes (first scheduled run occurs 60 minutes after startup), shares an `asyncio.Lock` concurrency guard (`409 Conflict` on manual overlap, safe skip on scheduled overlap), supports `start` / `pause` / `resume` / `stop` / `run-now` controls via FastAPI & Streamlit, and records `trigger_type` (`manual` vs `scheduled`), duration, execution status, and errors in SQLite.
- **Independent Entity-Relationship Fact Verification (`app/verification/`):** Validates company vs. investor roles, clause-bound funding amounts (excluding valuation figures, competitors, and historical raises), leadership announcement windows, active hiring signals, and complete `source_urls` equality.
- **Deterministic Recency & Signal Ranking (`app/ranking/`):** Scores stories `0–100` using Phase 1 `published_at` recency (`0–40`) and signal quality (`0–60`, rewarding verification & multi-source depth while penalizing `needs_review`).
- **Digest Builder, Persistence & REST API (`app/digest/`, `app/storage/`, `app/api/`):** Generates `edition.json` and `edition.md`, persists `6` SQLite tables via SQLAlchemy 2.0, and serves FastAPI endpoints with Swagger UI (`/docs`).

---

## 5. Complete System Architecture

See [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) for detailed component diagrams, ER schema, and error-handling flows.

```text
Phase 1: Ingestion & Clustering
config/sources.yaml ─▶ IngestionService (RSSConnector / HTMLConnector)
                            │
                            ▼
             clean_article_text + normalize_url
                            │
                            ▼
          ArticleDeduplicator ─▶ StoryClusterer ─▶ SQLite (articles, story_clusters, ingestion_runs)

Phase 2: Local AI Extraction, Grounding & Ranking
StoryClusters ─▶ relevance_filter (off-topic drop) ─▶ ExtractionService (cache + GeminiClient / Mock)
                                                               │
                                                               ▼
             FactVerifier (entity roles + exact URLs) ─▶ ranker ─▶ SQLite (story_extractions, extraction_runs)

Phase 3: Digest Compilation & FastAPI Delivery
story_extractions ─▶ DigestGenerator ─▶ EditionDocument (edition.json) + edition.md ─▶ SQLite (editions)
                                                                                             │
                                                                                             ▼
                                                       FastAPI (/editions/generate, /editions/latest, /editions/{id})
```

---

## 6. Technology Stack

- **Language / Runtime:** Python 3.11 (`3.11.9`)
- **Web API & UI Dashboard:** FastAPI + Uvicorn + Streamlit + Pandas
- **Validation & Settings:** Pydantic v2 + `pydantic-settings` + `python-dotenv` + PyYAML
- **Async HTTP & Parsing:** HTTPX + Feedparser + BeautifulSoup4 + lxml
- **Similarity & Matching:** RapidFuzz
- **Persistence:** SQLite + SQLAlchemy 2.0
- **LLM Engine:** Google Gemini API via official `google-genai` Python SDK (`gemini-3.5-flash`, plus offline `LLM_MOCK_MODE` switch and `api_metadata` usage/cost telemetry)
- **Automated Testing:** Pytest + `pytest-asyncio` + `respx` + Streamlit `AppTest`

---

## 7. Project Directory Structure

```text
ai-news-intelligence/
├── app/
│   ├── __init__.py
│   ├── main.py                      # FastAPI factory & database lifespan setup
│   ├── pipeline.py                  # Phase 1, Phase 2 & Phase 3 orchestrators
│   ├── api/
│   │   ├── routes.py                # /, /health, POST /editions/generate, GET /editions/latest, GET /editions/{id}
│   │   ├── dashboard_routes.py      # /system/status, /sources, /articles, /ingestion/run, /extractions, /extraction/run, /editions
│   │   └── scheduler_routes.py      # /scheduler/status, /start, /pause, /resume, /stop, /run-now
│   ├── scheduler/                   # APScheduler 3.x AsyncIOScheduler + shared concurrency guard
│   ├── core/                        # config.py, exceptions.py, logging.py (with SecretRedactingFilter)
│   ├── ingestion/                   # base.py, rss_connector.py, html_connector.py, ingestion_service.py
│   ├── processing/                  # text_cleaner.py, url_normalizer.py, deduplicator.py, clustering.py
│   ├── extraction/                  # gemini_client.py, schemas.py, prompts.py, relevance_filter.py, extraction_service.py
│   ├── verification/                # fact_verifier.py
│   ├── ranking/                     # ranker.py
│   ├── digest/                      # generator.py, markdown_renderer.py
│   ├── schemas/                     # article.py, story.py, edition.py, scheduler.py
│   └── storage/                     # database.py, models.py, repository.py
├── config/sources.yaml              # Enabled RSS, Atom, and HTML news sources
├── docs/
│   ├── SYSTEM_ARCHITECTURE.md
│   ├── API_DOCUMENTATION.md
│   └── STREAMLIT_DASHBOARD.md
├── .streamlit/config.toml           # Dark UI theme tokens & chart palettes
├── frontend/
│   ├── dashboard.py                 # Streamlit multipage entrypoint (st.navigation)
│   ├── api_client.py                # HTTPX backend client
│   ├── config.py                    # Theme palette & endpoint settings
│   ├── components/                  # sidebar, metric_cards, news_cards, status_badges
│   ├── app_pages/                   # dashboard_view, news_digest, settings
│   └── utils/                       # cache.py, formatting.py
├── submission/
│   ├── DEMO_SCRIPT.md
│   └── TECHNICAL_INTERVIEW_PREP.md
├── examples/
│   ├── edition_live_gemini.json     # Live Gemini 3.5 Flash verified digest (Valkai)
│   ├── edition_live_gemini.md       # Rendered Markdown matching edition_live_gemini.json
│   ├── edition.json                 # Pre-migration validated JSON digest sample
│   ├── edition.md                   # Rendered Markdown matching edition.json
│   ├── phase1_offline_sample.json
│   ├── phase2_eval_live_qwen.json   # Historical pre-Gemini archive snapshot
│   └── phase2_live_extractions_sample.json # Historical pre-Gemini archive snapshot
├── tests/                           # Offline Pytest suite & saved fixtures
├── audit/                           # Phase 1, 2, 3 & 4 audit reports and evidence logs
├── .env.example
├── .gitignore
├── pytest.ini
├── requirements.txt
└── run.py
```

---

## 8. Installation Instructions

Clone or navigate to the project root, create a Python 3.11 virtual environment, and install dependencies:

```powershell
git clone https://github.com/KARTHIK122635/AI_Signal_Trail.git
cd AI_Signal_Trail
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m pip check
```

---

## 9. Environment Setup

Copy the safe template `.env.example` to `.env` if you need custom local settings:

```powershell
Copy-Item .env.example .env
```

Never commit `.env`, API keys, or local `.db` files (all excluded via `.gitignore`). Safe offline test defaults work immediately with mock mode enabled:
- `DATABASE_URL="sqlite:///./data/news_intelligence.db"`
- `LOG_FILE="logs/application.log"`
- `HTTP_TIMEOUT=15.0`, `MAX_RETRIES=2`
- `INGESTION_SCHEDULER_ENABLED=true` (enables the APScheduler subsystem)
- `INGESTION_AUTO_START=true` (auto-starts periodic ingestion on FastAPI boot; first scheduled tick fires after `INGESTION_INTERVAL_MINUTES`)
- `INGESTION_INTERVAL_MINUTES=60` (interval in minutes between automated ingestion cycles)
- `LLM_PROVIDER="gemini"`
- `LLM_MOCK_MODE=true` (set `false` in `.env` or use CLI `--live` / UI switch for live Gemini API extraction)
- `GEMINI_API_KEY=` (required whenever `LLM_MOCK_MODE=false` or live mode is invoked)
- `GEMINI_MODEL="gemini-3.5-flash"`
- `GEMINI_TIMEOUT=60.0`
- `GEMINI_MAX_RETRIES=3`
- `GEMINI_BACKOFF_SECONDS=1.0`
- `EXTRACTION_LOW_CONFIDENCE_THRESHOLD=0.70`

---

## 10. Obtaining & Configuring a Gemini API Key

FastAPI startup, `/editions/*` endpoints, offline mock extraction, and the `pytest` suite run completely offline without a Gemini API key. To enable live extraction with `gemini-3.5-flash`:

1. Visit **Google AI Studio** (`https://aistudio.google.com/apikey`) and create a Gemini API key.
2. Open your local `.env` file (copied from `.env.example`) and set:
   ```env
   LLM_PROVIDER=gemini
   LLM_MOCK_MODE=false
   GEMINI_API_KEY=your_actual_gemini_api_key_here
   GEMINI_MODEL=gemini-3.5-flash
   ```
   Or set temporarily in PowerShell for the current session:
   ```powershell
   $env:GEMINI_API_KEY="your_actual_gemini_api_key_here"
   ```
3. Verify credentials and model availability cleanly (without sending generation prompts or consuming inference tokens):
   ```powershell
   python run.py model-status
   ```

If live Gemini inference is selected without `GEMINI_API_KEY`, the application fails immediately with an explicit **API Configuration Error** (`LLMConfigurationError`) rather than silently fabricating results or falling back to mock data.

---

## 11. Database Information

`DatabaseManager` (`app/storage/database.py`) automatically creates `data/` and initializes 6 SQLAlchemy tables:
- `articles`: Canonical & duplicate-linked articles with `UniqueConstraint("normalized_url", "source_name")`.
- `story_clusters`: Deterministic SHA-256 event clusters preserving all member `source_urls`.
- `ingestion_runs`: Per-run Phase 1 source & article statistics (`trigger_type`, `execution_status`, `duration_seconds`, `error_details`).
- `story_extractions`: Phase 2 category JSON, exact `source_urls`, verification status, `needs_review` reasons, rank scores, and `cluster_content_hash` cache key (`UniqueConstraint("story_cluster_id")`).
- `extraction_runs`: Phase 2 execution telemetry.
- `editions`: Historical Phase 3 snapshots storing `edition_json`, `edition_markdown`, `total_stories`, and `section_counts_json`.

Initialize explicitly at any time via:

```powershell
python run.py init-db
```

---

## 12. Application Startup & Dashboard Execution

Run both the FastAPI backend and the Streamlit Intelligence Dashboard using two PowerShell terminals:

**Terminal 1 — Start FastAPI Backend (`http://127.0.0.1:8000`):**
```powershell
cd ai-news-intelligence
.\.venv\Scripts\Activate.ps1
python run.py serve --host 127.0.0.1 --port 8000
```

**Terminal 2 — Start Streamlit Dashboard (`http://localhost:8501`):**
```powershell
cd ai-news-intelligence
.\.venv\Scripts\Activate.ps1
python -m streamlit run frontend/dashboard.py
```

(If port `8000` is already bound on your machine, start FastAPI on e.g. `--port 8010` and set `$env:BACKEND_API_URL="http://127.0.0.1:8010"` in Terminal 2 before launching Streamlit.)

See [docs/STREAMLIT_DASHBOARD.md](docs/STREAMLIT_DASHBOARD.md) for theme configuration, 6-page layout details, Gemini Live vs. Mock Mode vs. API Configuration Error indicators, and verification badge semantics.

Execute pipeline stages individually from CLI:

```powershell
# Phase 1: Ingest configured sources and cluster events
python run.py ingest

# Phase 2: Offline mock extraction vs. live Google Gemini (gemini-3.5-flash) extraction
python run.py extract --mock --limit 25
python run.py extract --live --limit 25

# Phase 3: Build edition from SQLite (and optionally export examples/)
python run.py generate-edition --output-dir examples
```

---

## 13. API Documentation & Example Requests

Full schemas and error codes are documented in [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md). Interactive Swagger UI is served at `http://127.0.0.1:8000/docs`.

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/` | Application metadata & phase indicator |
| `GET` | `/health` | Live SQLite database connectivity (`200` healthy / `503` unhealthy) |
| `POST` | `/editions/generate` | Compile, validate & persist edition from SQLite extractions |
| `GET` | `/editions/latest` | Retrieve most recently generated edition JSON + Markdown (`404` if empty) |
| `GET` | `/editions/{edition_id}` | Retrieve historical edition by ID (`404` if missing) |
| `GET` | `/system/status` | Backend, SQLite counts, Gemini API / Mock Mode / Config Error readiness |
| `GET` | `/sources` | Configured RSS/Atom/HTML news sources |
| `GET` | `/articles` | Persisted articles, source breakdown, and ingestion run telemetry |
| `POST` | `/ingestion/run` | Trigger Phase 1 pipeline safely (`409` if already running) |
| `GET` | `/scheduler/status` | Inspect automated scheduler enabled/running/paused state, next run, and run telemetry |
| `POST` | `/scheduler/start` | Start automated periodic ingestion (`400` if disabled) |
| `POST` | `/scheduler/pause` | Pause future scheduled runs without interrupting an active ingestion (`409` if stopped) |
| `POST` | `/scheduler/resume` | Resume paused scheduled runs (`409` if stopped) |
| `POST` | `/scheduler/stop` | Stop future scheduled runs gracefully (`wait=False`) without killing an in-flight run |
| `POST` | `/scheduler/run-now` | Trigger immediate manual ingestion via the shared concurrency guard (`409` if active) |
| `GET` | `/extractions` | Extracted stories, verification badges, and rank telemetry |
| `POST` | `/extraction/run` | Trigger Phase 2 extraction safely (`400` config error, `409` concurrent, `429` rate limit, `503` API unavailable) |
| `GET` | `/editions` | Historical editions summary list |

**PowerShell Example Requests:**

```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/health"

Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/editions/generate" `
  -ContentType "application/json" `
  -Body '{"title": "AI News Intelligence — Daily Digest", "include_needs_review": true}'

Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/editions/latest"
```

---

## 14. Sample Digest Output

Real live Google Gemini 3.5 Flash sample output (plus historical pre-migration sample outputs in [examples/README.md](examples/README.md)):
- Live Gemini JSON Edition: [examples/edition_live_gemini.json](examples/edition_live_gemini.json)
- Live Gemini Markdown Edition: [examples/edition_live_gemini.md](examples/edition_live_gemini.md)
- Historical Sample Edition: [examples/edition.json](examples/edition.json) / [examples/edition.md](examples/edition.md)

Excerpt from `examples/edition_live_gemini.md`:

```markdown
# AI News Intelligence — Daily Digest (Live Gemini 3.5 Flash Sample)

- **Edition:** `edition-live-gemini-2026-12-11-001`
- **Total Qualifying Stories:** 1

## 1. Fundraising

### Valkai
- **Funding:** Round: Series B
- **Investors:** Sequoia, Index, a16z
- **Published:** 2026-12-09 22:19 UTC
- **Summary:** AI drug discovery startup Valkai announced a Series B funding round that values the company at $1.5 billion.
- **Sources:** [techcrunch.com: ai-drug-discovery-startup-valkai-hits-1-5b-valua](https://techcrunch.com/2026/12/09/ai-drug-discovery-startup-valkai-hits-1-5b-valuation-after-checks-from-sequoia-index-a16z/)
- **Verification Status:** Verified (grounded against source articles)
```

---

## 15. Test Instructions

Run the complete offline test suite (`101` tests across Phases 1–3, Gemini client retry/timeout/daily-quota/usage tracking, APScheduler lifecycle & concurrency lock, FastAPI extensions, HTTPX frontend client, and Streamlit `AppTest` — requires no internet connection, Gemini API key, or paid API credits):

```powershell
python -m pip check
python -m pytest tests/ -v
```

---

## 16. Limitations

- **Static HTML Ingestion:** `HTMLConnector` uses HTTPX + `BeautifulSoup4` (`lxml`) without a headless browser, so JavaScript-only SPAs or anti-bot protected pages fail cleanly with source-level error logs.
- **Deterministic Fact Verification Scope:** `FactVerifier` enforces English syntactic role rules; unusual source punctuation spacing (e.g., `"WeTravel ’s Garib Mehdiyev"`) or uncorroborated headline-only fundraising snippets conservatively set `needs_review=true`.
- **Live Feed Category Mix & Free-Tier Quota:** Live TechCrunch / The Verge / Crunchbase snapshots under Google Gemini Free Tier (`20` requests/day cap) produced verified live `FUNDRAISING` (`Valkai`) coverage cleanly before quota limit; `TALENT_LEADERSHIP_MOVES`, `STARTUPS_HIRING`, and `COMPANY_SPOTLIGHT` remain thoroughly verified across evaluation fixtures and deterministic automated tests.
- **Single-Worker Scheduler Guard:** APScheduler runs safely in single-process FastAPI deployments (`--workers 1`); multi-worker deployments disable in-process scheduling automatically unless a dedicated scheduler/distributed lock is added.
- **Conservative Publishing Policy:** Failed-verification items (`verified=false`) are excluded from editions, whereas factually verified items carrying review warnings (`needs_review=true`) remain labelled `Needs Review` unless `include_needs_review=false` (`--verified-only`) is specified.

---

## 17. Future Improvements

- Add optional Playwright / rendered-DOM extraction strategy for JavaScript-heavy startup career portals.
- Augment regex role extraction in `FactVerifier` with lightweight dependency parsing / NER disambiguation for ambiguous multi-entity headlines.
- Add an editorial triage endpoint/UI allowing human reviewers to inspect and approve `needs_review` items before scheduled digest publication.
- Chain post-ingestion extraction/edition triggers (`ingest -> extract -> generate-edition`) and webhook/email delivery adapters onto the existing hourly scheduler.

---

## 18. Submission & Interview Guides

- Live Demo Walkthrough: [submission/DEMO_SCRIPT.md](submission/DEMO_SCRIPT.md)
- Technical Interview Q&A: [submission/TECHNICAL_INTERVIEW_PREP.md](submission/TECHNICAL_INTERVIEW_PREP.md)

---

## 19. Author & Project Credits

Implemented as a complete end-to-end engineering submission for the **AI Engineer Intern — 3-Day Trial Task** assessment using Python, FastAPI, Pydantic, SQLite/SQLAlchemy, HTTPX, BeautifulSoup4, Feedparser, RapidFuzz, Google Gemini API (`google-genai` / `gemini-3.5-flash`), APScheduler, Streamlit, and Pytest.
