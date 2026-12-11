"""Settings page — collection scheduler, news sources, Gemini configuration, and explicit Advanced pipeline tools."""

from __future__ import annotations

from typing import Any, Optional

import pandas as pd
import streamlit as st

from frontend.api_client import BackendAPIError
from frontend.components.metric_cards import (
    render_extraction_usage_panel,
    render_verification_kpis,
)
from frontend.components.news_cards import (
    render_extraction_card,
    render_verification_card,
)
from frontend.components.status_badges import (
    render_backend_offline_state,
    render_inference_mode_banner,
)
from frontend.config import CATEGORY_LABELS, get_frontend_config
from frontend.utils.cache import (
    clear_all_data_caches,
    get_api_client,
    load_articles,
    load_extractions,
    load_scheduler_status,
    load_sources,
    load_system_status,
)
from frontend.utils.formatting import format_compact_timestamp, format_date_day, format_timestamp


def _scheduler_status_label(sched: dict[str, Any]) -> str:
    enabled = bool(sched.get("enabled"))
    running = bool(sched.get("running"))
    paused = bool(sched.get("paused"))
    if not enabled:
        return "Disabled"
    if running and not paused:
        return "Running"
    if running and paused:
        return "Paused"
    return "Stopped"


def _format_last_run_result(sched: dict[str, Any]) -> str:
    status_val = sched.get("last_run_status")
    if not status_val:
        return "No runs recorded yet"
    articles = sched.get("last_run_articles")
    duration = sched.get("last_run_duration")
    trigger = sched.get("last_run_trigger_type") or "manual"
    parts = [f"{status_val} ({trigger})"]
    if articles is not None:
        parts.append(f"{int(articles)} valid articles")
    if duration is not None:
        parts.append(f"{float(duration):.1f}s")
    return " · ".join(parts)


