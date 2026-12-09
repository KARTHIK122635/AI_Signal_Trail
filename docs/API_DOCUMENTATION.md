# API Documentation — AI News Intelligence Platform

**Base URL (Local Default):** `http://127.0.0.1:8000`  
**Interactive Docs:** `http://127.0.0.1:8000/docs` (Swagger UI) and `/redoc`  
**Ollama Independence:** All API endpoints operate purely against persisted SQLite data and do **not** require a running Ollama daemon or external API keys.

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
