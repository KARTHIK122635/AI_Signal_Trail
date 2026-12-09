# Phase 2 Fact Verification & Review Policy Report

**Verifier Module:** `app/verification/fact_verifier.py` (`FactVerifier`)  
**URL Guard:** `app/extraction/extraction_service.py` (`_collect_complete_cluster_urls`)  
**Evidence Files:** `audit/phase_2/evidence/verification_run.txt`, `audit/phase_2/evidence/qwen_test_output.txt`, `audit/phase_2/evidence/pytest_output.txt`  

---

## 1. Independent Entity-Relationship Verification Architecture

`FactVerifier` executes deterministic checks against per-article structured sentences (`SourceSentence`, tracking `article_idx`, `paragraph_idx`, `sent_idx_in_article`, and `is_headline` vs. body provenance) without trusting Qwen self-verification or allowing high confidence scores (`<= 1.0`) to clear flags:

1. **Exact & Complete Source URL Integrity (`source_urls`):**
   - `ExtractionService` derives `source_urls` strictly from the union of `cluster.source_urls` and `[article.url for article in cluster.articles]`, logs a warning and strips unsolicited model `source_urls`, and passes complete ordered URLs downstream.
   - `FactVerifier` enforces exact set equality (rejecting empty lists, added/modified URLs, and silent omissions of any cluster URL — even at `confidence = 0.99`).
2. **Fundraising Company & Investor Role Separation:**
   - Distinguishes recipient roles (`_entity_in_recipient_clause`) from investor/backer clauses (`_entity_in_investor_clause`: `from ...`, `led by ...`, `co-led by ...`, `backed by ...`, `participated in ...`, `<Investor> backs ...`, `<Investor>-led deal`) and former-employer/executive affiliations (`_entity_in_non_funding_affiliation`).
   - Detects when a named investor (e.g., `Thrive`, `Uber`, `Sequoia Capital`) or former employer (`MuleSoft`, `Meta`) is mistakenly extracted as the funded `company`, setting `verified = false` and `needs_review = true` without auto-correcting entities.
   - Prevents treating ambiguous or uncorroborated headline mentions alone as proof of entity role (`headline_corroborated = false`, `needs_review = true`), while supporting bounded same-article adjacent context (`anchor_para` / `anchor_para + 1` with anaphoric cues like `the financing` / `the funding deal`, halting immediately at any other funded company subject or separate-event opener).
3. **Clause-Level Funding Amount & Round Binding:**
   - Splits compound sentences (`;`, `, while `, `, whereas `) and strips competitor relative clauses (`RivalY that raised $50M...`) before matching funding amounts (`$20M` ↔ `$20 million`) and rounds.
   - Strips valuation spans (`$1.4B valuation`, `values <Co> at $1.2 billion`, `valued at $500M`) so valuation figures never verify as capital raised.
   - Flags historical raises (`previously raised $5M ... two years ago`) when extracted as the active round alongside current funding, and emits contradiction warnings whenever multiple distinct raise amounts or rounds appear for the same company.
4. **Leadership Relationship Verification:**
   - Connects `person`, `previous_role`, `new_role`, and `company` (including company names in `summary`) strictly within bounded per-person leadership announcement windows, stopping expansion when another named person appears (`_mentions_other_person`), and checking past-vs-new role markers.
5. **Active Hiring Evidence Verification:**
   - Requires explicit active recruitment evidence (`_ACTIVE_HIRING_CUE_RE`: `is actively hiring`, `open roles`, `apply via`, `recruiting`, etc.) tied to `company`, rejecting passive role mentions in engineering blogs, layoff announcements, or speculative future hiring (`verified = false`, `needs_review = true`).

---

## 2. Live `qwen3:8b` Verification Behavior (After Audit Corrections)

### Live Fixed 8-Case Evaluation Set (`qwen_test_output.txt`)
- **`7 / 7` extracted cases passed entity-relationship verification** (`eval-cluster-05` filtered as `IRRELEVANT`).
- **`eval-cluster-08` (Contradictory `$20M` vs `$35M` sources):** Live `qwen3:8b` omitted the conflicting amount (`amount: null`, `confidence: 0.95`), and `FactVerifier` independently raised `needs_review: true` (`"Multiple distinct funding amounts mentioned alongside 'NovaCompute': [('20', 'million'), ('35', 'million')]"`).

### Live 25-Cluster Pipeline Run (`verification_run.txt`)
- **`clusters_processed`:** `25` (`13` extracted, `12` filtered as `IRRELEVANT`, `0` failed).
- **`verified_count`:** `11 / 13` verified cleanly; `2 / 13` failed verification; **`7 / 13` flagged `needs_review = true`**:
  1. **`cluster-59d1b0acae42873b` (Previous `Thrive` False Positive Fixed):** Live `qwen3:8b` still mis-extracted `company: "Thrive", amount: "$35M", investors: ["a16z"]` (`confidence: 0.80`) from headline `"from a16z, Thrive"`. `FactVerifier` now caught this cleanly (`verified: false`, `needs_review: true`) with explicit reasons: `Company 'Thrive' appears in an investor/backer role rather than as the funded company.`, plus amount and investor detachment flags.
  2. **`cluster-02d9ce228a1efd73` (`Mottu` `$125M` Deal):** Now **verified cleanly** (`verified: true`, `needs_review: false`) as `"Uber backs ... Mottu in $125M deal"` establishes both investor (`Uber`), company (`Mottu`), and deal amount (`$125M`) while isolating valuation (`$1.2 billion`).
  3. **`cluster-54cf575499e7b572` (`Concept` `$18M`):** Conservatively flagged (`needs_review: true`) because `"Concept"` and `"$18M"` appeared only in the headline while the TechCrunch RSS snippet was an uncorroborated quote.
  4. **`cluster-1d99b718682f8ca5` (`ContextPath` `$6.5 million`):** Verifier validated `company: "ContextPath"`, `amount: "$6.5 million"`, and 6 investors (`DIG Ventures`, `Blissgrowth`, `Caucasus Ventures`, `Repeat VC`, `Thunder Future`, `Luke Harries`), while flagging `"WeTravel’s Garib Mehdiyev"` (`confidence: 1.0` did NOT override verification) due to a punctuation/spacing mismatch in the Crunchbase string (`"WeTravel ’s Garib Mehdiyev"`).
  5. **Four single-source `COMPANY_SPOTLIGHT` stories** (`Realta Fusion`, `Quiver`, `Canva`, `Google`) received `needs_review = true` due to lacking multi-source depth.
