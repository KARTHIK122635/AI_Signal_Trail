# API Documentation — AI News Intelligence Platform

**Base URL (Local Default):** `http://127.0.0.1:8000`  
**Interactive Docs:** `http://127.0.0.1:8000/docs` (Swagger UI) and `/redoc`  
**LLM Independence:** `/`, `/health`, `/sources`, `/articles`, `/editions/*`, `/scheduler/*`, and offline mock extraction operate purely against persisted SQLite data without requiring live Gemini calls or API keys. Live extraction (`POST /extraction/run` with `mock_mode=false`) invokes Google Gemini (`gemini-3.5-flash`) cleanly via `GEMINI_API_KEY` and captures `usage_metadata` token/cost telemetry cleanly.

---

## 1. Endpoint Overview

| Method | Path | Purpose | Success Code | Error Codes |
| --- | --- | --- | --- | --- |
| `GET` | `/` | Application metadata & phase status | `200` | — |
| `GET` | `/health` | Application & live SQLite connectivity check | `200` | `503` |
| `GET` | `/docs` | Swagger OpenAPI UI | `200` | — |
| `POST` | `/editions/generate` | Compile, validate & save an edition from SQLite extractions | `200` | `422`, `500`, `503` |
| `GET` | `/editions/latest` | Retrieve most recently generated edition (JSON + Markdown) | `200` | `404`, `503` |
| `GET` | `/editions/{edition_id}` | Retrieve historical edition by ID | `200` | `404`, `503` |
| `GET` | `/system/status` | System health, SQLite counts, and Gemini / Mock Mode / Config Error status | `200` | — |
| `GET` | `/sources` | Configured RSS, Atom, and HTML news sources | `200` | `500` |
| `GET` | `/articles` | Persisted articles, source breakdown, and recent ingestion runs | `200` | `503` |
| `POST` | `/ingestion/run` | Trigger Phase 1 ingestion pipeline (lock-protected) | `200` | `400`, `409`, `500`, `503` |
| `GET` | `/scheduler/status` | Inspect automated scheduler state, interval, next/last run, and errors | `200` | — |
| `POST` | `/scheduler/start` | Start automated 60-minute ingestion scheduler | `200` | `400`, `409` |
| `POST` | `/scheduler/pause` | Pause future scheduled runs cleanly | `200` | `409` |
| `POST` | `/scheduler/resume` | Resume paused scheduled runs and recompute next run | `200` | `409` |
| `POST` | `/scheduler/stop` | Stop future scheduled runs without killing active run | `200` | — |
| `POST` | `/scheduler/run-now` | Trigger immediate manual ingestion under shared concurrency lock | `200` | `400`, `409`, `500`, `503` |
| `GET` | `/extractions` | Filterable extracted stories + verification badges + run stats | `200` | `503` |
| `POST` | `/extraction/run` | Trigger Phase 2 extraction (Gemini Live or Mock Mode, lock-protected) | `200` | `400`, `409`, `429`, `500`, `503` |
| `GET` | `/editions` | List stored historical edition summaries newest first | `200` | `503` |

---

## 2. System Endpoints

### `GET /`
Returns basic application metadata.

**Example Response (`200 OK`):**
```json
{
  "app_name": "AI News Intelligence Platform",
  "version": "0.1.0",
  "environment": "development",
  "phase": "phase-3-digest-generation",
  "status": "running",
  "docs_url": "/docs"
}
```

### `GET /health`
Executes `SELECT 1` via `DatabaseManager.check_connection()` to verify SQLite health.

**Healthy Response (`200 OK`):**
```json
{
  "status": "healthy",
  "database_status": "healthy",
  "database_connected": true,
  "version": "0.1.0",
  "app_name": "AI News Intelligence Platform"
}
```

**Unhealthy Database Response (`503 Service Unavailable`):**
```json
{
  "status": "unhealthy",
  "database_status": "unhealthy",
  "database_connected": false,
  "version": "0.1.0",
  "app_name": "AI News Intelligence Platform"
}
```

---

## 3. Edition Endpoints

### `POST /editions/generate`
Reads persisted Phase 2 `story_extractions` from SQLite, excludes unverified (`verified=false`), irrelevant, and duplicate records, groups qualifying stories into the four editorial sections (`fundraising`, `talent_leadership_moves`, `startups_hiring`, `company_spotlight`), preserves `needs_review` statuses, renders Markdown, validates `EditionDocument`, and saves a new historical row in `editions`. Supports zero eligible stories cleanly.