def _render_collection_and_scheduler() -> None:
    sched_status: Optional[dict[str, Any]] = None
    sched_error: Optional[str] = None
    try:
        raw_sched = load_scheduler_status()
        if isinstance(raw_sched, dict) and "enabled" in raw_sched:
            sched_status = raw_sched
    except BackendAPIError as exc:
        sched_error = exc.message

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.subheader("Collection & Scheduler", icon=":material/schedule:", anchor=False)
            with st.container(horizontal=True, horizontal_alignment="right", width="content"):
                if st.button("Refresh status", key="scheduler_refresh_btn", icon=":material/refresh:"):
                    clear_all_data_caches()
                    st.rerun()

        if sched_error is not None:
            st.warning(f"Scheduler status unavailable: {sched_error}", icon=":material/warning:")
            return
        if sched_status is None:
            st.info("Scheduler telemetry is currently unavailable.", icon=":material/info:")
            return

        feedback: Optional[tuple[str, str]] = st.session_state.pop("scheduler_feedback", None)

        enabled = bool(sched_status.get("enabled"))
        running = bool(sched_status.get("running"))
        paused = bool(sched_status.get("paused"))
        interval_minutes = int(sched_status.get("interval_minutes", 60))
        ingestion_active = bool(
            sched_status.get("ingestion_running") or st.session_state.get("ingestion_busy")
        )

        next_run_raw = sched_status.get("next_run_time")
        if not enabled:
            next_run_display = "Disabled"
        elif running and paused:
            next_run_display = "Paused"
        elif running and next_run_raw:
            next_run_display = format_compact_timestamp(next_run_raw)
        else:
            next_run_display = "Not scheduled"

        last_run_raw = sched_status.get("last_run_time")
        last_run_display = format_compact_timestamp(last_run_raw) if last_run_raw else "Never"

        with st.grid(4, min_column_width=145, gap="small"):
            st.metric("Scheduler status", _scheduler_status_label(sched_status))
            st.metric("Collection interval", f"{interval_minutes} min")
            st.metric("Next scheduled run", next_run_display)
            st.metric("Last collection", last_run_display)

        active_txt = "Collection currently running..." if ingestion_active else "Idle"
        st.caption(f"Last result: {_format_last_run_result(sched_status)} · State: {active_txt}")

        if sched_status.get("error_message"):
            st.warning(
                f"Scheduler notice: {sched_status['error_message']}",
                icon=":material/warning:",
            )

        with st.container(horizontal=True, gap="small"):
            run_now_clicked = st.button(
                "Run collection now",
                key="scheduler_run_now_btn",
                type="primary",
                icon=":material/sync:",
                disabled=ingestion_active,
            )
            pause_clicked = st.button(
                "Pause scheduler",
                key="scheduler_pause_btn",
                icon=":material/pause:",
                disabled=not enabled or not running or paused,
            )
            resume_clicked = st.button(
                "Resume scheduler",
                key="scheduler_resume_btn",
                icon=":material/play_arrow:",
                disabled=not enabled or not running or not paused,
            )
            start_clicked = st.button(
                "Start scheduler",
                key="scheduler_start_btn",
                icon=":material/play_circle:",
                disabled=not enabled or (running and not paused),
            )
            stop_clicked = st.button(
                "Stop scheduler",
                key="scheduler_stop_btn",
                icon=":material/stop:",
                disabled=not running,
            )

        client = get_api_client()
        if start_clicked:
            try:
                res = client.start_scheduler()
                clear_all_data_caches()
                st.session_state["scheduler_feedback"] = (
                    "success",
                    res.get("message", "Scheduler started successfully."),
                )
                st.rerun()
            except BackendAPIError as exc:
                feedback = ("error", f"Could not start scheduler: {exc.message}")
        elif pause_clicked:
            try:
                res = client.pause_scheduler()
                clear_all_data_caches()
                st.session_state["scheduler_feedback"] = (
                    "info",
                    res.get("message", "Scheduler paused."),
                )
                st.rerun()
            except BackendAPIError as exc:
                feedback = ("error", f"Could not pause scheduler: {exc.message}")
        elif resume_clicked:
            try:
                res = client.resume_scheduler()
                clear_all_data_caches()
                st.session_state["scheduler_feedback"] = (
                    "success",
                    res.get("message", "Scheduler resumed."),
                )
                st.rerun()
            except BackendAPIError as exc:
                feedback = ("error", f"Could not resume scheduler: {exc.message}")
        elif stop_clicked:
            try:
                res = client.stop_scheduler()
                clear_all_data_caches()
                st.session_state["scheduler_feedback"] = (
                    "warning",
                    res.get("message", "Scheduler stopped."),
                )
                st.rerun()
            except BackendAPIError as exc:
                feedback = ("error", f"Could not stop scheduler: {exc.message}")
        elif run_now_clicked and not st.session_state.get("ingestion_busy"):
            st.session_state["ingestion_busy"] = True
            should_rerun = False
            try:
                with st.spinner("Running multi-source news collection..."):
                    res = client.run_scheduler_now()
                    st.session_state["last_ingestion_run"] = res.get("run")
                    clear_all_data_caches()
                    msg = f"Ingestion completed. {res.get('message', '')}".strip()
                st.session_state["scheduler_feedback"] = ("success", msg)
                should_rerun = True
            except BackendAPIError as exc:
                if exc.status_code == 409:
                    feedback = ("warning", f"Ingestion already running. {exc.message}")
                else:
                    feedback = ("error", f"Ingestion failed: {exc.message}")
            finally:
                st.session_state["ingestion_busy"] = False
            if should_rerun:
                st.rerun()

        if feedback is not None:
            level, text_msg = feedback
            if level == "success":
                st.success(text_msg, icon=":material/check_circle:")
            elif level == "warning":
                st.warning(text_msg, icon=":material/warning:")
            elif level == "info":
                st.info(text_msg, icon=":material/info:")
            else:
                st.error(text_msg, icon=":material/error:")


def _render_sources_summary(sources_payload: dict[str, Any]) -> None:
    sources = sources_payload.get("sources") or []
    enabled_cnt = int(sources_payload.get("enabled_sources", 0))
    total_cnt = int(sources_payload.get("total_sources", 0))

    with st.container(border=True):
        st.subheader("News Sources", icon=":material/rss_feed:", anchor=False)
        st.caption(f"{enabled_cnt} of {total_cnt} configured sources active")
        if not sources:
            st.info("No news sources configured in config/sources.yaml.", icon=":material/info:")
            return
        for src in sources:
            name = src.get("name", "Unknown source")
            fmt = str(src.get("type", "")).upper()
            is_enabled = bool(src.get("enabled"))
            status_txt = ":green[Enabled]" if is_enabled else ":gray[Disabled]"
            st.markdown(f"**{name}** · `{fmt}` · {status_txt}")


