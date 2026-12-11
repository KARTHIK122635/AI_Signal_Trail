# Live Technical Demonstration Script (3–5 Minutes)

**Purpose:** Step-by-step live walkthrough guide for evaluating the **AI News Intelligence Platform** locally in Windows PowerShell. *(Note: This script documents executable commands to run live; do not treat this document as a claim that a video demo has been pre-recorded.)*

---

## Pre-Demo Verification (15 seconds)

Open Windows PowerShell in the project root directory (`ai-news-intelligence`) and verify the environment:

```powershell
.\.venv\Scripts\Activate.ps1
python --version
python run.py model-status
```

When running live Google Gemini extraction (`gemini-3.5-flash`), ensure `.env` sets `GEMINI_API_KEY=<your-key>` and `LLM_MOCK_MODE=false`. When running offline without an API key, leave `LLM_MOCK_MODE=true` and use `--mock` plus the API/dashboard endpoints.

---

## Step 1: Project Introduction (20 seconds)

Explain the three-phase pipeline and Streamlit interface:
- **Phase 1:** Multi-source RSS/Atom/HTML ingestion, HTML noise removal, UTM/tracking URL canonicalization, RapidFuzz deduplication, and conflict-guarded event clustering into SQLite.
- **Phase 2:** Off-topic filtering, Google Gemini API (`gemini-3.5-flash` via `google-genai`) structured JSON extraction (`FUNDRAISING`, `TALENT_LEADERSHIP_MOVES`, `STARTUPS_HIRING`, `COMPANY_SPOTLIGHT`) with `api_metadata` token/cost telemetry, independent deterministic entity-relationship verification (`FactVerifier`), and recency/signal ranking.
- **Phase 3 & Frontend:** Verification-gated digest compilation into validated `edition.json`, readable `edition.md`, historical SQLite `editions`, FastAPI delivery, and the streamlined 3-page Streamlit SaaS dashboard.

---

## Step 2: Phase 1 Ingestion, Deduplication & Clustering (45 seconds)

Initialize SQLite and run multi-source ingestion from `config/sources.yaml`:

```powershell
python run.py init-db
python run.py ingest
```

**What to point out in the JSON output:**
- `sources_succeeded` vs. independent per-source error isolation (`sources_failed` never crashes healthy feeds).
- `duplicate_articles_identified` & `duplicate_groups_merged` (`ArticleDeduplicator`).
- `story_clusters_created` with preserved multi-source URLs and conflict guards separating distinct events for the same company.

---

## Step 3: Gemini Model Status & Structured Extraction (60 seconds)

Verify Gemini API readiness and run Phase 2 extraction (live with `GEMINI_API_KEY`, or offline with `--mock`):

```powershell
python run.py model-status
python run.py extract --mock --limit 10
# Or with GEMINI_API_KEY configured in .env / environment:
python run.py extract --live --limit 10
```

**What to point out in the output:**
- **Strict Configuration Fail-Fast:** Live extraction fails explicitly with `LLMConfigurationError` if `GEMINI_API_KEY` is missing rather than fabricating responses.
- **Four editorial categories + `IRRELEVANT` gating:** Off-topic/speculative items are dropped without deleting Phase 1 records.
- **Strict URL Authority:** Every `source_urls` array comes strictly from Phase 1 `StoryCluster` records, never from model-generated text.

---

## Step 4: Independent Fact Verification & Four-Category Output Inspection (45 seconds)

Inspect the verified live Gemini sample digest (`examples/edition_live_gemini.md` / `examples/edition_live_gemini.json`) alongside the full 4-section historical sample (`examples/edition.md`):

```powershell
Get-Content examples\edition_live_gemini.md -Head 35
```

Highlight:
- Clean separation of **Verified** vs. **Needs Review** stories (e.g., `Valkai` Series B verified with TechCrunch URL and `amount=null` so valuation `$1.5B` is never confused with raised funds, while empty editorial sections are rendered transparently without fabrication).
- Clickable Markdown source links preserved intact.
- Investor-role detection (catching when a headline investor is mis-extracted as the funded startup company, handling `checks from` / `nabs from` phrasing, and excluding failed-verification items from publication).

---

## Step 5: FastAPI Startup, Swagger UI & Streamlit Dashboard (60 seconds)

Start FastAPI in Terminal 1:

```powershell
python run.py serve --host 127.0.0.1 --port 8000
```

Start the Streamlit Dashboard in Terminal 2:

```powershell
python -m streamlit run frontend/dashboard.py
```

Inspect interactive Swagger UI at `http://127.0.0.1:8000/docs` or browse all 3 Streamlit pages at `http://localhost:8501` (`Dashboard`, `News Digest`, `Settings` — with scheduler controls and the `Advanced information` diagnostics drawer):

```powershell
# 1. Health & Gemini runtime status check
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/system/status"

# 2. Check hourly ingestion scheduler state (60-minute interval)
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/scheduler/status"

# 3. Generate and persist a new digest edition from SQLite (works completely offline without Gemini key)
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/editions/generate" `
  -ContentType "application/json" `
  -Body '{"title": "Live Demo Digest", "include_needs_review": true}'

# 4. Retrieve latest edition JSON + Markdown
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/editions/latest"
```

---

## Step 6: Offline Automated Test Suite Summary (20 seconds)

Prove reproducibility with zero network access or live Gemini API key:

```powershell
python -m pip check
python -m pytest tests/ -v
```

Highlight: **`101 passed, 0 failed`** and `No broken requirements found.`
