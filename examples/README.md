# Sample Outputs (Phases 1, 2 & 3)

- `phase1_offline_sample.json`: Phase 1 offline fixture pipeline summary and story clusters.
- `phase2_eval_live_qwen.json`: Phase 2 live `qwen3:8b` structured extraction, independent fact verification, and ranking output on the 8-case fixed evaluation dataset.
- `phase2_live_extractions_sample.json`: Phase 2 live `qwen3:8b` extraction run over 25 real ingested story clusters.
- `edition.json`: Phase 3 validated structured digest built from the verified live `qwen3:8b` evaluation fixture extractions (`tests/fixtures/evaluation/phase2_eval_dataset.json`, clearly labelled synthetic `.example.com` fixture entities covering all four editorial sections while excluding failed/irrelevant items).
- `edition.md`: Phase 3 rendered Markdown digest matching `edition.json` with clickable source links and explicit `Verified` vs. `Needs Review` statuses.
