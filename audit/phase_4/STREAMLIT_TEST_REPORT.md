# Streamlit Dashboard & Integration Test Report

**Execution Environment:** `ai-news-intelligence\.venv\Scripts\python.exe` (Python `3.11.9`, Windows)  
**Dependency Check (`pip check`):** `No broken requirements found.`

---

## 1. Automated Pytest Suite Execution

Command executed after final code edits:
```powershell
python -m pytest tests/ -v
```

### Summary
- **Total Collected:** `81` tests (`72` existing Phase 1–3 tests + `4` dashboard backend route tests + `5` frontend API client / Streamlit `AppTest` UI tests)
- **Passed:** `81`
- **Failed:** `0`
- **Warnings:** `1` (pre-existing Starlette `httpx` deprecation warning from FastAPI `TestClient`)
- **Duration:** `15.02s`

### New Frontend & Dashboard API Coverage Breakdown
- `tests/test_dashboard_api.py`:
  1. `test_system_status_and_secret_redaction` — Verifies `/system/status` counts, Ollama check DTO, relative DB path sanitization, and zero credential leakage.
  2. `test_sources_and_articles_and_editions_list_endpoints` — Verifies `/sources`, `/articles`, `source_counts`, and chronological `/editions` ordering.
  3. `test_extractions_endpoint_filtering_and_verification_rate` — Verifies category/status filtering, verified vs. `needs_review` vs. failed separation, irrelevant exclusion in rate math (`33.3%`), and mock vs. live model tag (`is_mock_result`).
  4. `test_ingestion_and_extraction_run_endpoints_and_locks` — Verifies `POST /ingestion/run`, `POST /extraction/run`, `409 Conflict` lock guard, and `503 Service Unavailable` when Ollama is offline.
- `tests/test_frontend_client_and_ui.py`:
  1. `test_formatting_and_badge_utilities` — Verifies missing timestamp (`"Date unavailable"`), empty list (`"Not disclosed"`), badge specs, and truncation.
  2. `test_backend_api_client_success_and_error_handling` — Verifies HTTPX client with `respx` across `200`, `404` -> `None`, `409`, `503`, `ConnectError`, and `ReadTimeout`.
  3. `test_streamlit_apptest_offline_backend_handles_disconnect_cleanly` — Verifies `AppTest` navigation across all 6 pages while FastAPI is offline renders clean error banners with zero uncaught exceptions.
  4. `test_streamlit_apptest_all_pages_render_real_data_and_actions` — Verifies all 6 pages render metrics, 4 ECharts charts, ingestion trigger, mock/live notices, Ollama `503` UI alert, verification filters, edition generation rerun (`st.session_state` post-instantiation regression fix validated), and download buttons.
  5. `test_streamlit_apptest_empty_database_and_no_edition_state` — Verifies zero fabricated numbers (`"No edition"`, `"N/A"`) and empty-state banners on a clean database.

---

## 2. Live Two-Process End-to-End Verification (Real SQLite + Ollama + Agent API)

Executed real FastAPI (`uvicorn` via `run.py serve --host 127.0.0.1 --port 8010`) and real Streamlit (`streamlit run frontend/dashboard.py --server.port=8502 --server.enableAgentApi=true`) connected to persisted SQLite (`data/news_intelligence.db`) and local Ollama (`http://localhost:11434`).

### Observed Live Outcomes
- **FastAPI `/health`:** `200 OK` (`database_connected: true`)
- **FastAPI `/system/status`:**
  - `articles_count`: `73`
  - `clusters_count`: `71`
  - `extractions_count`: `50` (`extracted_stories_count`: `24`, `verified_count`: `10`, `needs_review_count`: `10`, `failed_verification_count`: `4`, `irrelevant_count`: `26`)
  - `editions_count`: `3`
  - `ollama.service_reachable`: `true` (`model_available: true`, installed models: `["qwen3:8b", "qwen3.8:27b", "qwen3:4b"]`, `mock_mode: true`)
- **Live Streamlit Pages via `/_stcore/agent/interact`:**
  - `overview`: `status: "ready"`, `exceptions: []`, `4` ECharts charts, `1` Recent News dataframe, real metrics matching SQLite (`73`, `71`, `24`, `10`, `10`, `20`).
  - `news_collection`: `status: "ready"`, `exceptions: []`, `5` configured sources (`3` RSS/Atom, `2` HTML), `3` dataframes rendered.
  - `ai_analysis`: `status: "ready"`, `exceptions: []`, explicit warning banner `"Mock Mode — Results are generated using test/mock responses. (Configured model: qwen3:8b)"`.
  - `verification`: `status: "ready"`, `exceptions: []`, KPI counts (`10`, `10`, `4`, `41.7%` verification rate) and `FactVerifier` warning alerts rendered accurately.
  - `digest`: `status: "ready"`, `exceptions: []`, real section counts (`Fundraising: 6`, `Talent / Leadership Moves: 0`, `Startups Hiring: 0`, `Company Spotlight: 14`), `Download JSON` and `Download Markdown` buttons present.
  - `system_status`: `status: "ready"`, `exceptions: []`.
- **Live Offline FastAPI Termination Test:** Terminated FastAPI mid-session and clicked `Refresh Status` on `system_status`; Streamlit returned `status: "ready"`, `exceptions: []`, and rendered error alert `"Cannot reach FastAPI backend at http://127.0.0.1:8010 (ConnectError)."`.
- **Streamlit Server Log Hygiene:** Zero console warnings, deprecations, or uncaught tracebacks.