def _render_ai_provider_summary(status_data: dict[str, Any]) -> None:
    llm = status_data.get("llm") or {}
    provider = str(llm.get("provider") or "gemini").capitalize()
    model_name = str(llm.get("configured_model") or "gemini-3.5-flash")
    mock_mode = bool(llm.get("mock_mode"))
    status_state = str(llm.get("status_state") or ("mock" if mock_mode else "gemini_live"))
    mode_label = str(llm.get("inference_mode_label") or "Mock Mode")
    err_msg = llm.get("error_message")

    with st.container(border=True):
        st.subheader("AI Provider & Model", icon=":material/psychology:", anchor=False)
        c1, c2, c3 = st.columns(3)
        c1.markdown(f"**Provider:** {provider}")
        c2.markdown(f"**Configured model:** `{model_name}`")
        c3.markdown(f"**Inference mode:** {mode_label}")
        render_inference_mode_banner(
            mock_mode=mock_mode,
            model_name=model_name,
            status_state=status_state,
            error_message=err_msg,
        )


def _render_advanced_ai_extraction(status_data: dict[str, Any]) -> None:
    payload = load_extractions(limit=300)
    llm_info = status_data.get("llm") or {}
    mock_mode = bool(llm_info.get("mock_mode", payload.get("mock_mode", True)))
    model_name = str(
        llm_info.get("configured_model") or payload.get("model_name") or "gemini-3.5-flash"
    )

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="bottom"):
            mode_choice = st.selectbox(
                "Extraction execution mode",
                options=["backend", "live", "mock"],
                format_func=lambda v: {
                    "backend": f"Use backend config ({'Mock Mode' if mock_mode else 'Gemini Live'})",
                    "live": f"Gemini Live ({model_name})",
                    "mock": "Mock Mode (Offline deterministic test)",
                }[v],
                key="extract_mode_override",
                width="stretch",
            )
            force_reprocess = st.checkbox(
                "Reprocess cached",
                value=False,
                key="extract_force_reprocess",
            )
            extract_clicked = st.button(
                "Run AI Extraction",
                key="extract_new_stories_btn",
                type="primary",
                icon=":material/play_arrow:",
                disabled=bool(st.session_state["extraction_busy"]),
            )

    if extract_clicked and not st.session_state["extraction_busy"]:
        st.session_state["extraction_busy"] = True
        mock_override: Optional[bool] = None
        if mode_choice == "live":
            mock_override = False
        elif mode_choice == "mock":
            mock_override = True
        try:
            with st.spinner("Running Phase 2 story extraction..."):
                result = get_api_client().trigger_extraction(
                    force_reprocess=force_reprocess,
                    mock_mode=mock_override,
                )
                st.session_state["last_extraction_run"] = result.get("run")
                clear_all_data_caches()
                st.success(result.get("message", "Story extraction complete."), icon=":material/check_circle:")
            payload = load_extractions(limit=300)
        except BackendAPIError as exc:
            if exc.status_code == 400:
                st.error(exc.message, icon=":material/error:")
            elif exc.status_code == 409:
                st.warning(exc.message, icon=":material/warning:")
            elif exc.status_code == 429:
                st.error(f"Gemini API rate limit exceeded: {exc.message}", icon=":material/error:")
            elif exc.status_code == 503:
                st.error(f"Gemini API inference is unavailable: {exc.message}", icon=":material/error:")
            else:
                st.error(f"Extraction failed: {exc.message}", icon=":material/error:")
        finally:
            st.session_state["extraction_busy"] = False

    last_run = st.session_state.get("last_extraction_run") or payload.get("latest_run")
    render_extraction_usage_panel(
        last_run,
        title="Latest Extraction Usage & Cost",
        pricing_version=payload.get("pricing_version"),
    )

    items = payload.get("items") or []
    editorial_items = [it for it in items if it.get("category") != "IRRELEVANT"]
    if not editorial_items:
        st.info("No editorial extracted stories stored yet.", icon=":material/info:")
        return

    companies = sorted({str(it.get("company")) for it in editorial_items if it.get("company")})
    dates = sorted(
        {d for it in editorial_items for d in [format_date_day(it.get("published_at"))] if d},
        reverse=True,
    )
    f1, f2, f3, f4 = st.columns(4)
    sel_cat = f1.selectbox(
        "Category",
        options=["All", "FUNDRAISING", "TALENT_LEADERSHIP_MOVES", "STARTUPS_HIRING", "COMPANY_SPOTLIGHT"],
        format_func=lambda v: "All categories" if v == "All" else CATEGORY_LABELS.get(v, v),
        key="ai_filter_category",
    )
    sel_company = f2.selectbox("Company", options=["All", *companies], key="ai_filter_company")
    sel_date = f3.selectbox("Date", options=["All", *dates], key="ai_filter_date")
    sel_review = f4.selectbox(
        "Verification",
        options=["All", "verified", "needs_review", "failed"],
        format_func=lambda v: {
            "All": "All statuses",
            "verified": "Verified",
            "needs_review": "Needs Review",
            "failed": "Failed Verification",
        }[v],
        key="ai_filter_review",
    )

    filtered = [
        it
        for it in editorial_items
        if (sel_cat == "All" or it.get("category") == sel_cat)
        and (sel_company == "All" or it.get("company") == sel_company)
        and (sel_date == "All" or format_date_day(it.get("published_at")) == sel_date)
        and (sel_review == "All" or it.get("verification_badge") == sel_review)
    ]
    st.caption(f"Showing {len(filtered)} editorial stories.")
    for item in filtered[:25]:
        render_extraction_card(item)


