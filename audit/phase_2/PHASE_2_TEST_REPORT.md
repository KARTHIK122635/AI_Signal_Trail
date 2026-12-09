# Phase 2 Test & Execution Report

**Execution Date:** 2026-12-09  
**Environment:** Python 3.11.9 (`ai-news-intelligence/.venv`)  
**Evidence Directory:** `audit/phase_2/evidence/`  

---

## 1. Automated Test Suite Summary (`pytest`)

All automated tests run offline with mocked Ollama HTTP/responder calls (`respx` + `LLM_MOCK_MODE`), requiring no external network or running Ollama daemon:

- **Phase 1 Baseline (before Phase 2 edits, `audit/phase_2/baseline_phase_1_tests.txt`):** `40` passed, `0` failed.
- **Phase 1 Regression Suite (after final audit corrections, `audit/phase_2/evidence/phase_1_regression_tests.txt`):** **`40` passed, `0` failed** in `8.12s`.
- **Full Combined Suite (`python -m pytest tests/ -v`, `audit/phase_2/evidence/pytest_output.txt`):** **`66` passed, `0` failed** in `9.44s` (`40` Phase 1 + `26` Phase 2 tests).
- **`pip check` (`audit/phase_2/evidence/pip_check_output.txt`):** `No broken requirements found.`

| Test Module | Phase | Tests | Coverage Summary | Status |
| --- | --- | --- | --- | --- |
| Phase 1 Suite (`test_config`, `test_rss_connector`, `test_html_connector`, `test_text_cleaner`, `test_url_normalizer`, `test_deduplicator`, `test_clustering`, `test_database`, `test_api`) | Phase 1 | 40 | Ingestion, cleaning, URL normalization, deduplication, clustering (Cases A–F & milestones), SQLite persistence, and FastAPI endpoints | PASSED |
| `tests/test_ollama_client.py` | Phase 2 | 4 | `/api/tags` + `/api/chat` (`<think>` stripping), model-not-found (`404`), unavailable/timeout, HTTP 500, malformed JSON, and empty content | PASSED |
| `tests/test_extraction_schemas.py` | Phase 2 | 2 | Valid 4-category schema parsing with missing optional fields (`null`/empty lists), rejection of invalid categories/types/URLs/missing `extracted_data` | PASSED |
| `tests/test_prompts.py` | Phase 2 | 1 | Anti-hallucination instructions, cluster URL inclusion, and `<UNTRUSTED_ARTICLE_DATA>` prompt-injection delimiter escaping | PASSED |
| `tests/test_fact_verifier.py` | Phase 2 | 14 | Original 4 verification suites + 10 entity-relationship adversarial regression tests: investor Cases A–F (`Thrive`/`Formal`, `MuleSoft`/`ContextPath`, multi-company cross-wiring, separate announcement, unrelated mentions), compound-sentence amounts, competitor relative clauses, valuation vs. raise, historical vs. current raise, multi-round alerts, unrelated leadership person/role mixing, passive/layoff/speculative hiring rejection, and silent URL omission failure | PASSED |
| `tests/test_relevance_and_ranking.py` | Phase 2 | 2 | Relevance retention vs. off-topic rejection; deterministic ranking by Phase 1 `published_at`, signal quality, and missing-date handling | PASSED |
| `tests/test_extraction_pipeline_and_db.py` | Phase 2 | 3 | Mocked-Ollama E2E SQLite pipeline (`respx`), Phase 1 preservation, unchanged-cluster caching, 8-case fixed evaluation set, failure isolation, and full multi-source URL preservation against model truncation | PASSED |

## 2. Database & Runtime Connectivity Verification

- **Database Validation (`audit/phase_2/evidence/database_validation.txt`):**
  - Tables present in `data/news_intelligence.db`: `articles`, `extraction_runs`, `ingestion_runs`, `story_clusters`, `story_extractions`.
  - Phase 1 records preserved intact: `47` `articles`, `45` `story_clusters`.
  - Phase 2 persistence: `25` `story_extractions` (`8 COMPANY_SPOTLIGHT`, `5 FUNDRAISING`, `12 IRRELEVANT`) and `3` `extraction_runs`.
- **FastAPI Startup Without Ollama:** Verified cleanly (`GET /` returns `200`, `GET /health` returns `200` with SQLite connected) while Ollama daemon is stopped; CLI commands (`run.py model-status`, `run.py extract --live`) cleanly report `ConnectError` (`exit 1`) without crashing FastAPI.
