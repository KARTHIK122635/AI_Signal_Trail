# Live Technical Demonstration Script (3–5 Minutes)

**Purpose:** Step-by-step live walkthrough guide for evaluating the **AI News Intelligence Platform** locally in Windows PowerShell. *(Note: This script documents executable commands to run live; do not treat this document as a claim that a video demo has been pre-recorded.)*

---

## Pre-Demo Verification (15 seconds)

Open Windows PowerShell in the project root directory (`ai-news-intelligence`) and verify the environment:

```powershell
.\.venv\Scripts\Activate.ps1
python --version
ollama list
```

Ensure `qwen3:8b` is installed locally (`ollama pull qwen3:8b` if not already present) and `ollama serve` is active in a background terminal when showing live AI extraction. *(If demonstrating offline mode, skip `ollama serve` and use `--mock` plus the API endpoints.)*

---

## Step 1: Project Introduction (20 seconds)

Explain the three-phase pipeline architecture:
- **Phase 1:** Multi-source RSS/Atom/HTML ingestion, HTML noise removal, UTM/tracking URL canonicalization, RapidFuzz deduplication, and conflict-guarded event clustering into SQLite.
- **Phase 2:** Off-topic filtering, local `qwen3:8b` structured extraction (`FUNDRAISING`, `TALENT_LEADERSHIP_MOVES`, `STARTUPS_HIRING`, `COMPANY_SPOTLIGHT`), independent deterministic entity-relationship verification, and recency/signal ranking.
- **Phase 3:** Verification-gated digest compilation into validated `edition.json`, readable `edition.md`, historical SQLite `editions`, and FastAPI delivery.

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

## Step 3: Local Qwen Model Status & Structured Extraction (60 seconds)

Verify local Ollama connectivity and run Phase 2 extraction on up to 10 clusters:

```powershell
python run.py model-status
python run.py extract --live --limit 10
```

**What to point out in the output:**
- **Zero external API keys / `$0.00` cloud cost:** Talks solely to `http://localhost:11434/api/chat` (`qwen3:8b`).
- **Four editorial categories + `IRRELEVANT` gating:** Off-topic/speculative items are dropped without deleting Phase 1 records.
- **Strict URL Authority:** Every `source_urls` array comes strictly from Phase 1 `StoryCluster` records, never from generated text.

---

## Step 4: Independent Fact Verification & Four-Category Output Inspection (45 seconds)

Inspect the verified fixture digest showing all four editorial sections (`examples/edition.json` and `examples/edition.md`):

```powershell
Get-Content examples\edition.md -Head 55
```

Highlight:
- Clean separation of **Verified** vs. **Needs Review** stories (e.g., `NovaCompute` flagged `Needs Review` due to contradictory `$20M` vs. `$35M` reports across two sources, even though `qwen3:8b` gave `0.95` confidence).
- Clickable Markdown source links preserved intact.
- Investor-role detection (e.g., catching when a headline investor `"Thrive"` is mis-extracted as the startup `"Formal"` and excluding failed-verification items from clean publication).

---

## Step 5: FastAPI Startup, Swagger UI & Edition Endpoints (45 seconds)

Start the FastAPI application:

```powershell
python run.py
```

In a second PowerShell window (or browser at `http://127.0.0.1:8000/docs`):

```powershell
# 1. Health & SQLite check
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/health"

# 2. Generate and persist a new digest edition from SQLite (works even if Ollama is stopped)
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/editions/generate" `
  -ContentType "application/json" `
  -Body '{"title": "Live Demo Digest", "include_needs_review": true}'

# 3. Retrieve latest edition JSON + Markdown
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/editions/latest"
```

---

## Step 6: Offline Automated Test Suite Summary (20 seconds)

Prove reproducibility with Ollama stopped and zero internet access:

```powershell
python -m pip check
python -m pytest tests/ -v
```

Highlight: **`72 passed, 0 failed`** (`40` Phase 1 + `26` Phase 2 + `6` Phase 3 tests) and `No broken requirements found.`
