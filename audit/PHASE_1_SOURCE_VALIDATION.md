# Phase 1 Source Validation Report (Final Live Cluster Validation)

**Validation Date:** 2026-12-09  
**Source Configuration File:** `config/sources.yaml`  
**Live Smoke Test Command:** `.\.venv\Scripts\python.exe run.py ingest`  
**Run ID:** `run-20261209T115045Z-c81ab39d`  
**Evidence Log:** `audit/evidence/source_fetch_results.txt`  

---

## 1. Configured Public Sources (5 Total)

| # | Source Name | Type | URL | Topic Coverage | Live Status | Items Fetched | Duration (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | TechCrunch | `rss` | `https://techcrunch.com/feed/` | Tech, AI, startups, funding | `success` | 15 | 550.61 |
| 2 | Crunchbase News | `rss` | `https://news.crunchbase.com/feed/` | Startup funding & deals | `success` | 10 | 453.58 |
| 3 | The Verge | `atom` | `https://www.theverge.com/rss/index.xml` | Technology, AI policy, workforce | `success` | 10 | 289.53 |
| 4 | Anthropic News | `html` | `https://www.anthropic.com/news` | AI research & company announcements | `success` | 6 | 3313.84 |
| 5 | Y Combinator Blog | `html` | `https://www.ycombinator.com/blog` | Startups & engineering hiring stories | `success` | 6 | 3307.10 |

## 2. Live Smoke Test Summary

- **Sources Configured / Enabled:** `5 / 5`
- **Sources Succeeded:** `5`
- **Sources Failed:** `0`
- **Total Items Fetched:** `47`
- **Valid Articles:** `47` (`invalid_articles: 0`)
- **Extraction Status Breakdown (`data/news_intelligence.db`):** `32 complete`, `15 partial` (summary-only RSS `<description>` items from `TechCrunch`), `0 fallback`.
- **Exact/Near-Verbatim Duplicates Identified:** `0` (`groups_merged: 0`)
- **Story Clusters Created:** `45` (`multi_source: 2`)
- **Articles / Clusters Saved to SQLite:** `47 / 45`

## 3. Live Cluster Audit Findings & Corrections

### Previous Live Clusters Evaluated

During live cluster auditing of the earlier run (`43` clusters from `47` articles), two `Anthropic News` merges were identified as **false merges** and corrected:

1. **Anthropic IPO Pricing vs. IPO Closing (Previously Falsely Merged — Now Separate):**
   - `2026-11-18`: *"Anthropic prices initial public offering"* (`980,000,000` shares priced at `$83.00`)
   - `2026-11-20`: *"Anthropic announces closing of initial public offering..."* (`1,127,000,000` shares closed including `147,000,000` underwriters' option + concurrent private placement)
   - **Assessment:** Distinct chronological corporate milestones occurring two days apart with different share counts and transaction terms. Separated via `_extract_event_milestones` (`ipo_pricing` vs. `ipo_closing`) and the single-outlet separation policy.
2. **Two Anthropic Cryptography Announcements (Previously Falsely Merged — Now Separate):**
   - `2026-12-02`: *"Joint statement on transition to post-quantum cryptography"* (9-company coalition endorsing NIST Post-Quantum Cryptography standards)
   - `2026-12-05`: *"Joint statement from Anthropic and OpenAI on recent advances in cryptography"* (2-company disclosure of mathematical weaknesses in classical internet cryptography, explicitly stating *"These findings do not affect NIST's post-quantum standards"*)
   - **Assessment:** Separate developments in the same subject area, not the same event. Separated by treating document-format words (`joint`, `statement`) as stopwords, requiring strong body similarity (`text_sim >= 65.0`) when headlines share only one topic token (`cryptography`), and applying the single-outlet separation policy.
3. **HTML Category Badge Filtering on `Anthropic News`:**
   - Live DB inspection also uncovered two category badge links (`/news/announcements`, `/news/security`) previously picked up ahead of `/research/` and `/claude` articles. Updating `HTMLConnector` (`len(title.split()) >= 2`) and `config/sources.yaml` (combined selector + excluded pill patterns) yielded 6 clean AI articles (`Joint statement from Anthropic and OpenAI on recent advances in cryptography`, `Measuring model capabilities for pacing the frontier`, `Claude Fable 5.2 and Mythos 5.2`, `Early progress on accelerating drug development with Claude`, `Claude Haiku 5.5`, `Claude Opus 5.5`), all remaining separate clusters.

### Verified Live Multi-Article Clusters (`45` Total Clusters)

1. **Cross-Source (`The Verge` + `TechCrunch`) — `cluster-1bf454d55f5c7962` (`2026-12-08`):**
   - *"Microsoft says ‘humanity has lost control’ of AI, and it’s time to do something about it"* (`The Verge`, `complete`)
   - *"Microsoft calls for AI laws, warning that agents are slipping out of human control"* (`TechCrunch`, `partial`)
   - Both cover Microsoft President Brad Smith's Washington, DC speech warning about AI control and urging legislation. All source URLs preserved.
2. **Cross-Source (`TechCrunch` + `The Verge`) — `cluster-e9e8cba3fe697eaa` (`2026-12-08`):**
   - *"Anthropic bans use of Claude to research vulnerabilities in widely used encryption"* (`TechCrunch`, `partial`)
   - *"Anthropic blocks Claude from cybersecurity research that could crack encryption"* (`The Verge`, `complete`)
   - Both cover Anthropic's Dec 8 policy update blocking Claude from cryptography/encryption vulnerability research. All source URLs preserved.

## 4. Note on Source Selection During Discovery

During initial pre-configuration probing, `https://venturebeat.com/category/ai/feed/` returned HTTP `429 Too Many Requests` and was excluded from `config/sources.yaml` in favor of accessible, verified RSS/Atom/HTML sources listed above. No access-control bypass techniques were used.
