# Phase 2 Implementation Summary

**Project:** AI News Intelligence Platform — Phase 2 (Local Qwen Extraction, Categorization & Fact Grounding)  
**Assessment Reference:** `AI Engineer Intern — 3-Day Trial Task.pdf` (Day 2 Scope)  
**Runtime & Inference:** Python 3.11.9 (`.venv`) + Ollama `0.40.21` (`qwen3:8b` local GGUF Q4_K_M on NVIDIA GeForce RTX 5050 Laptop GPU)  
**Status:** Complete & Verified (`66/66` tests passing; live `qwen3:8b` extraction & entity-relationship verification verified)  

---

## 1. Preserved Phase 1 Architecture

All Phase 1 modules (`app/core/`, `app/ingestion/`, `app/processing/`, `app/schemas/`, `app/api/`, and all 40 Phase 1 unit/integration tests) were preserved without breaking changes or rewrites. Backward-compatible configuration settings were added for local Ollama (`OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OLLAMA_TIMEOUT`, `OLLAMA_NUM_CTX`, `OLLAMA_THINK`, `EXTRACTION_LOW_CONFIDENCE_THRESHOLD`), and the SQLite schema was extended non-destructively via new tables (`story_extractions`, `extraction_runs`) linked to `story_clusters`.

## 2. New Phase 2 Modules Implemented

| Module | Responsibility |
| --- | --- |
| `app/extraction/ollama_client.py` | Async HTTPX client connecting to local Ollama (`/api/tags`, `/api/chat`), verifying model availability, stripping optional `<think>` blocks/fences, enforcing structured JSON output (`format`), and handling connection/timeout/404/empty/malformed errors cleanly. |
| `app/extraction/schemas.py` | Strict Pydantic v2 schemas for `FUNDRAISING`, `TALENT_LEADERSHIP_MOVES`, `STARTUPS_HIRING`, `COMPANY_SPOTLIGHT`, and internal `IRRELEVANT`; normalizes null placeholders (`"not specified"`, `"N/A"`) to `None` without inventing facts; defines `ExtractedStoryRecord`, `VerificationResult`, `RankingResult`, and `ExtractionRunSummary`. |
| `app/extraction/prompts.py` | Anti-hallucination system prompt, prompt-injection defense wrapping articles in `<UNTRUSTED_ARTICLE_DATA>` boundaries, distinction between confirmed announcements and speculation/historical context, and strict JSON Schema (`EXTRACTION_JSON_SCHEMA`). |
| `app/extraction/relevance_filter.py` | Deterministic off-topic filter dropping clear entertainment, celebrity, sports, and gadget/gaming consumer stories while preserving Phase 1 articles and clusters untouched. |
| `app/verification/fact_verifier.py` | Independent entity-relationship deterministic verifier separating company/investor roles, checking sentence/clause-bound amounts (excluding valuations, competitors, historical raises), leadership person/role/company links, active hiring evidence, complete `source_urls`, and conservative `needs_review` flagging. |
| `app/ranking/ranker.py` | Deterministic recency (0–40 pts from Phase 1 `published_at`) + signal-quality (0–60 pts from category priority, multi-source corroboration, field completeness, and verification status) scoring and sorting. |
| `app/extraction/extraction_service.py` | Coordinates filtering, cluster content-hash caching (skipping unchanged clusters unless `force_reprocess=True`), local Qwen or mock inference, strict schema validation, forced assignment of `source_urls` from Phase 1 cluster data, independent verification, ranking, and error isolation. |
| `app/pipeline.py` (`run_phase2_pipeline`) | Integrated Phase 2 orchestration function loading Phase 1 clusters from SQLite and persisting ranked, verified extractions. |
| `run.py` (`model-status`, `extract`) | CLI commands to inspect local Ollama model status and run Phase 2 extraction (`--live`, `--mock`, `--reprocess`, `--limit`). |

## 3. Key Design Choices

1. **Strict Phase 1 URL Authority:** `ExtractedStoryRecord.source_urls` is ALWAYS populated directly from `StoryCluster.source_urls`, and any `source_urls` emitted inside Qwen's JSON are stripped and ignored prior to validation.
2. **Independent Deterministic Verification:** Qwen is never asked to verify its own extraction; `FactVerifier` checks claims against original source text and prevents high model confidence scores (e.g., `0.99`) from overriding verification failures or warnings.
3. **Graceful Offline / Mock Support:** FastAPI startup does not require Ollama to be running (`LLM_MOCK_MODE=true` default for tests; `--live` executes real `qwen3:8b` via `http://localhost:11434/api/chat`, and mock outputs are explicitly tagged `mock:qwen3:8b`).
4. **Phase 3 Boundaries Maintained:** No `edition.md`, `edition.json`, `POST /editions/generate`, or `GET /editions/latest` endpoints were added.
