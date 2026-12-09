# AI_Signal_Trail — AI News Intelligence Platform

Repository: [KARTHIK122635/AI_Signal_Trail](https://github.com/KARTHIK122635/AI_Signal_Trail)

An AI-powered news intelligence platform that automates multi-source tech news ingestion, deduplication, deterministic story clustering, local `qwen3:8b` information extraction, independent entity-relationship fact verification, recency/signal ranking, SQLite persistence, and Markdown/JSON digest generation via FastAPI.

---

## 1. Project Title & Overview

**AI News Intelligence Platform** transforms heterogeneous RSS, Atom, and HTML technology feeds into a verified, source-grounded daily editorial digest organized into four categories:
1. **Fundraising**
2. **Talent / Leadership Moves**
3. **Startups Hiring**
4. **Company Spotlight**

All AI extraction runs locally through **Ollama** (`qwen3:8b`) with zero external LLM API keys or cloud token costs, protected by an independent deterministic `FactVerifier` so unverified claims or hallucinated source URLs never silently publish as verified facts.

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
- Run local Ollama `qwen3:8b` JSON extraction under strict Pydantic v2 validation and injection-hardened prompts (`<UNTRUSTED_ARTICLE_DATA>`).
- Verify extracted entities, entity roles, funding amounts/valuations, leadership moves, hiring activity, and complete `source_urls` deterministically outside the LLM (`FactVerifier`).
- Compile validated `edition.json` and readable `edition.md` digests, preserve historical editions in SQLite, and expose clean FastAPI publishing endpoints.

---

## 4. Key Features

- **Multi-Source Connectors (`app/ingestion/`):** Async HTTPX fetching for RSS 2.0, Atom 1.0 (`feedparser`), and static HTML pages (`BeautifulSoup4` + `lxml`) driven by `config/sources.yaml`.
- **Clean Text & URL Normalization (`app/processing/`):** Strips scripts, styles, navigation, and ads into `\n\n` paragraphs; strips `utm_*`, `fbclid`, `gclid`, and fragments while preserving meaningful query parameters.
- **Deduplication & Conflict-Guarded Clustering (`app/processing/`):** Uses RapidFuzz similarity alongside explicit conflict guards separating distinct events, rounds, versions, and milestones for the same company.
- **Local Qwen3 8B Inference (`app/extraction/`):** Connects strictly to local Ollama (`POST http://localhost:11434/api/chat`) with `<think>` stripping, structured JSON schema enforcement, SHA-256 unchanged-cluster caching, and `LLM_MOCK_MODE=true` for offline tests.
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
StoryClusters ─▶ relevance_filter (off-topic drop) ─▶ ExtractionService (cache + Ollama qwen3:8b)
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
- **Web API:** FastAPI + Uvicorn
- **Validation & Settings:** Pydantic v2 + `pydantic-settings` + `python-dotenv` + PyYAML
- **Async HTTP & Parsing:** HTTPX + Feedparser + BeautifulSoup4 + lxml
- **Similarity & Matching:** RapidFuzz
- **Persistence:** SQLite + SQLAlchemy 2.0
- **Local LLM Engine:** Ollama (`qwen3:8b`, local HTTP API only — zero external API keys)
- **Automated Testing:** Pytest + `pytest-asyncio` + `respx`

---

## 7. Project Directory Structure

```text
ai-news-intelligence/
├── app/
│   ├── __init__.py
│   ├── main.py                      # FastAPI factory & database lifespan setup
│   ├── pipeline.py                  # Phase 1, Phase 2 & Phase 3 orchestrators
│   ├── api/routes.py                # /, /health, POST /editions/generate, GET /editions/latest, GET /editions/{id}
│   ├── core/                        # config.py, exceptions.py, logging.py (with SecretRedactingFilter)
│   ├── ingestion/                   # base.py, rss_connector.py, html_connector.py, ingestion_service.py
│   ├── processing/                  # text_cleaner.py, url_normalizer.py, deduplicator.py, clustering.py
│   ├── extraction/                  # ollama_client.py, schemas.py, prompts.py, relevance_filter.py, extraction_service.py
│   ├── verification/                # fact_verifier.py
│   ├── ranking/                     # ranker.py
│   ├── digest/                      # generator.py, markdown_renderer.py
│   ├── schemas/                     # article.py, story.py, edition.py
│   └── storage/                     # database.py, models.py, repository.py
├── config/sources.yaml              # Enabled RSS, Atom, and HTML news sources
├── docs/
│   ├── SYSTEM_ARCHITECTURE.md
│   └── API_DOCUMENTATION.md
├── submission/
│   ├── DEMO_SCRIPT.md
│   └── TECHNICAL_INTERVIEW_PREP.md
├── examples/
│   ├── edition.json                 # Sample validated 4-section JSON digest
│   ├── edition.md                   # Sample rendered Markdown digest
│   ├── phase1_offline_sample.json
│   ├── phase2_eval_live_qwen.json
│   └── phase2_live_extractions_sample.json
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

Never commit `.env`, API keys, or local `.db` files (all excluded via `.gitignore`). Defaults work out of the box without any secret credentials:
- `DATABASE_URL="sqlite:///./data/news_intelligence.db"`
- `LOG_FILE="logs/application.log"`
- `LLM_PROVIDER="ollama"`
- `LLM_MOCK_MODE=true` (safe offline default; override via CLI `--live`)
- `OLLAMA_BASE_URL="http://localhost:11434"`
- `OLLAMA_MODEL="qwen3:8b"`
- `OLLAMA_TIMEOUT=180`
- `OLLAMA_NUM_CTX=8192`
- `OLLAMA_THINK=false`
- `EXTRACTION_LOW_CONFIDENCE_THRESHOLD=0.70`

---

## 10. Ollama and Qwen Configuration

FastAPI startup, `/editions/*` endpoints, and the automated `pytest` suite run completely offline without Ollama. To enable live local LLM extraction:
1. Install Ollama for Windows from Ollama's official release.
2. Pull the default local model once:
   ```powershell
   ollama pull qwen3:8b
   ```
3. Ensure Ollama is serving on `http://localhost:11434` (`ollama serve`), then check status:
   ```powershell
   python run.py model-status
   ```

The application does **not** automatically download models during startup and uses zero external/cloud LLM providers.

---

## 11. Database Information

`DatabaseManager` (`app/storage/database.py`) automatically creates `data/` and initializes 6 SQLAlchemy tables:
- `articles`: Canonical & duplicate-linked articles with `UniqueConstraint("normalized_url", "source_name")`.
- `story_clusters`: Deterministic SHA-256 event clusters preserving all member `source_urls`.
- `ingestion_runs`: Per-run Phase 1 source & article statistics.
- `story_extractions`: Phase 2 category JSON, exact `source_urls`, verification status, `needs_review` reasons, rank scores, and `cluster_content_hash` cache key (`UniqueConstraint("story_cluster_id")`).
- `extraction_runs`: Phase 2 execution telemetry.
- `editions`: Historical Phase 3 snapshots storing `edition_json`, `edition_markdown`, `total_stories`, and `section_counts_json`.

Initialize explicitly at any time via:

```powershell
python run.py init-db
```

---

## 12. Application Startup & CLI Execution

Start FastAPI (`http://127.0.0.1:8000`):

```powershell
python run.py
```

Execute pipeline stages individually from CLI:

```powershell
# Phase 1: Ingest configured sources and cluster events
python run.py ingest

# Phase 2: Extract, verify, and rank clusters (use --live for local qwen3:8b or --mock offline)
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

Complete verified sample outputs covering all four editorial sections (generated from live `qwen3:8b` extraction over `tests/fixtures/evaluation/phase2_eval_dataset.json`):
- JSON Edition: [examples/edition.json](examples/edition.json)
- Markdown Edition: [examples/edition.md](examples/edition.md)

Excerpt from `examples/edition.md`:

```markdown
# AI News Intelligence — Daily Digest (Verified Fixture Example Edition)

- **Edition:** `edition-2026-12-10-001`
- **Total Qualifying Stories:** 7

## 1. Fundraising

### VectorScale
- **Funding:** Round: Series B | Amount: $25 million
- **Investors:** Sequoia Capital, Index Ventures
- **Sources:** [techwire.example.com: vectorscale-series-b](https://techwire.example.com/news/vectorscale-series-b) | [venturepulse.example.com: vectorscale-25m](https://venturepulse.example.com/deals/vectorscale-25m)
- **Verification Status:** Verified (grounded against source articles)
```

---

## 15. Test Instructions

Run the complete offline test suite (`72` tests across Phases 1, 2, and 3 — requires no internet connection, Ollama daemon, or API key):

```powershell
python -m pip check
python -m pytest tests/ -v
```

---

## 16. Limitations

- **Static HTML Ingestion:** `HTMLConnector` uses HTTPX + `BeautifulSoup4` (`lxml`) without a headless browser, so JavaScript-only SPAs or anti-bot protected pages fail cleanly with source-level error logs.
- **Deterministic Fact Verification Scope:** `FactVerifier` enforces English syntactic role rules; unusual source punctuation spacing (e.g., `"WeTravel ’s Garib Mehdiyev"`) or uncorroborated headline-only fundraising snippets conservatively set `needs_review=true`.
- **Live Feed Category Mix:** Live TechCrunch / The Verge / Crunchbase snapshots yielded `FUNDRAISING` and `COMPANY_SPOTLIGHT` stories with zero `TALENT_LEADERSHIP_MOVES` or `STARTUPS_HIRING` stories; those two sections are validated on live `qwen3:8b` via the project evaluation dataset and automated test suite.
- **Conservative Publishing Policy:** Failed-verification items (`verified=false`) are excluded from editions, whereas factually verified items carrying review warnings (`needs_review=true`) remain labelled `Needs Review` unless `include_needs_review=false` (`--verified-only`) is specified.

---

## 17. Future Improvements

- Add optional Playwright / rendered-DOM extraction strategy for JavaScript-heavy startup career portals.
- Augment regex role extraction in `FactVerifier` with lightweight dependency parsing / NER disambiguation for ambiguous multi-entity headlines.
- Add an editorial triage endpoint/UI allowing human reviewers to inspect and approve `needs_review` items before scheduled digest publication.
- Add incremental scheduler integration (`run.py ingest -> extract -> generate-edition`) and webhook/email delivery adapters.

---

## 18. Submission & Interview Guides

- Live Demo Walkthrough: [submission/DEMO_SCRIPT.md](submission/DEMO_SCRIPT.md)
- Technical Interview Q&A: [submission/TECHNICAL_INTERVIEW_PREP.md](submission/TECHNICAL_INTERVIEW_PREP.md)

---

## 19. Author & Project Credits

Implemented as a complete end-to-end engineering submission for the **AI Engineer Intern — 3-Day Trial Task** assessment using Python, FastAPI, Pydantic, SQLite/SQLAlchemy, HTTPX, BeautifulSoup4, Feedparser, RapidFuzz, Ollama (`qwen3:8b`), and Pytest.
