# Sample Outputs (Phases 1, 2 & 3)

- `edition_live_gemini.json`: Live Google Gemini 3.5 Flash (`gemini-3.5-flash`, server wire `gemini-3.6-flash`) validated digest (`edition-live-gemini-2026-12-11-001`) built from real ingested stories (`Valkai` Series B fundraising with TechCrunch URL; Sections 2–4 empty without fabrication).
- `edition_live_gemini.md`: Human-readable Markdown digest matching `edition_live_gemini.json`, preserving clickable original links and `Verified` status.
- `edition.json`: Pre-migration Phase 3 structured digest sample (`edition-2026-12-09-003`, 20 qualifying stories across Fundraising and Company Spotlight).
- `edition.md`: Markdown digest matching `edition.json`.
- `phase1_offline_sample.json`: Phase 1 offline fixture pipeline summary and story clusters.
- `phase2_eval_live_qwen.json`: Historical pre-Gemini archive snapshot — Phase 2 `qwen3:8b` evaluation output on the 8-case fixed dataset (`tests/fixtures/evaluation/phase2_eval_dataset.json`, `.example.com` fixtures).
- `phase2_live_extractions_sample.json`: Historical pre-Gemini archive snapshot — Phase 2 `qwen3:8b` extraction run over 25 ingested story clusters.