**Request Body (Optional JSON `EditionGenerateRequest`):**
- `title` (`string | null`, optional, 1–256 chars): Custom digest title. Defaults to `"AI News Intelligence — Daily Digest"`.
- `include_needs_review` (`bool`, optional, default `true`): When `true`, factually grounded items carrying depth/ambiguity warnings (`verified=true, needs_review=true`) are included with explicit `verification_status: "needs_review"`; when `false`, only clean `needs_review=false` items are included.
- `extra="forbid"`: Unknown fields are rejected with `422`.

**PowerShell Examples:**
```powershell
# Default edition generation (empty body allowed)
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/editions/generate"

# Custom title & strict verified-only mode
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/editions/generate" `
  -ContentType "application/json" `
  -Body '{"title": "AI News Intelligence — Verified Only", "include_needs_review": false}'
```

**Success Response (`200 OK`, `EditionGenerateResponse`):**
```json
{
  "status": "success",
  "message": "Edition generated successfully",
  "edition_id": "edition-2026-12-09-002",
  "total_stories": 11,
  "section_counts": {
    "fundraising": 3,
    "talent_leadership_moves": 0,
    "startups_hiring": 0,
    "company_spotlight": 8
  },
  "generated_at": "2026-12-09T18:52:20.461394Z"
}
```

**Error Responses:**
- `422 Unprocessable Entity`: Invalid JSON body, invalid types, or unrecognized request keys (`extra="forbid"`).
- `503 Service Unavailable`: `{"detail": "Database connection is unavailable."}` or `{"detail": "Database operation failed while generating edition."}` (no stack trace exposed).
- `500 Internal Server Error`: Sanitized generic message if an unexpected failure occurs.

---

### `GET /editions/latest`
Retrieves the most recently generated edition ordered by `(generated_at DESC, id DESC)`.

**PowerShell Example:**
```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/editions/latest"
```

**Success Response (`200 OK`, `EditionDetailResponse`):**
```json
{
  "edition_id": "edition-2026-12-10-001",
  "generated_at": "2026-12-09T18:52:20.287281Z",
  "date": "2026-12-09",
  "title": "AI News Intelligence — Daily Digest",
  "total_stories": 7,
  "section_counts": {
    "fundraising": 4,
    "talent_leadership_moves": 1,
    "startups_hiring": 1,
    "company_spotlight": 1
  },
  "sections": {
    "fundraising": [
      {
        "story_cluster_id": "eval-cluster-01",
        "summary": "VectorScale raised $25 million in Series B funding led by Sequoia Capital and Index Ventures to scale its distributed GPU inference platform.",
        "source_urls": [
          "https://techwire.example.com/news/vectorscale-series-b",
          "https://venturepulse.example.com/deals/vectorscale-25m"
        ],
        "published_at": "2026-12-09T10:15:00Z",
        "needs_review": false,
        "verification_status": "verified",
        "review_reasons": [],
        "rank_score": 91.0,
        "company": "VectorScale",
        "round": "Series B",
        "amount": "$25 million",
        "investors": ["Sequoia Capital", "Index Ventures"]
      }
    ],
    "talent_leadership_moves": [
      {
        "story_cluster_id": "eval-cluster-02",
        "summary": "VectorScale appointed Dr. Elena Vance as Chief Technology Officer...",
        "source_urls": ["https://techwire.example.com/news/vectorscale-cto"],
        "published_at": "2026-12-09T11:00:00Z",
        "needs_review": false,
        "verification_status": "verified",
        "review_reasons": [],
        "rank_score": 80.0,
        "person": "Dr. Elena Vance",
        "previous_role": "VP of Systems Engineering at CloudCore",
        "new_role": "Chief Technology Officer",
        "company": "VectorScale"
      }
    ],
    "startups_hiring": [
      {
        "story_cluster_id": "eval-cluster-03",
        "summary": "HyperGrid AI (seed-stage) is actively hiring for ML Compiler Engineer, Backend Infrastructure Engineer, Distributed Systems Engineer.",
        "source_urls": ["https://venturepulse.example.com/hiring/hypergrid-ai"],
        "published_at": "2026-12-09T08:00:00Z",
        "needs_review": false,
        "verification_status": "verified",
        "review_reasons": [],
        "rank_score": 78.0,
        "company": "HyperGrid AI",
        "stage": "seed-stage",
        "notable_roles": ["ML Compiler Engineer", "Backend Infrastructure Engineer", "Distributed Systems Engineer"],
        "apply_or_source_url": "https://hypergrid.example.com/careers"
      }
    ],
    "company_spotlight": [
      {
        "story_cluster_id": "eval-cluster-04",
        "summary": "Develop AI models like Claude and implement safeguards...",
        "source_urls": [
          "https://techcrunch.com/2026/12/08/anthropic-encryption",
          "https://www.theverge.com/ai/anthropic-encryption"
        ],
        "published_at": "2026-12-08T21:31:00Z",
        "needs_review": false,
        "verification_status": "verified",
        "review_reasons": [],
        "rank_score": 85.0,
        "company": "Anthropic",
        "what_they_do": "...",
        "why_it_matters": "..."
      }
    ]
  },
  "markdown": "# AI News Intelligence — Daily Digest\n..."
}
```