def _render_advanced_verification() -> None:
    payload = load_extractions(limit=300)
    render_verification_kpis(
        verified_count=int(payload.get("verified_count", 0)),
        needs_review_count=int(payload.get("needs_review_count", 0)),
        failed_count=int(payload.get("failed_count", 0)),
        verification_rate=payload.get("verification_rate"),
    )
    items = payload.get("items") or []
    editorial_items = [it for it in items if it.get("category") != "IRRELEVANT"]
    if not editorial_items:
        st.info("No extraction verification records stored yet.", icon=":material/info:")
        return

    c1, c2 = st.columns(2)
    sel_cat = c1.selectbox(
        "Category",
        options=["All", "FUNDRAISING", "TALENT_LEADERSHIP_MOVES", "STARTUPS_HIRING", "COMPANY_SPOTLIGHT"],
        format_func=lambda v: "All categories" if v == "All" else CATEGORY_LABELS.get(v, v),
        key="verif_filter_category",
    )
    sel_status = c2.selectbox(
        "Status",
        options=["All", "verified", "needs_review", "failed"],
        format_func=lambda v: {
            "All": "All verification statuses",
            "verified": "Verified",
            "needs_review": "Needs Review",
            "failed": "Failed Verification",
        }[v],
        key="verif_filter_status",
    )
    filtered = [
        it
        for it in editorial_items
        if (sel_cat == "All" or it.get("category") == sel_cat)
        and (sel_status == "All" or it.get("verification_badge") == sel_status)
    ]
    st.caption(f"Showing {len(filtered)} of {len(editorial_items)} verification records.")
    for item in filtered[:25]:
        render_verification_card(item)


def _render_advanced_ingestion(sources_payload: dict[str, Any]) -> None:
    articles_payload = load_articles(limit=200)
    sources = sources_payload.get("sources") or []
    if sources:
        src_df = pd.DataFrame(
            [
                {
                    "Source": s.get("name"),
                    "Type": str(s.get("type", "")).upper(),
                    "Enabled": bool(s.get("enabled")),
                    "Max Items": s.get("max_items"),
                    "Feed URL": s.get("url"),
                }
                for s in sources
            ]
        )
        st.dataframe(
            src_df,
            hide_index=True,
            width="stretch",
            alt="Configured news source feeds and settings",
            column_config={"Feed URL": st.column_config.LinkColumn("Feed URL")},
        )

    latest_run = st.session_state.get("last_ingestion_run") or articles_payload.get("latest_ingestion_run")
    if latest_run:
        st.markdown(
            f"**Latest Run (`{latest_run.get('run_id', 'N/A')}`)** · "
            f"Trigger: `{latest_run.get('trigger_type', 'manual')}` · "
            f"Status: `{latest_run.get('execution_status', 'success')}` · "
            f"Valid: {int(latest_run.get('valid_articles', 0))}"
        )
        source_results = latest_run.get("source_results") or []
        if source_results:
            res_df = pd.DataFrame(
                [
                    {
                        "Source": r.get("source_name"),
                        "Status": r.get("status"),
                        "Fetched": int(r.get("items_fetched", 0)),
                        "Duration (ms)": round(float(r.get("duration_ms", 0.0)), 1),
                        "Error": r.get("error_message") or "",
                    }
                    for r in source_results
                ]
            )
            st.dataframe(
                res_df,
                hide_index=True,
                width="stretch",
                alt="Per-source execution summary for the latest ingestion run",
            )

    recent_runs = articles_payload.get("recent_runs") or []
    if recent_runs:
        hist_df = pd.DataFrame(
            [
                {
                    "Run ID": r.get("run_id"),
                    "Trigger": r.get("trigger_type") or "manual",
                    "Status": r.get("execution_status") or "success",
                    "Started": format_timestamp(r.get("started_at")),
                    "Duration (s)": round(float(r.get("duration_seconds") or 0.0), 2),
                    "Valid": int(r.get("valid_articles", 0)),
                    "Failed": int(r.get("sources_failed", 0)),
                }
                for r in recent_runs
            ]
        )
        st.dataframe(
            hist_df,
            hide_index=True,
            width="stretch",
            alt="Recent manual and scheduled ingestion runs",
        )


