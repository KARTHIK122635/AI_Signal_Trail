# Phase 3 Test & Validation Report

**Execution Date:** 2026-12-10  
**Python Environment:** Python 3.11.9 (`ai-news-intelligence/.venv`)  
**Evidence Directory:** `audit/phase_3/evidence/`  

---

## 1. Automated Test Suite Results (Offline, Ollama Unavailable)

All 72 automated tests across Phases 1, 2, and 3 ran completely offline using temporary SQLite databases and mocked Ollama dependencies, requiring no internet access or running Ollama server:

| Test Scope | Command | Passed | Failed | Runtime | Evidence File |
| --- | --- | --- | --- | --- | --- |
| Full Combined Suite (Phases 1–3) | `python -m pytest tests/ -v` | **72** | **0** | 9.99s | `audit/phase_3/evidence/pytest_output.txt` |
| Phase 1 Regression Suite | 9 Phase 1 test files | **40** | **0** | 7.62s | `audit/phase_3/evidence/phase1_regression_output.txt` |
| Phase 2 Regression Suite | 6 Phase 2 test files | **26** | **0** | 5.59s | `audit/phase_3/evidence/phase2_regression_output.txt` |
| Phase 3 Digest, Markdown, DB & API Suite | 3 Phase 3 test files | **6** | **0** | 4.21s | `audit/phase_3/evidence/phase3_tests_output.txt` |
| Package Consistency | `python -m pip check` | Clean | 0 issues | — | `audit/phase_3/evidence/pip_check_output.txt` |

*(Note: Pytest recorded 1 upstream Starlette `TestClient`/`httpx` deprecation warning across runs.)*

## 2. Phase 3 Test Coverage Breakdown

- **`tests/test_digest_generator.py` (2 tests):**
  - Verifies grouping across all 4 sections, deterministic rank ordering (`VectorScale` rank `91.0` before `NovaCompute` rank `69.0`), exact cluster `source_urls` preservation, `needs_review` / `verification_status` preservation, grounding of `company` on talent moves and deterministic `summary` construction on hiring/spotlight items, exclusion of failed-verification (`Thrive`), duplicate (`duplicate_source_urls`), and irrelevant stories, plus safe handling of 0-story editions and corrupt/mismatched payloads.
- **`tests/test_markdown_renderer.py` (1 test):**
  - Verifies presence of all 4 section headings, explicit `"No qualifying stories in this edition."` rendering on empty sections, safe escaping of `[brackets]` and URL `(parentheses)`, clickable source links, missing optional fields (`round=None`, `amount=None`, `investors=[]`, `published_at=None`), and visible `Verified` vs. `Needs Review` indicators.
- **`tests/test_edition_database_and_api.py` (3 tests):**
  - Verifies `NewsRepository.save_edition()`, `get_latest_edition()`, `get_edition_by_id()`, historical edition preservation (`edition-...-001` & `edition-...-002`), duplicate `edition_id` rejection (`StorageError`), unknown ID `404`, full FastAPI lifecycle with Ollama pointed at closed port `127.0.0.1:19999` (empty DB -> `404` on `/editions/latest` -> `POST /editions/generate` `0`-story edition -> seeded 4-category edition -> partial empty section edition -> malformed JSON/unknown params `422`), and clean `503` error responses without stack traces on database failure.

## 3. Sample & Live SQLite Edition Validation

- **4-Section Fixture Example (`examples/edition.json`, `examples/edition.md`, `audit/phase_3/evidence/fixture_edition_run.txt`):** Built from live `qwen3:8b` extraction outputs over `tests/fixtures/evaluation/phase2_eval_dataset.json`: `7` qualifying stories (`fundraising: 4`, `talent_leadership_moves: 1`, `startups_hiring: 1`, `company_spotlight: 1`), `1` excluded (`IRRELEVANT`), `1` marked `needs_review` (`NovaCompute`).
- **Live SQLite Edition Run (`audit/phase_3/evidence/live_db_edition_run.txt`, `sqlite_validation.txt`):** Executed against `data/news_intelligence.db` (`25` persisted Phase 2 extractions from real live RSS/HTML articles): produced `edition-2026-12-09-001` (`11` qualifying stories: `fundraising: 3`, `talent_leadership_moves: 0`, `startups_hiring: 0`, `company_spotlight: 8`), cleanly excluded `14` records (`12` `status_irrelevant` + `2` `failed_verification` including investor-as-company error `Thrive` and `ContextPath`'s failed investor string), preserved all 47 articles / 45 clusters / 25 extractions intact, and stored both `edition-2026-12-09-001` and `edition-2026-12-09-002` in `editions`.