**No Editions Error (`404 Not Found`):**
```json
{
  "detail": "No editions have been generated yet."
}
```

---

### `GET /editions/{edition_id}`
Retrieves a specific historical edition by `edition_id`.

**PowerShell Example:**
```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/editions/edition-2026-12-09-001"
```

**Success Response (`200 OK`):** Same `EditionDetailResponse` schema as `GET /editions/latest`.

**Unknown ID Response (`404 Not Found`):**
```json
{
  "detail": "Edition 'edition-does-not-exist-999' was not found."
}
```

---

## 4. Dashboard & Pipeline Control Endpoints (`app/api/dashboard_routes.py`)

### `GET /system/status`
Returns non-secret telemetry across FastAPI, SQLite, active locks, and the configured LLM state (`Mock Mode`, `Gemini Live`, `API Configuration Error`, or `Gemini API Error`). Query parameter `check_llm=true` (default) probes Gemini model metadata cleanly via `GeminiClient.check_model_available()` only when `LLM_MOCK_MODE=false`. Never leaks `GEMINI_API_KEY`.

### `POST /extraction/run`
Optional JSON body: `{"force_reprocess": false, "mock_mode": null, "limit": null}`.
- `400 Bad Request`: Returned as `{"detail": "API Configuration Error: ..."}` if live Gemini mode is selected without `GEMINI_API_KEY`.
- `409 Conflict`: Returned if another extraction run holds `app.state.extraction_lock`.
- `429 Too Many Requests`: Returned when Gemini rate limits remain exhausted after bounded retries.
- `503 Service Unavailable`: Returned when Gemini API is unreachable, times out, or configured model is unavailable.

**PowerShell Example:**
```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/system/status"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/extraction/run" `
  -ContentType "application/json" `
  -Body '{"force_reprocess": false, "mock_mode": true}'
```

---

## 5. Automated Ingestion Scheduler Endpoints (`app/api/scheduler_routes.py`)

| Method | Path | Behavior & Error Codes |
| --- | --- | --- |
| `GET` | `/scheduler/status` | Returns `enabled`, `running`, `paused`, `interval_minutes`, `auto_start`, `next_run_time`, `last_run_time`, `last_run_status`, `last_run_duration`, `last_run_articles`, `last_run_trigger_type`, `current_run_started_at`, `ingestion_running`, and `error_message`. Hydrates historical run metrics from `ingestion_runs` across restarts. |
| `POST` | `/scheduler/start` | Starts the periodic job with first run at `now + INGESTION_INTERVAL_MINUTES` (never triggers an immediate duplicate boot run). Returns `400` if `INGESTION_SCHEDULER_ENABLED=false` or `409` in multi-worker mode. |
| `POST` | `/scheduler/pause` | Pauses future scheduled ticks while allowing any in-flight ingestion to finish (`409` if scheduler is stopped). |
| `POST` | `/scheduler/resume` | Resumes scheduled ticks and sets `next_run_time` cleanly in UTC (`409` if scheduler is stopped). |
| `POST` | `/scheduler/stop` | Stops future scheduled runs gracefully (`shutdown(wait=False)`) without terminating an active ingestion task. |
| `POST` | `/scheduler/run-now` | Executes manual ingestion through the same `execute_guarded_manual_ingestion` service & `asyncio.Lock` as `POST /ingestion/run` (`409 Conflict` if an ingestion is already active). |

**PowerShell Examples:**
```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/scheduler/status"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/scheduler/pause"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/scheduler/resume"
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/scheduler/run-now"
```