def _render_advanced_diagnostics(status_data: dict[str, Any]) -> None:
    cfg = get_frontend_config()
    healthy, _health_payload, latency_ms, _health_err = get_api_client().measure_health()
    metrics = status_data.get("metrics") or {}
    llm = status_data.get("llm") or {}
    pstate = status_data.get("pipeline_state") or {}

    c1, c2 = st.columns(2)
    with c1:
        with st.container(border=True):
            st.markdown("**FastAPI & SQLite Diagnostics**")
            st.markdown(f"API URL: `{cfg.backend_url}` (`{'Healthy' if healthy else 'Check required'}`)")
            st.markdown(f"Latency: `{latency_ms:.1f} ms`" if latency_ms is not None else "Latency: Unavailable")
            st.markdown(f"Database: `{status_data.get('database_backend', 'sqlite')}` · `{status_data.get('database_target', 'Unknown')}`")
            st.markdown(
                f"Stored records: `{int(metrics.get('articles_count', 0))}` articles · "
                f"`{int(metrics.get('clusters_count', 0))}` clusters · "
                f"`{int(metrics.get('editions_count', 0))}` editions"
            )
    with c2:
        with st.container(border=True):
            st.markdown("**Runtime & Gemini Diagnostics**")
            st.markdown(f"Gemini API key: `{'Configured' if llm.get('api_key_configured') else 'Missing'}`")
            st.markdown(f"Model reachable: `{'Yes' if llm.get('service_reachable') else 'No'}`")
            st.markdown(f"Python: `{status_data.get('python_version', 'Unknown')}` · App `{status_data.get('app_version', 'Unknown')}`")
            jobs = [
                name
                for name, active in (
                    ("Ingestion", pstate.get("ingestion_running")),
                    ("Extraction", pstate.get("extraction_running")),
                )
                if active
            ]
            st.markdown(f"Active jobs: `{', '.join(jobs) if jobs else 'Idle'}`")


st.title("Settings", anchor=False)
st.caption("Configure news collection, automated scheduling, AI extraction, and system controls.")

if "ingestion_busy" not in st.session_state:
    st.session_state["ingestion_busy"] = False
if "extraction_busy" not in st.session_state:
    st.session_state["extraction_busy"] = False
if "last_ingestion_run" not in st.session_state:
    st.session_state["last_ingestion_run"] = None
if "last_extraction_run" not in st.session_state:
    st.session_state["last_extraction_run"] = None

try:
    status_data = load_system_status(check_llm=True)
    sources_payload = load_sources()
except BackendAPIError as exc:
    render_backend_offline_state(exc.message)
    st.stop()

extractions_summary: dict[str, Any] = {}
try:
    raw_ext = load_extractions(limit=1)
    if isinstance(raw_ext, dict):
        extractions_summary = raw_ext
except BackendAPIError:
    extractions_summary = {}

_render_collection_and_scheduler()
_render_sources_summary(sources_payload)
_render_ai_provider_summary(status_data)

latest_usage_run = st.session_state.get("last_extraction_run") or extractions_summary.get("latest_run")
if not isinstance(latest_usage_run, dict):
    latest_usage_run = None
llm_pricing_version = (status_data.get("llm") or {}).get("pricing_version") or extractions_summary.get("pricing_version")
if not isinstance(llm_pricing_version, str):
    llm_pricing_version = None
render_extraction_usage_panel(
    latest_usage_run,
    title="Token Usage & Cost",
    pricing_version=llm_pricing_version,
)

adv_expander = st.expander(
    "Advanced diagnostics",
    expanded=False,
    key="settings_advanced_expander",
    on_change="rerun",
    icon=":material/tune:",
)
if adv_expander.open:
    with adv_expander:
        active_tab = st.segmented_control(
            "Advanced view",
            ["AI Extraction", "Fact Verification", "Ingestion History", "System Diagnostics"],
            default="AI Extraction",
            required=True,
            key="settings_advanced_tab",
            label_visibility="collapsed",
        )
        if active_tab == "AI Extraction":
            _render_advanced_ai_extraction(status_data)
        elif active_tab == "Fact Verification":
            _render_advanced_verification()
        elif active_tab == "Ingestion History":
            _render_advanced_ingestion(sources_payload)
        else:
            _render_advanced_diagnostics(status_data)
