# Streamlit Dashboard Architecture — AI News Intelligence Platform

The Streamlit frontend (`frontend/`) provides a clean, minimal, three-page SaaS editorial dashboard built over the existing Phases 1–3 FastAPI backend, SQLite database, APScheduler automation, and Google Gemini API (`gemini-3.5-flash`) pipeline without duplicating backend logic or replacing real data.

---

## 1. Design Principles & Architecture

- **Strict Frontend / Backend Separation:** Streamlit never imports SQLAlchemy models, reads `.db` files directly, calls the Gemini SDK directly, or spawns shell processes. All reads and triggers flow through `frontend/api_client.py` (`BackendAPIClient`) over HTTPX to FastAPI.
- **Minimalist SaaS UI:** Uses native light neutral `.streamlit/config.toml` tokens (`#FFFFFF` canvas, `#F8FAFC` secondary surfaces, `#0F172A` high-contrast dark typography, `#E2E8F0` subtle 1px borders, `#111827` crisp primary actions) and zero chart clutter or technical badge noise on primary views.
- **Reorganized Full Workflow Coverage:** Every existing FastAPI/APScheduler/Gemini/FactVerifier capability remains accessible—primary reading and publishing workflows live on **Dashboard** and **News Digest**, core configuration controls live on **Settings**, and advanced pipeline diagnostics live inside the explicitly opened **Advanced information** section.

---

## 2. Light Neutral Theme Tokens

Configured cleanly via `.streamlit/config.toml`:

| Token | Hex Value | Purpose |
| --- | --- | --- |
| Background | `#FFFFFF` | Main editorial canvas (`backgroundColor`) |
| Secondary / Sidebar | `#F8FAFC` | Compact navigation rail & muted surfaces |
| Border | `#E2E8F0` | Subtle 1px container & card outlines |
| Primary Button | `#111827` | High-contrast dark action buttons with white text |
| Link Accent | `#1D4ED8` | Accessible clickable article & source URLs |
| Text | `#0F172A` | Crisp black/slate typography |
| Semantic Status | `#16A34A`, `#D97706`, `#DC2626` | Verified, Needs Review, Failed / Offline indicators |

---

## 3. Directory Structure

```text
.streamlit/
└── config.toml                 # Minimal light neutral SaaS theme tokens
frontend/
├── __init__.py
├── dashboard.py                # 3-page st.navigation entrypoint + compact sidebar
├── config.py                   # Backend URL, timeouts, palette, notices
├── api_client.py               # Pure HTTPX client & BackendAPIError handling
├── components/
│   ├── __init__.py
│   ├── sidebar.py              # Minimal branding + compact Backend/Model status footer
│   ├── metric_cards.py         # 5-metric Dashboard strip + Advanced usage/verification panels
│   ├── news_cards.py           # News Digest story cards + Advanced extraction/verification cards
│   └── status_badges.py        # Verification text indicators, mode banners, offline alert
├── app_pages/
│   ├── __init__.py
│   ├── dashboard_view.py       # Page 1 — Dashboard (5 metrics, Generate Edition CTA, Latest News)
│   ├── news_digest.py          # Page 2 — News Digest (4 editorial sections, Markdown/JSON viewer)
│   └── settings.py             # Page 3 — Settings (Sources, Gemini config, Scheduler & Advanced drawer)
└── utils/
    ├── __init__.py
    ├── cache.py                # @st.cache_resource client & TTL @st.cache_data loaders
    └── formatting.py           # UTC & compact metric formatting, safe Markdown escaping
```

---

## 4. Three-Page Navigation & Workflows

1. **Dashboard (`app_pages/dashboard_view.py`):**
   - Displays **only** the 5 core KPIs (`Total collected articles`, `Active news sources`, `Verified stories`, `Last updated`, `Backend status`), a prominent **Generate Edition** primary action button (`POST /editions/generate`), and a compact **Latest News** feed (`Headline`, `Source`, `Publication date`, `Editorial category`, `Verification status`) with clean empty states and zero charts or heavy tables.
2. **News Digest (`app_pages/news_digest.py`):**
   - Renders persisted or newly generated editions across **all four exact categories**: `1. Fundraising`, `2. Talent / Leadership Moves`, `3. Startups Hiring`, and `4. Company Spotlight`.
   - Each card presents `Headline`, `Company name`, concise summary & structured highlights, `Published date`, `Verification indicator`, and clickable original `Source link(s)`.
   - Empty categories display `"No qualifying stories in this category."` without placeholder stories.
   - Provides a view switcher (`Editorial View` | `Markdown` | `JSON`) plus **Download Markdown** and **Download JSON** buttons.
3. **Settings (`app_pages/settings.py`):**
   - Surfaces **Collection & Scheduler** (`Scheduler status`, `Collection interval`, `Next scheduled run`, `Last collection`, **Run collection now**, **Pause scheduler**, **Resume scheduler**, **Start scheduler**, **Stop scheduler**), **News Sources** active status list, and **AI Provider & Model** (`gemini`, `gemini-3.5-flash`, `Gemini Live` / `Mock Mode` / `API Configuration Error`).
   - Keeps heavy technical controls (`AI Extraction` & token/cost telemetry, `Fact Verification` claim audit, `Ingestion History`, and `System Diagnostics`) neatly hidden inside the **Advanced information** expander (`expanded=False`) unless explicitly opened by the user.

---

## 5. FastAPI Backend Routes Used (`app/api/dashboard_routes.py` & `app/api/scheduler_routes.py`)

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Live FastAPI & SQLite round-trip latency |
| `GET` | `/system/status` | Non-secret metrics, SQLite state, Gemini readiness |
| `GET` | `/sources` | Enabled RSS/Atom/HTML news sources from `config/sources.yaml` |
| `GET` | `/articles` | Persisted collected articles & ingestion run telemetry |
| `GET` | `/scheduler/status` | Live APScheduler status, interval, and next/last run timestamps |
| `POST` | `/scheduler/start`, `/pause`, `/resume`, `/stop`, `/run-now` | Scheduler lifecycle controls & guarded collection trigger |
| `GET` | `/extractions` | Phase 2 extractions, deterministic verification details & token usage |
| `POST` | `/extraction/run` | Trigger Phase 2 extraction safely under `asyncio.Lock` |
| `POST` | `/editions/generate`, `GET /editions/latest`, `GET /editions`, `GET /editions/{id}` | Digest compilation & historical edition retrieval |

---

## 6. Running Locally

```powershell
# Terminal 1 — FastAPI Backend
.\.venv\Scripts\python.exe run.py serve --host 127.0.0.1 --port 8000

# Terminal 2 — Streamlit Dashboard
.\.venv\Scripts\python.exe -m streamlit run frontend/dashboard.py
```

Open `http://localhost:8501` in your browser.
