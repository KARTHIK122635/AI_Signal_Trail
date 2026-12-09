# Phase 2 Model Evaluation Report (Local Qwen3 8B via Ollama)

**Model Identifier:** `qwen3:8b` (`GGUF Q4_K_M`, `5.2 GB` on disk, `40960` native ctx, `8192` runtime `num_ctx`, `think=false`)  
**Inference Engine:** Ollama `0.40.21` (`http://localhost:11434/api/chat`) on `NVIDIA GeForce RTX 5050 Laptop GPU` (`7.9 GiB` VRAM, `37/37` layers offloaded)  
**Evidence Logs:** `audit/phase_2/evidence/ollama_model_status.txt`, `audit/phase_2/evidence/qwen_test_output.txt`, `audit/phase_2/evidence/extraction_run.txt`, `audit/phase_2/evidence/verification_run.txt`, `audit/phase_2/evidence/ranking_run.txt`  

---

## 1. Local Inference Availability & Performance

- **Basic JSON Prompt Check (`qwen_test_output.txt`):** `qwen3:8b` returned valid JSON `{"status": "ready", "model_family": "qwen3"}` in `7,584.0 ms`.
- **8-Case Evaluation Batch:** Completed in `22.27s` total (`0` schema/JSON failures, all `4` editorial categories exercised plus `IRRELEVANT`).
- **API Cost:** `$0.00` (100% local Ollama inference; zero cloud API calls or keys used).

## 2. Fixed 8-Case Evaluation Dataset Results (Live `qwen3:8b`)

Evaluated against `tests/fixtures/evaluation/phase2_eval_dataset.json` (with adversarial mock hallucinated-investor check covered in `test_extraction_pipeline_and_db.py`):

| Case ID | Scenario | Expected Category | Qwen3 8B Category | Source URLs Exact | Expected `needs_review` | Actual `needs_review` | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `eval_01` | Multi-source Series B | `FUNDRAISING` | `FUNDRAISING` | Yes (2/2) | `false` | `false` | `VectorScale`, `$25 million`, `Series B`, both investors verified |
| `eval_02` | Executive appointment | `TALENT_LEADERSHIP_MOVES` | `TALENT_LEADERSHIP_MOVES` | Yes (1/1) | `false` | `false` | `Dr. Elena Vance`, `previous_role`, `new_role` verified |
| `eval_03` | Startup hiring | `STARTUPS_HIRING` | `STARTUPS_HIRING` | Yes (1/1) | `false` | `false` | `HyperGrid AI`, `seed-stage`, all 3 active roles & URL verified |
| `eval_04` | Multi-source Spotlight | `COMPANY_SPOTLIGHT` | `COMPANY_SPOTLIGHT` | Yes (2/2) | `false` | `false` | Grounded summary of Anthropic encryption safeguards |
| `eval_05` | Entertainment off-topic | `IRRELEVANT` | `IRRELEVANT` | Yes (1/1) | `false` | `false` | Pre-filtered deterministically (`0` LLM calls) |
| `eval_06` | Missing funding amount | `FUNDRAISING` | `FUNDRAISING` | Yes (1/1) | `false` | `false` | Returned `amount: null` without fabricating numbers |
| `eval_07` (Live Qwen) | Clean Seed round | `FUNDRAISING` | `FUNDRAISING` | Yes (1/1) | `false` | `false` | Live Qwen extracted `["Benchmark"]` cleanly |
| `eval_07` (Mock Verifier) | Hallucinated investor (`Imaginary Ventures`) | `FUNDRAISING` | `FUNDRAISING` | Yes (1/1) | `true` | `true` | Verified in `pytest`; verifier caught `"Imaginary Ventures"` despite `confidence=0.96` |
| `eval_08` | Contradictory `$20M` vs `$35M` | `FUNDRAISING` | `FUNDRAISING` | Yes (2/2) | `true` | `true` | Live Qwen omitted conflicting amount (`null`); verifier detected contradiction and set `needs_review=true` |

**Fixed Dataset Summary (8 Cases, Live `qwen3:8b`):**
- **Category Classification:** `8 / 8` exact matches (small controlled dataset; not extrapolated to arbitrary unseen pages).
- **Required-Field Validity:** `7 / 7` extracted records valid against strict Pydantic schemas (`0` fabricated amounts on `eval_06`).
- **Exact Source URL Preservation:** `8 / 8` complete exact cluster URL sets retained.
- **`needs_review` Accuracy:** `8 / 8` live (`eval_08` flagged `true`), plus `1 / 1` adversarial hallucinated-investor test (`eval_07` mock).

## 3. Live Ingested News Processing (25 Clusters, Live `qwen3:8b`)

Executed against the first 25 ingested Phase 1 clusters in SQLite (`extraction_run.txt`, `verification_run.txt`, `ranking_run.txt`):
- **Total Processed:** `25` (`13` extracted [`8 COMPANY_SPOTLIGHT`, `5 FUNDRAISING`], `12` `IRRELEVANT` [`4` deterministic filter + `8` model-rejected speculation/legal/layoffs], `0` failed).
- **Verification & Review Queue Impact of Audit Corrections:**
  - `11 / 13` verified cleanly, `2 / 13` failed independent verification, `7 / 13` flagged `needs_review = true`.
  - **Headline Investor-as-Company Caught:** `cluster-59d1b0acae42873b` (`qwen3:8b` mistook investor `"Thrive"` for startup `"Formal"`) was caught (`verified = false`, `needs_review = true`, rank demoted to `47.0`).
  - **Backing Deal Verified Correctly:** `cluster-02d9ce228a1efd73` (`Mottu` `$125M` deal backed by `Uber`) now passes (`verified = true`, `needs_review = false`, rank `73.0`) while isolating the `$1.2 billion` valuation.
  - **Headline-Only Corroboration Guard:** `cluster-54cf575499e7b572` (`Concept` `$18M`) received a conservative warning (`needs_review = true`) because body text was only a founder quote.
  - **Confidence Override Blocked:** `cluster-1d99b718682f8ca5` (`ContextPath`, model `confidence = 1.0`) was independently flagged (`verified = false`, `needs_review = true`) when an extracted investor string `"WeTravel’s Garib Mehdiyev"` failed exact clause matching against Crunchbase's spaced string `"WeTravel ’s Garib Mehdiyev"`.
- **Top-Ranked Items (`ranking_run.txt`):** Multi-source `Microsoft` (`85.0`) and `Anthropic` (`85.0`) `COMPANY_SPOTLIGHT`, followed by `Mecka` (`76.0`), `Apple` (`76.0`), `Netflix` (`76.0`), and `Mottu` (`73.0`).
