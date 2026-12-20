#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
UPPCL Master Billing MRI Analysis Dashboard (DuckDB Powered)
Matches & extends the executive UI of Open Access with:
- Standalone DuckDB/Parquet engine (mri_analysis.py) — zero full-dataset RAM loads
- 24 Omnidirectional Excel AutoFilter dropdowns (Rule #7 & #12)
- 8 Executive KPI cards with clickable 1:1 streaming download links & drilldown cohorts
- Subtotaled Administrative Hierarchy Summary table where EVERY value is a clickable
  DuckDB streaming download hyperlink with strict 1:1 consumer count parity (Rule #6)
- 5 Interactive visualization & breakdown tabs
- Paginated consumer-level drilldown table with search, column presets, and CSV/CSV.GZ/XLSX export
"""

import os
import re
import sys
import json
import math
import html
import time
import hashlib
import threading
import subprocess
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from mri_analysis import (
    COLUMN_PRESETS,
    DEFAULT_CACHE_DIR,
    DEFAULT_RATE_PER_KW,
    EXCEL_MAX_ROWS,
    FILTER_COL_NAMES,
    FILTER_DIMENSIONS,
    MONTH_NAMES,
    PLAIN_CSV_MAX_ROWS,
    STYLED_EXCEL_MAX_ROWS,
    SUGGESTED_MAPPING_FILE,
    build_parquet_from_dossier_csv,
    build_parquet_from_master_dir,
    export_excel_streaming,
    format_currency_dual,
    format_in,
    generate_excel_export,
    get_duckdb_resource_config,
    get_parquet_columns,
    list_cached_parquets,
    parse_folder_period,
    query_admin_hierarchy_summary,
    query_chart_series,
    query_consumer_page,
    query_dimension_breakdown,
    query_kpi_summary,
    query_omnidirectional_options,
    query_unfiltered_domains,
    stream_export_csv,
)

# ----------------- PATHS -----------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOOTSTRAP_DOSSIER = os.path.join(BASE_DIR, "output", "consumer_dossiers", "ALL_UP_matching.csv.gz")

# ----------------- PAGE CONFIGURATION -----------------
st.set_page_config(
    page_title="UPPCL Master Billing MRI Analysis (DuckDB)",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ----------------- EXECUTIVE DARK-NAVY STYLING -----------------
def render_html(raw_html: str):
    """Cleanly renders raw HTML without markdown code-block interception."""
    cleaned = "\n".join(line.strip() for line in raw_html.splitlines() if line.strip())
    st.html(cleaned)

render_html("""
<style>
    .main .block-container, .block-container {
        padding-top: 1.1rem !important;
        padding-bottom: 2.5rem !important;
        max-width: 98.5% !important;
    }

    /* Executive Header Banner */
    .header-banner {
        background: linear-gradient(90deg, #0F172A 0%, #1E293B 100%);
        padding: 14px 22px;
        border-radius: 10px;
        border: 1px solid #334155;
        margin-bottom: 12px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 10px;
    }
    .header-title {
        font-size: 1.4rem;
        font-weight: 800;
        color: #F8FAFC;
        margin: 0;
        letter-spacing: -0.01em;
    }
    .header-sub {
        font-size: 0.80rem;
        color: #94A3B8;
        margin-top: 3px;
        margin-bottom: 0;
    }
    .header-badge {
        background: rgba(56, 189, 248, 0.14);
        border: 1px solid #38BDF8;
        color: #38BDF8;
        font-size: 0.78rem;
        font-weight: 700;
        padding: 5px 12px;
        border-radius: 9999px;
        white-space: nowrap;
    }

    /* Filter Band Headers */
    .filter-band-header {
        font-size: 0.76rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        color: #0284C7;
        margin-top: 8px;
        margin-bottom: 4px;
    }

    /* KPI Cards (High-Contrast Dark Slate) */
    .kpi-grid {
        display: grid;
        grid-template-columns: repeat(4, 1fr);
        gap: 12px;
        margin-bottom: 8px;
    }
    @media (max-width: 1100px) {
        .kpi-grid { grid-template-columns: repeat(2, 1fr); }
    }
    .kpi-item {
        background: linear-gradient(180deg, #0F172A 0%, #162032 100%);
        border: 1px solid #334155;
        border-radius: 10px;
        padding: 13px 16px;
        transition: all 0.18s ease;
    }
    .kpi-item:hover {
        border-color: #38BDF8;
        box-shadow: 0 4px 14px rgba(56, 189, 248, 0.16);
    }
    .kpi-item.active-drill {
        border-color: #38BDF8;
        box-shadow: 0 0 0 2px #38BDF8;
    }
    .kpi-header-label {
        font-size: 0.71rem;
        font-weight: 700;
        text-transform: uppercase;
        color: #94A3B8;
        letter-spacing: 0.04em;
        margin-bottom: 4px;
    }
    .kpi-primary-val {
        font-size: 1.48rem;
        font-weight: 800;
        color: #38BDF8;
        line-height: 1.18;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
    }
    .kpi-primary-val a {
        color: inherit !important;
        text-decoration: underline !important;
        text-underline-offset: 3px;
        cursor: pointer;
    }
    .kpi-primary-val a:hover {
        color: #7DD3FC !important;
    }
    .kpi-secondary-info {
        font-size: 0.75rem;
        color: #CBD5E1;
        margin-top: 4px;
        white-space: nowrap;
    }
    .kpi-secondary-info a {
        color: #38BDF8 !important;
        text-decoration: underline !important;
    }

    /* Sticky Interactive Hyperlinked Summary Tables */
    .table-container {
        width: 100%;
        max-height: 540px;
        overflow-x: auto;
        overflow-y: auto;
        border: 1px solid #334155;
        border-radius: 10px;
        box-shadow: 0 4px 10px rgba(0, 0, 0, 0.12);
        background: #FFFFFF;
        margin-top: 6px;
        margin-bottom: 12px;
    }
    .custom-table {
        width: 100%;
        border-collapse: separate;
        border-spacing: 0;
        font-size: 12.8px;
        color: #1E293B;
        white-space: nowrap !important;
    }
    .custom-table thead th {
        position: sticky;
        top: 0;
        background-color: #0F172A !important;
        color: #F8FAFC !important;
        font-weight: 700;
        text-align: left;
        padding: 10px 12px;
        border-bottom: 2px solid #38BDF8;
        z-index: 10;
        letter-spacing: 0.25px;
    }
    .custom-table thead th.num {
        text-align: right;
    }
    .custom-table tbody tr:nth-child(even) {
        background-color: #F8FAFC;
    }
    .custom-table tbody tr:hover {
        background-color: #E0F2FE !important;
    }
    .custom-table td {
        padding: 8px 12px;
        border-bottom: 1px solid #E2E8F0;
        vertical-align: middle;
    }
    .custom-table td.num {
        text-align: right;
        font-variant-numeric: tabular-nums;
        font-weight: 500;
    }
    .custom-table tr.subtotal-row {
        background-color: #E2E8F0 !important;
        font-weight: 700 !important;
        color: #0F172A !important;
    }
    .custom-table tr.subtotal-row td {
        border-top: 1px solid #94A3B8;
        border-bottom: 1px solid #94A3B8;
        padding: 9px 12px;
    }
    .custom-table tr.grand-total-row {
        position: sticky;
        bottom: 0;
        background-color: #BAE6FD !important;
        font-weight: 800 !important;
        color: #0369A1 !important;
        z-index: 9;
    }
    .custom-table tr.grand-total-row td {
        border-top: 2px solid #0284C7 !important;
        border-bottom: 2px solid #0284C7 !important;
        padding: 11px 12px;
        font-size: 13.4px;
    }
    .table-link-text {
        color: #0284C7 !important;
        font-weight: 600;
        text-decoration: underline !important;
        text-underline-offset: 2px;
    }
    .table-link-num {
        color: #0F172A !important;
        font-weight: 600;
        text-decoration: underline !important;
        text-underline-offset: 2px;
        font-variant-numeric: tabular-nums;
    }
    .table-link-sub {
        color: #0F172A !important;
        font-weight: 700;
        text-decoration: underline !important;
        text-underline-offset: 2px;
        font-variant-numeric: tabular-nums;
    }
    .table-link-gt {
        color: #0369A1 !important;
        font-weight: 800;
        text-decoration: underline !important;
        text-underline-offset: 2px;
        font-variant-numeric: tabular-nums;
    }
    .table-link-text:hover, .table-link-num:hover, .table-link-sub:hover, .table-link-gt:hover {
        color: #0369A1 !important;
        background: rgba(56, 189, 248, 0.14);
        border-radius: 3px;
    }
    .action-btn {
        display: inline-block;
        background: #0284C7;
        color: #FFFFFF !important;
        font-weight: 600;
        font-size: 11.5px;
        padding: 5px 11px;
        border-radius: 6px;
        text-decoration: none !important;
        white-space: nowrap;
    }
    .action-btn:hover { background: #0369A1; }
    .action-btn-gt { background: #059669; }
    .action-btn-gt:hover { background: #047857; }
    .dl-pill-link {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 100%;
        background: linear-gradient(90deg, #0284C7 0%, #0369A1 100%);
        color: #FFFFFF !important;
        font-weight: 700;
        font-size: 0.86rem;
        padding: 9px 14px;
        border-radius: 8px;
        text-decoration: none !important;
        box-sizing: border-box;
    }
    .dl-pill-link:hover { filter: brightness(1.08); }
</style>
""")

# ----------------- EMBEDDED DUCKDB STREAMING DOWNLOAD SERVER -----------------
MAX_TOKENS = 6000


def _sanitize_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(name)).strip("_.") or "mri_export"


@st.cache_resource
def get_duckdb_export_server():
    """Starts one daemon ThreadingHTTPServer bound to 127.0.0.1 for O(1)-RAM DuckDB streaming exports."""
    token_store: OrderedDict = OrderedDict()
    lock = threading.Lock()

    class DuckExportHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                payload = json.dumps({"status": "ok", "tokens": len(token_store)}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            if parsed.path != "/download":
                self.send_error(404, "Not Found")
                return

            token = (parse_qs(parsed.query).get("t") or [""])[0]
            with lock:
                spec = token_store.get(token)
            if not spec:
                self.send_error(404, "Download link expired. Please refresh the dashboard.")
                return

            filename = spec["filename"]
            use_gz = filename.endswith(".gz")
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip" if use_gz else "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

            try:
                stream_export_csv(
                    parquet_path=spec["parquet_path"],
                    out_sink=self.wfile,
                    filters=spec["filters"],
                    cohort=spec["cohort"],
                    search_term=spec.get("search_term", ""),
                    columns=spec.get("columns"),
                    use_gzip=use_gz,
                    expected_count=spec.get("expected_count"),
                    label=filename,
                )
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            except Exception as e:
                print(f"[EXPORT SERVER ERROR] {filename}: {e}", file=sys.stderr)

    server = ThreadingHTTPServer(("127.0.0.1", 0), DuckExportHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True, name="mri_duckdb_export").start()
    return {"port": port, "tokens": token_store, "lock": lock}


def make_download_url(
    export_state: Dict[str, Any],
    parquet_path: str,
    filters: Dict[str, List[str]],
    cohort: str,
    expected_count: Optional[int],
    stem: str,
    overrides: Optional[Dict[str, List[str]]] = None,
    search_term: str = "",
    columns: Optional[List[str]] = None,
    force_gz: Optional[bool] = None,
) -> Tuple[str, str]:
    merged = {k: sorted({str(x) for x in v}) for k, v in (filters or {}).items()}
    if overrides:
        for k, v in overrides.items():
            merged[k] = sorted({str(x) for x in v})
    if overrides and "DIV_CODE" in overrides:
        for drop_k in ("DISCOM", "ZONE_NAME", "CIRCLE_NAME", "DIVISION_NAME"):
            merged.pop(drop_k, None)

    if force_gz is not None:
        use_gz = force_gz
    else:
        use_gz = (expected_count is not None and expected_count > PLAIN_CSV_MAX_ROWS)
    ext = "csv.gz" if use_gz else "csv"
    cnt_sfx = f"_{int(expected_count)}_rows" if expected_count is not None else ""
    filename = f"{_sanitize_name(stem)}_{cohort}{cnt_sfx}.{ext}"

    canonical = json.dumps(
        {
            "p": os.path.abspath(parquet_path),
            "f": merged,
            "c": cohort,
            "s": search_term,
            "cols": columns,
            "e": int(expected_count) if expected_count is not None else None,
            "n": filename,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    token = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    with export_state["lock"]:
        store = export_state["tokens"]
        if token in store:
            store.move_to_end(token)
        else:
            store[token] = {
                "parquet_path": os.path.abspath(parquet_path),
                "filters": merged,
                "cohort": cohort,
                "search_term": search_term,
                "columns": columns,
                "expected_count": int(expected_count) if expected_count is not None else None,
                "filename": filename,
            }
            while len(store) > MAX_TOKENS:
                store.popitem(last=False)
    return f"http://127.0.0.1:{export_state['port']}/download?t={token}", filename


def cell_link(text: str, url: str, row_type: str = "detail", is_numeric: bool = False, style: str = "", title: str = "") -> str:
    if row_type == "grand_total":
        cls = "table-link-gt"
    elif row_type == "subtotal":
        cls = "table-link-sub"
    elif is_numeric:
        cls = "table-link-num"
    else:
        cls = "table-link-text"
    s_attr = f' style="{style}"' if style else ""
    t_attr = f' title="{html.escape(title)}"' if title else ""
    return f'<a class="{cls}" href="{url}"{s_attr}{t_attr}>{text}</a>'


# ----------------- NATIVE FOLDER PICKER (SUBPROCESS SAFE) -----------------
def browse_for_folder(initial_dir: str = "") -> str:
    start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else BASE_DIR
    script = (
        "import os, sys, tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update(); "
        "d = filedialog.askdirectory(title='Select Master Data Folder', initialdir=sys.argv[1]); "
        "r.destroy(); print(os.path.normpath(d) if d else '')"
    )
    try:
        res = subprocess.run([sys.executable, "-c", script, start_dir], capture_output=True, text=True, timeout=120)
        return res.stdout.strip() if res.returncode == 0 else ""
    except Exception:
        return ""


def browse_for_mapping_file(initial_dir: str = "") -> str:
    start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else BASE_DIR
    script = (
        "import os, sys, tkinter as tk; from tkinter import filedialog; "
        "r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True); r.update(); "
        "d = filedialog.askopenfilename(title='Select Division Code Mapping Excel File', "
        "initialdir=sys.argv[1], filetypes=[('Excel Workbooks', '*.xlsx *.xls'), ('All Files', '*.*')]); "
        "r.destroy(); print(os.path.normpath(d) if d else '')"
    )
    try:
        res = subprocess.run([sys.executable, "-c", script, start_dir], capture_output=True, text=True, timeout=120)
        return res.stdout.strip() if res.returncode == 0 else ""
    except Exception:
        return ""


# ----------------- CACHED DUCKDB READERS -----------------
@st.cache_data(show_spinner=False)
def cached_domains(parquet_path: str, mtime: float) -> Dict[str, List[str]]:
    return query_unfiltered_domains(parquet_path)


@st.cache_data(show_spinner=False)
def cached_omnidirectional(parquet_path: str, mtime: float, filters_json: str, master_domains: Dict[str, List[str]]) -> Dict[str, List[str]]:
    return query_omnidirectional_options(parquet_path, json.loads(filters_json), master_domains)


@st.cache_data(show_spinner=False)
def cached_kpi(parquet_path: str, mtime: float, filters_json: str) -> Dict[str, Any]:
    return query_kpi_summary(parquet_path, json.loads(filters_json))


@st.cache_data(show_spinner=False)
def cached_admin_summary(parquet_path: str, mtime: float, filters_json: str, group_col: str, include_subtotals: bool) -> pd.DataFrame:
    return query_admin_hierarchy_summary(parquet_path, json.loads(filters_json), group_col=group_col, include_subtotals=include_subtotals)


@st.cache_data(show_spinner=False)
def cached_chart(parquet_path: str, mtime: float, filters_json: str, chart_type: str) -> pd.DataFrame:
    return query_chart_series(parquet_path, json.loads(filters_json), chart_type)


@st.cache_data(show_spinner=False)
def cached_breakdown(parquet_path: str, mtime: float, filters_json: str, dim_col: str, limit: int = 30) -> pd.DataFrame:
    return query_dimension_breakdown(parquet_path, json.loads(filters_json), dim_col, limit=limit)


@st.cache_data(show_spinner=False)
def cached_columns(parquet_path: str, mtime: float) -> List[str]:
    return get_parquet_columns(parquet_path, include_internal=False)


# ----------------- SESSION STATE -----------------
if "folder_path" not in st.session_state:
    st.session_state.folder_path = ""
if "folder_path_widget" not in st.session_state:
    st.session_state.folder_path_widget = st.session_state.folder_path
if "ov_month_widget" not in st.session_state:
    st.session_state.ov_month_widget = ""
if "ov_year_widget" not in st.session_state:
    st.session_state.ov_year_widget = ""
if "mapping_file" not in st.session_state:
    st.session_state.mapping_file = ""
if "active_parquet" not in st.session_state:
    st.session_state.active_parquet = ""
if "active_meta" not in st.session_state:
    st.session_state.active_meta = {}
if "drilldown_cohort" not in st.session_state:
    st.session_state.drilldown_cohort = "all"
if "user_choices" not in st.session_state:
    st.session_state.user_choices = {}
if "committed_bases" not in st.session_state:
    st.session_state.committed_bases = {}
if "last_searches" not in st.session_state:
    st.session_state.last_searches = {}


def _resolve_pending_period(folder_path: str, ov_month: str, ov_year: str) -> Dict[str, Any]:
    """Resolves the selected/pending period immediately including manual month/year overrides."""
    base = parse_folder_period(folder_path) if folder_path else {"month": "", "year": "", "code": "", "display": "Not Selected"}
    eff_m = ov_month.strip() or base.get("month", "")
    eff_y = ov_year.strip() or base.get("year", "")
    is_override = bool(ov_month.strip() or ov_year.strip())
    if eff_m and eff_y and eff_m in MONTH_NAMES:
        label = f"{MONTH_NAMES[eff_m]} {eff_y}" + (" (Override)" if is_override else "")
        code = f"{eff_m}{eff_y}"
    elif eff_m and eff_m in MONTH_NAMES:
        label = f"{MONTH_NAMES[eff_m]} (Year Pending)"
        code = ""
    else:
        label = base.get("display", "Not Selected")
        code = base.get("code", "")
    return {"month": eff_m, "year": eff_y, "code": code, "display": label, "is_override": is_override}


# ----------------- HEADER BANNER -----------------
meta = st.session_state.active_meta or {}
loaded_label = str(meta.get("billing_month_label") or "").strip()
loaded_code = str(meta.get("billing_period_code") or "").strip()
period_badge = f"Loaded: {loaded_label}" if (st.session_state.active_parquet and loaded_label) else "No Dataset Loaded"

render_html(f"""
<div class="header-banner">
    <div>
        <div class="header-title">⚡ UPPCL Master Billing MRI Analysis Dashboard</div>
        <div class="header-sub">DuckDB Vectorized Engine • Pure Authentic Portal Data • Criteria: OPR_FLG = 'Y', Converted LOAD ≥ 5 KW (All Billing Cycles)</div>
    </div>
    <div class="header-badge">📅 {html.escape(period_badge)}</div>
</div>
""")

# ----------------- TOP CONTROL BAR -----------------
p1, p2, p3, p4, p5 = st.columns([3.6, 1.1, 2.2, 1.4, 1.4])
with p1:
    if st.session_state.folder_path_widget != st.session_state.folder_path:
        st.session_state.folder_path_widget = st.session_state.folder_path
    folder_in = st.text_input(
        "Master Data Folder Path",
        key="folder_path_widget",
        placeholder="Select or paste Master Data folder path...",
        label_visibility="collapsed",
    )
    if folder_in != st.session_state.folder_path:
        st.session_state.folder_path = folder_in
with p2:
    if st.button("📂 Browse", use_container_width=True):
        chosen = browse_for_folder(st.session_state.folder_path)
        if chosen:
            st.session_state.folder_path = chosen
            st.session_state.folder_path_widget = chosen
            st.rerun()
p_info = _resolve_pending_period(
    st.session_state.folder_path,
    st.session_state.ov_month_widget,
    st.session_state.ov_year_widget,
)
with p3:
    render_html(f"""
    <div style="background:#0F172A;border:1px solid #334155;border-radius:8px;padding:7px 12px;height:38px;display:flex;align-items:center;justify-content:space-between;">
        <span style="font-size:0.78rem;color:#94A3B8;">Selected Period:</span>
        <span style="font-size:0.84rem;font-weight:700;color:#38BDF8;">{html.escape(p_info['display'])}</span>
    </div>
    """)
with p4:
    btn_load = st.button("🚀 Load / Extract", type="primary", use_container_width=True)
with p5:
    btn_refresh = st.button("🔄 Refresh Cache", use_container_width=True)

if (
    st.session_state.active_parquet
    and loaded_code
    and p_info.get("code")
    and p_info["code"] != loaded_code
):
    st.info(
        f"ℹ️ Selected period **{p_info['display']}** differs from currently loaded dataset **{loaded_label}**. "
        "Select your Division Code Mapping Excel file (in the expander below) and click **🚀 Load / Extract** to switch months."
    )

with st.expander("🛠️ Data Source, Division Mapping File, DuckDB Resources & Period Override", expanded=False):
    mp1, mp2 = st.columns([4.5, 1.3])
    with mp1:
        mp_in = st.text_input(
            "Division Code Mapping Excel File (.xlsx/.xls) — Required for Extraction / Bootstrap (Rule #15):",
            value=st.session_state.mapping_file,
            placeholder=f"Select or paste mapping workbook path (hint: {SUGGESTED_MAPPING_FILE})",
            key="expander_mapping_input",
        )
        if mp_in != st.session_state.mapping_file:
            st.session_state.mapping_file = mp_in
    with mp2:
        st.write("")
        st.write("")
        if st.button("📄 Browse Mapping", key="expander_mapping_browse", use_container_width=True):
            hint_dir = os.path.dirname(st.session_state.mapping_file or SUGGESTED_MAPPING_FILE)
            chosen_m = browse_for_mapping_file(hint_dir)
            if chosen_m:
                st.session_state.mapping_file = chosen_m
                st.rerun()

    _rcfg = get_duckdb_resource_config()
    st.caption(
        f"🦆 **DuckDB Host Allocation (Rule #14.12):** "
        f"`{_rcfg['threads']}` threads (of {_rcfg['host_cpu_cores']} cores) • "
        f"`memory_limit={_rcfg['memory_limit']}` (host {_rcfg['host_avail_ram_gb']}/{_rcfg['host_total_ram_gb']} GiB) • "
        f"`max_temp={_rcfg['max_temp_directory_size']}` • `temp={_rcfg['temp_directory']}`"
    )

    sc1, sc2, sc3, sc4 = st.columns([3.0, 1.4, 1.1, 1.5])
    cached_list = list_cached_parquets(DEFAULT_CACHE_DIR)
    with sc1:
        if cached_list:
            cache_labels = {"": "— Select a cached dataset —"}
            for c in cached_list:
                cache_labels[c["parquet_path"]] = f"{c.get('billing_month_label', os.path.basename(c['parquet_path']))} ({format_in(c.get('row_count', 0))} rows, {c.get('parquet_size_mb', 0)} MB)"
            paths = list(cache_labels.keys())
            cur_idx = paths.index(st.session_state.active_parquet) if st.session_state.active_parquet in paths else 0
            chosen_p = st.selectbox("Switch Cached Parquet Dataset:", paths, index=cur_idx, format_func=lambda p: cache_labels[p])
            if chosen_p and chosen_p != st.session_state.active_parquet:
                st.session_state.active_parquet = chosen_p
                st.session_state.active_meta = next(c for c in cached_list if c["parquet_path"] == chosen_p)
                st.session_state.user_choices = {}
                st.rerun()
        else:
            st.caption("No Parquet caches built yet.")
    with sc2:
        ov_month = st.selectbox(
            "Master Month Override",
            options=[""] + [f"{i:02d}" for i in range(1, 13)],
            format_func=lambda m: "Auto" if not m else f"{m} - {MONTH_NAMES[m]}",
            key="ov_month_widget",
        )
    with sc3:
        ov_year = st.text_input("Year Override", placeholder="Auto", key="ov_year_widget")
    with sc4:
        ca_rate = st.number_input("CA Ceiling (₹/kW/Mo)", min_value=100.0, value=float(DEFAULT_RATE_PER_KW), step=1000.0)

    if os.path.exists(BOOTSTRAP_DOSSIER):
        if st.button("⚡ Fast Bootstrap Parquet from Existing ALL_UP_matching.csv.gz", use_container_width=False):
            m_path = st.session_state.mapping_file.strip().strip('"').strip("'")
            if not (m_path and os.path.isfile(m_path) and m_path.lower().endswith((".xlsx", ".xls"))):
                st.error("⚠️ Please select a valid Division Code Mapping Excel file (.xlsx/.xls) above first (Rule #15).")
            else:
                pbar = st.progress(0.0)
                msg = st.empty()
                pq, m_out = build_parquet_from_dossier_csv(
                    BOOTSTRAP_DOSSIER,
                    cache_dir=DEFAULT_CACHE_DIR,
                    mapping_path=m_path,
                    master_month=ov_month,
                    master_year=ov_year,
                    rate_per_kw=ca_rate,
                    force_refresh=True,
                    progress_callback=lambda f, t: (pbar.progress(f), msg.caption(t)),
                )
                pbar.empty()
                msg.empty()
                st.session_state.active_parquet = pq
                st.session_state.active_meta = m_out
                st.session_state.user_choices = {}
                st.cache_data.clear()
                st.success(f"Parquet built: {format_in(m_out['row_count'])} rows in {m_out['build_seconds']}s.")
                st.rerun()

if btn_load or btn_refresh:
    src_dir = st.session_state.folder_path.strip().strip('"').strip("'")
    m_path = st.session_state.mapping_file.strip().strip('"').strip("'")
    if not os.path.isdir(src_dir):
        st.error(f"Folder not found: `{src_dir}`. Please select a valid Master Data folder (Rule #15).")
    elif not (m_path and os.path.isfile(m_path) and m_path.lower().endswith((".xlsx", ".xls"))):
        st.error("⚠️ Please select a valid **Division Code Mapping Excel file (.xlsx/.xls)** in the expander above before extracting (Rule #15).")
    else:
        pbar = st.progress(0.0)
        msg = st.empty()
        try:
            pq, m_out = build_parquet_from_master_dir(
                src_dir,
                cache_dir=DEFAULT_CACHE_DIR,
                mapping_path=m_path,
                master_month=ov_month,
                master_year=ov_year,
                rate_per_kw=ca_rate,
                force_refresh=btn_refresh,
                progress_callback=lambda f, t: (pbar.progress(f), msg.caption(t)),
            )
            st.session_state.active_parquet = pq
            st.session_state.active_meta = m_out
            st.session_state.user_choices = {}
            st.cache_data.clear()
            st.toast(f"Loaded {format_in(m_out['row_count'])} records in {m_out['build_seconds']}s!", icon="⚡")
            st.rerun()
        except Exception as e:
            st.error(f"Extraction failed: {e}")
        finally:
            pbar.empty()
            msg.empty()

# Require explicit Master Data selection before loading dashboard analytics
active_parquet = st.session_state.active_parquet
if not active_parquet or not os.path.exists(active_parquet):
    st.info("👆 **Please select your Master Data source** to begin analysis (no dataset or mapping file is auto-imported on startup — Rule #15).")
    sel_c1, sel_c2 = st.columns(2)
    with sel_c1:
        st.markdown("##### 📂 Option 1: Select Master Data Folder & Mapping File")
        st.caption("Select both the raw Master Data folder (`.csv.gz` registers) and the Division Code Mapping workbook (`.xlsx/.xls`), then click **🚀 Load / Extract**.")
        wc_b1, wc_b2 = st.columns(2)
        with wc_b1:
            if st.button("📂 Browse Master Data Folder", key="welcome_browse_btn", use_container_width=True):
                chosen_w = browse_for_folder(st.session_state.folder_path)
                if chosen_w:
                    st.session_state.folder_path = chosen_w
                    st.rerun()
        with wc_b2:
            if st.button("📄 Browse Mapping Excel", key="welcome_mapping_btn", use_container_width=True):
                hint_dir = os.path.dirname(st.session_state.mapping_file or SUGGESTED_MAPPING_FILE)
                chosen_m = browse_for_mapping_file(hint_dir)
                if chosen_m:
                    st.session_state.mapping_file = chosen_m
                    st.rerun()
        st.caption(
            f"**Folder:** `{st.session_state.folder_path or 'Not selected'}`  \n"
            f"**Mapping:** `{st.session_state.mapping_file or 'Not selected'}`"
        )
    with sel_c2:
        st.markdown("##### ⚡ Option 2: Open an Existing DuckDB Parquet Cache")
        welcome_caches = list_cached_parquets(DEFAULT_CACHE_DIR)
        if welcome_caches:
            wc_labels = {
                c["parquet_path"]: f"{c.get('billing_month_label', os.path.basename(c['parquet_path']))} ({format_in(c.get('row_count', 0))} rows, {c.get('parquet_size_mb', 0)} MB)"
                for c in welcome_caches
            }
            wc_paths = list(wc_labels.keys())
            picked_wc = st.selectbox(
                "Available Cached Datasets:",
                options=wc_paths,
                format_func=lambda p: wc_labels[p],
                key="welcome_cache_select",
            )
            if st.button("⚡ Open Selected Master Dataset", key="welcome_open_cache_btn", type="primary", use_container_width=True):
                st.session_state.active_parquet = picked_wc
                st.session_state.active_meta = next(c for c in welcome_caches if c["parquet_path"] == picked_wc)
                st.session_state.user_choices = {}
                st.rerun()
        else:
            st.caption("No cached Parquet datasets found yet in `data_cache/`.")
    if os.path.exists(BOOTSTRAP_DOSSIER):
        st.markdown("---")
        st.markdown("##### 🚀 Option 3: Bootstrap from Existing Consolidated Dossier")
        if st.button("⚡ Build Parquet Cache from Existing ALL_UP_matching.csv.gz", key="welcome_bootstrap_btn"):
            m_path = st.session_state.mapping_file.strip().strip('"').strip("'")
            if not (m_path and os.path.isfile(m_path) and m_path.lower().endswith((".xlsx", ".xls"))):
                st.error("⚠️ Please select a valid Division Code Mapping Excel file (.xlsx/.xls) in Option 1 first (Rule #15).")
            else:
                pbar = st.progress(0.0)
                msg = st.empty()
                pq, m_out = build_parquet_from_dossier_csv(
                    BOOTSTRAP_DOSSIER,
                    cache_dir=DEFAULT_CACHE_DIR,
                    mapping_path=m_path,
                    force_refresh=True,
                    progress_callback=lambda f, t: (pbar.progress(f), msg.caption(t)),
                )
                pbar.empty()
                msg.empty()
                st.session_state.active_parquet = pq
                st.session_state.active_meta = m_out
                st.rerun()
    st.stop()

pq_mtime = os.path.getmtime(active_parquet)
master_domains = cached_domains(active_parquet, pq_mtime)
export_state = get_duckdb_export_server()

# ----------------- EXCEL AUTOFILTER POPOVER ENGINE (RULE #7) -----------------
def _init_choices(col_key: str, all_opts: List[str]):
    store = st.session_state.user_choices
    if col_key not in store:
        store[col_key] = {opt: True for opt in all_opts}
    else:
        existing = store[col_key]
        store[col_key] = {opt: existing.get(opt, True) for opt in all_opts}
    return store[col_key]


for dim in FILTER_DIMENSIONS:
    _init_choices(dim["col"], master_domains.get(dim["col"], []))


def _on_chk_toggle(col_key: str, opt: str, is_search: bool, avail: List[str], matches: List[str]):
    wkey = f"af_{col_key}_chk_{opt}"
    val = bool(st.session_state.get(wkey, False))
    cdict = st.session_state.user_choices[col_key]
    add_merge = st.session_state.get(f"af_{col_key}_add_merge", False)
    committed = st.session_state.committed_bases.get(col_key, set())
    if is_search:
        sel_search = {o for o in matches if (st.session_state.get(f"af_{col_key}_chk_{o}", False) if o != opt else val)}
        for o in avail:
            cdict[o] = (o in committed or o in sel_search) if add_merge else (o in sel_search)
        st.session_state[f"af_{col_key}_all_results"] = (len(sel_search) == len(matches) and len(matches) > 0)
    else:
        cdict[opt] = val


def _on_select_all(col_key: str, avail: List[str]):
    new_val = bool(st.session_state.get(f"af_{col_key}_select_all", True))
    cdict = st.session_state.user_choices[col_key]
    for o in avail:
        cdict[o] = new_val
        st.session_state[f"af_{col_key}_chk_{o}"] = new_val


def _on_toggle_add_merge(col_key: str, matches: List[str], avail: List[str]):
    add_merge = bool(st.session_state.get(f"af_{col_key}_add_merge", False))
    cdict = st.session_state.user_choices[col_key]
    committed = st.session_state.committed_bases.get(col_key, set())
    chk_all = bool(st.session_state.get(f"af_{col_key}_all_results", False))
    sel_search = set(matches) if chk_all else {o for o in matches if st.session_state.get(f"af_{col_key}_chk_{o}", False)}
    for o in avail:
        cdict[o] = (o in committed or o in sel_search) if add_merge else (o in sel_search)


def _on_toggle_search_all(col_key: str, matches: List[str], avail: List[str]):
    new_val = bool(st.session_state.get(f"af_{col_key}_all_results", False))
    add_merge = bool(st.session_state.get(f"af_{col_key}_add_merge", False))
    cdict = st.session_state.user_choices[col_key]
    committed = st.session_state.committed_bases.get(col_key, set())
    for o in matches:
        st.session_state[f"af_{col_key}_chk_{o}"] = new_val
    for o in avail:
        if new_val:
            cdict[o] = (o in committed or o in matches) if add_merge else (o in matches)
        else:
            cdict[o] = (o in committed and o not in matches) if add_merge else False


def render_autofilter(label: str, col_key: str, avail: List[str]) -> List[str]:
    cdict = st.session_state.user_choices[col_key]
    if col_key not in st.session_state.committed_bases:
        st.session_state.committed_bases[col_key] = {o for o in avail if cdict.get(o, True)}

    cur_search = st.session_state.get(f"af_{col_key}_search", "").strip()
    last_search = st.session_state.last_searches.get(col_key, "")
    if cur_search and cur_search != last_search:
        st.session_state.committed_bases[col_key] = {o for o in avail if cdict.get(o, True)}
        for o in avail:
            if cur_search.lower() in o.lower():
                st.session_state[f"af_{col_key}_chk_{o}"] = False
        st.session_state[f"af_{col_key}_all_results"] = False
        st.session_state[f"af_{col_key}_add_merge"] = False
        st.session_state.last_searches[col_key] = cur_search
    elif not cur_search and last_search:
        st.session_state.committed_bases[col_key] = {o for o in avail if cdict.get(o, True)}
        st.session_state.last_searches[col_key] = ""

    active_sel = [o for o in avail if cdict.get(o, True)]
    total, n_sel = len(avail), len(active_sel)
    if total == 0:
        badge = "0 Avail"
    elif n_sel == total:
        badge = f"All ({total})"
    elif n_sel == 0:
        badge = "None"
    elif n_sel == 1:
        badge = active_sel[0][:14] + ("..." if len(active_sel[0]) > 14 else "")
    else:
        badge = f"{n_sel}/{total}"

    with st.popover(f"{label}: {badge}", use_container_width=True):
        st.markdown(f"**{label}**")
        if total > 0:
            sq = st.text_input("Search", key=f"af_{col_key}_search", placeholder="🔍 Search...", label_visibility="collapsed").strip()
            matches = [o for o in avail if sq.lower() in o.lower()] if sq else avail
            if sq:
                st.session_state.setdefault(f"af_{col_key}_all_results", False)
                st.checkbox(
                    f"(Select All Search Results) ({len(matches)})",
                    key=f"af_{col_key}_all_results",
                    on_change=_on_toggle_search_all,
                    args=(col_key, matches, avail),
                )
                st.session_state.setdefault(f"af_{col_key}_add_merge", False)
                st.checkbox(
                    "Add current selection to filter",
                    key=f"af_{col_key}_add_merge",
                    on_change=_on_toggle_add_merge,
                    args=(col_key, matches, avail),
                )
            else:
                st.session_state[f"af_{col_key}_select_all"] = (n_sel == total)
                st.checkbox(
                    f"(Select All) ({total})",
                    key=f"af_{col_key}_select_all",
                    on_change=_on_select_all,
                    args=(col_key, avail),
                )
            st.markdown("<hr style='margin:4px 0 6px 0;border:none;border-top:1px solid #cbd5e1;'/>", unsafe_allow_html=True)
            h_px = 210 if len(matches) > 6 else min(190, max(76, len(matches) * 34))
            with st.container(height=h_px):
                if sq and not matches:
                    st.caption(f"No results matching '{sq}'.")
                for o in matches:
                    wkey = f"af_{col_key}_chk_{o}"
                    st.session_state[wkey] = st.session_state.get(wkey, False) if sq else cdict.get(o, True)
                    st.checkbox(
                        o,
                        key=wkey,
                        on_change=_on_chk_toggle,
                        args=(col_key, o, bool(sq), avail, matches),
                    )
        else:
            st.caption("No options in current scope.")
    return active_sel


# ----------------- BUILD NARROWED FILTER DICT & OMNIDIRECTIONAL OPTIONS -----------------
t_q0 = time.time()
raw_narrowed: Dict[str, List[str]] = {}
for dim in FILTER_DIMENSIONS:
    ck = dim["col"]
    dom = master_domains.get(ck, [])
    cdict = st.session_state.user_choices.get(ck, {})
    sel = [o for o in dom if cdict.get(o, True)]
    if len(sel) < len(dom):
        raw_narrowed[ck] = sel

avail_map = cached_omnidirectional(active_parquet, pq_mtime, json.dumps(raw_narrowed, sort_keys=True), master_domains)

# ----------------- RENDER ALL 24 FILTERS (3 CLEAN BANDS) -----------------
hdr_c, rst_c = st.columns([5.2, 1.3])
with hdr_c:
    render_html("<div class='filter-band-header'>🏛️ Band 1: Administrative Hierarchy (Omnidirectional Filters 1 to 4)</div>")
with rst_c:
    if st.button("🔄 Reset All 24 Filters", use_container_width=True):
        st.session_state.user_choices = {}
        st.session_state.committed_bases = {}
        st.session_state.last_searches = {}
        st.session_state.drilldown_cohort = "all"
        for k in list(st.session_state.keys()):
            if k.startswith("af_"):
                del st.session_state[k]
        st.rerun()

band1 = [d for d in FILTER_DIMENSIONS if d["band"] == 1]
band2 = [d for d in FILTER_DIMENSIONS if d["band"] == 2]
band3 = [d for d in FILTER_DIMENSIONS if d["band"] == 3]

active_filters: Dict[str, List[str]] = {}
def _collect(dim_obj, cols_obj, idx):
    with cols_obj[idx]:
        ck = dim_obj["col"]
        sel = render_autofilter(dim_obj["label"], ck, avail_map.get(ck, []))
        dom = master_domains.get(ck, [])
        if len(sel) < len(dom):
            active_filters[ck] = sel

b1_cols = st.columns(4)
for i, d in enumerate(band1):
    _collect(d, b1_cols, i)

render_html("<div class='filter-band-header'>⚡ Band 2: Operational, Billing & Rule Flags (Filters 5 to 12)</div>")
b2_cols = st.columns(4)
for i, d in enumerate(band2[:4]):
    _collect(d, b2_cols, i)
b2_cols2 = st.columns(4)
for i, d in enumerate(band2[4:]):
    _collect(d, b2_cols2, i)

render_html("<div class='filter-band-header'>📟 Band 3: Metering, Reading & Connection Profile (Filters 13 to 24)</div>")
b3_cols1 = st.columns(6)
for i, d in enumerate(band3[:6]):
    _collect(d, b3_cols1, i)
b3_cols2 = st.columns(6)
for i, d in enumerate(band3[6:]):
    _collect(d, b3_cols2, i)

filters_json = json.dumps(active_filters, sort_keys=True)

# ----------------- KPI SUMMARY & REAL-TIME TELEMETRY BAR -----------------
kpi = cached_kpi(active_parquet, pq_mtime, filters_json)
query_ms = (time.time() - t_q0) * 1000.0
total_loaded = int(meta.get("row_count") or kpi["total_rows"])
scope_pct = (kpi["total_rows"] / total_loaded * 100.0) if total_loaded > 0 else 0.0
is_filtered = len(active_filters) > 0
pill_color = "#F59E0B" if is_filtered else "#10B981"
pill_label = f"🟡 {len(active_filters)} FILTER(S) ACTIVE" if is_filtered else "🟢 ALL 24 FILTERS FULL SCOPE"
active_filter_text = " | ".join(
    f"{k} ({len(v)} sel)" for k, v in active_filters.items()
) if is_filtered else "No Active Restrictions — All Qualifying Consumers in Scope"

render_html(f"""
<div style="background:linear-gradient(90deg,#0F172A 0%,#1E293B 100%);border:1px solid #334155;border-radius:10px;padding:10px 16px;margin:10px 0 12px 0;">
    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:5px;">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <span style="background:{pill_color}22;color:{pill_color};border:1px solid {pill_color};font-size:0.74rem;font-weight:700;padding:2px 9px;border-radius:9999px;">{pill_label}</span>
            <span style="font-size:0.84rem;color:#94A3B8;">Scope:</span>
            <span style="font-size:0.86rem;font-weight:700;color:#F8FAFC;">{format_in(kpi['total_consumers'])} distinct / {format_in(total_loaded)} loaded</span>
            <span style="font-size:0.80rem;color:#38BDF8;font-weight:700;">({scope_pct:.1f}%)</span>
        </div>
        <div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap;font-size:0.80rem;">
            <span style="color:#94A3B8;">⚡ Billing: <b style="color:#10B981;">{kpi['billing_ratio']:.1f}%</b></span>
            <span style="color:#94A3B8;">💰 Assessment: <b style="color:#38BDF8;">{format_currency_dual(kpi['current_assessment'])}</b></span>
            <span style="color:#94A3B8;">💳 Realization: <b style="color:#10B981;">{format_currency_dual(kpi['payment_amount'])}</b></span>
            <span style="background:#334155;color:#E2E8F0;font-size:0.72rem;padding:2px 7px;border-radius:4px;">⚡ {query_ms:.0f} ms (DuckDB)</span>
        </div>
    </div>
    <div style="font-size:0.76rem;color:#94A3B8;border-top:1px solid #33415566;padding-top:5px;">
        <b>🎯 Active Filters:</b> <span style="color:{'#FDE047' if is_filtered else '#CBD5E1'};">{html.escape(active_filter_text)}</span>
        &nbsp;•&nbsp;<span style="color:#10B981;font-weight:600;">✓ Rule #6 Strict 1:1 Parity Hyperlinks Active</span>
    </div>
</div>
""")

# Register KPI streaming download links (all 1:1 parity!)
scope_stem = "FILTERED" if is_filtered else "ALL_UP"
kpi_url_all, _ = make_download_url(export_state, active_parquet, active_filters, "all", kpi["total_rows"], scope_stem)
kpi_url_billed, _ = make_download_url(export_state, active_parquet, active_filters, "billed", kpi["billed_consumers"], scope_stem)
kpi_url_unbilled, _ = make_download_url(export_state, active_parquet, active_filters, "unbilled", kpi["unbilled_consumers"], scope_stem)
kpi_url_paid, _ = make_download_url(export_state, active_parquet, active_filters, "paid", kpi["payment_count"], scope_stem)
kpi_url_ca, _ = make_download_url(export_state, active_parquet, active_filters, "ca", kpi["ca_consumers"], scope_stem)
kpi_url_out, _ = make_download_url(export_state, active_parquet, active_filters, "outstanding", kpi["outstanding_consumers"], scope_stem)

curr_cohort = st.session_state.drilldown_cohort

render_html(f"""
<div class="kpi-grid">
    <div class="kpi-item {'active-drill' if curr_cohort == 'all' else ''}">
        <div class="kpi-header-label">1. Total Consumers (DISCOM + ACCT_ID)</div>
        <div class="kpi-primary-val"><a href="{kpi_url_all}" title="Download exact {format_in(kpi['total_rows'])} rows">{format_in(kpi['total_consumers'])}</a></div>
        <div class="kpi-secondary-info">Rows in Scope: <b>{format_in(kpi['total_rows'])}</b></div>
    </div>
    <div class="kpi-item {'active-drill' if curr_cohort == 'billed' else ''}">
        <div class="kpi-header-label">2. Billed Consumers</div>
        <div class="kpi-primary-val" style="color:#10B981;"><a href="{kpi_url_billed}">{format_in(kpi['billed_consumers'])}</a></div>
        <div class="kpi-secondary-info">Billing Ratio: <b>{kpi['billing_ratio']:.1f}%</b></div>
    </div>
    <div class="kpi-item {'active-drill' if curr_cohort == 'unbilled' else ''}">
        <div class="kpi-header-label">3. Unbilled Consumers</div>
        <div class="kpi-primary-val" style="color:#F59E0B;"><a href="{kpi_url_unbilled}">{format_in(kpi['unbilled_consumers'])}</a></div>
        <div class="kpi-secondary-info">Unbilled Ratio: <b>{max(0.0, 100.0 - kpi['billing_ratio']):.1f}%</b></div>
    </div>
    <div class="kpi-item">
        <div class="kpi-header-label">4. Sold Units (Consumption)</div>
        <div class="kpi-primary-val"><a href="{kpi_url_all}">{format_in(kpi['sold_units_mu'], 2)} <span style="font-size:0.95rem;color:#94A3B8;">MU</span></a></div>
        <div class="kpi-secondary-info">{format_in(kpi['sold_units_kwh'], 0)} kWh</div>
    </div>
</div>
<div class="kpi-grid">
    <div class="kpi-item {'active-drill' if curr_cohort == 'ca' else ''}">
        <div class="kpi-header-label">5. Current Assessment (CA)</div>
        <div class="kpi-primary-val"><a href="{kpi_url_ca}">{format_currency_dual(kpi['current_assessment'])}</a></div>
        <div class="kpi-secondary-info">CA Accounts: <a href="{kpi_url_ca}"><b>{format_in(kpi['ca_consumers'])}</b></a></div>
    </div>
    <div class="kpi-item">
        <div class="kpi-header-label">6. CA Excl. Subsidy (CA_EX_SUBS)</div>
        <div class="kpi-primary-val" style="color:#60A5FA;"><a href="{kpi_url_ca}">{format_currency_dual(kpi['ca_ex_subs'])}</a></div>
        <div class="kpi-secondary-info">Excluding government subsidy</div>
    </div>
    <div class="kpi-item {'active-drill' if curr_cohort == 'paid' else ''}">
        <div class="kpi-header-label">7. Total Payment Realization</div>
        <div class="kpi-primary-val" style="color:#10B981;"><a href="{kpi_url_paid}">{format_currency_dual(kpi['payment_amount'])}</a></div>
        <div class="kpi-secondary-info">Paying Consumers: <a href="{kpi_url_paid}"><b>{format_in(kpi['payment_count'])}</b></a></div>
    </div>
    <div class="kpi-item {'active-drill' if curr_cohort == 'outstanding' else ''}">
        <div class="kpi-header-label">8. Total Outstanding Balance</div>
        <div class="kpi-primary-val" style="color:#F87171;"><a href="{kpi_url_out}">{format_currency_dual(kpi['total_outstanding'])}</a></div>
        <div class="kpi-secondary-info">Accounts &gt; 0: <a href="{kpi_url_out}"><b>{format_in(kpi['outstanding_consumers'])}</b></a></div>
    </div>
</div>
""")

# Quick Cohort Drilldown Buttons (sync consumer table below)
dc1, dc2, dc3, dc4, dc5, dc6 = st.columns(6)
for col_obj, label_txt, coh_key in [
    (dc1, "🔎 View All Cohort", "all"),
    (dc2, "🔎 Billed Cohort", "billed"),
    (dc3, "🔎 Unbilled Cohort", "unbilled"),
    (dc4, "🔎 Paying Cohort", "paid"),
    (dc5, "🔎 CA Accounts", "ca"),
    (dc6, "🔎 Outstanding Dues", "outstanding"),
]:
    with col_obj:
        if st.button(label_txt, key=f"btn_cohort_{coh_key}", use_container_width=True, type="primary" if curr_cohort == coh_key else "secondary"):
            st.session_state.drilldown_cohort = coh_key
            st.rerun()

# ----------------- ADMINISTRATIVE HIERARCHY SUMMARY TABLE (EVERY VALUE HYPERLINKED!) -----------------
st.markdown("---")
admin_level_map = {
    "🏛️ DISCOM": "DISCOM",
    "🏢 Zone": "ZONE_NAME",
    "🏬 Circle": "CIRCLE_NAME",
    "⚡ Division": "DIVISION_NAME",
}
if len(active_filters.get("DIVISION_NAME", [])) == 1 or len(active_filters.get("CIRCLE_NAME", [])) == 1:
    def_lvl_idx = 3
elif len(active_filters.get("ZONE_NAME", [])) == 1:
    def_lvl_idx = 2
elif len(active_filters.get("DISCOM", [])) == 1:
    def_lvl_idx = 1
else:
    def_lvl_idx = 0

ah1, ah2, ah3 = st.columns([4.2, 1.5, 1.5])
with ah1:
    sel_lvl_label = st.radio(
        "📊 Summarize Active Scope Down to Administrative Level:",
        options=list(admin_level_map.keys()),
        index=def_lvl_idx,
        horizontal=True,
    )
    include_subtotals = st.checkbox(
        "Include Hierarchical Subtotals (Circle, Zone & DISCOM) + Grand Total",
        value=True,
    )

admin_grp_col = admin_level_map[sel_lvl_label]
admin_df = cached_admin_summary(active_parquet, pq_mtime, filters_json, admin_grp_col, include_subtotals)

with ah2:
    if not admin_df.empty:
        xlsx_sum = generate_excel_export(admin_df, sheet_title=f"{admin_grp_col}_Summary")
        st.download_button(
            "📥 Summary (.xlsx)",
            data=xlsx_sum,
            file_name=f"MRI_Summary_{admin_grp_col}_{meta.get('billing_period_code', 'period')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
with ah3:
    if not admin_df.empty:
        clean_csv = admin_df[[c for c in admin_df.columns if not c.startswith("_")]].to_csv(index=False).encode("utf-8")
        st.download_button(
            "📥 Summary (.csv)",
            data=clean_csv,
            file_name=f"MRI_Summary_{admin_grp_col}_{meta.get('billing_period_code', 'period')}.csv",
            mime="text/csv",
            use_container_width=True,
        )

if not admin_df.empty:
    st.caption("Click **any** value in the table below (including Subtotals & Grand Total) to stream-download the exact 1:1 matching consumer list via DuckDB.")
    hier_cols = [c for c in ["DISCOM", "ZONE_NAME", "CIRCLE_NAME", "DIV_CODE", "DIVISION_NAME"] if c in admin_df.columns]
    thead_html = "".join(f"<th>{html.escape(c)}</th>" for c in hier_cols) + """
        <th class="num">Total Consumers</th>
        <th class="num">Billed Consumers</th>
        <th class="num">Unbilled Consumers</th>
        <th class="num">Billing %</th>
        <th class="num">Sold Units (MU)</th>
        <th class="num">Assessment (₹ Cr)</th>
        <th class="num">CA Excl. Subsidy (₹ Cr)</th>
        <th class="num">Paying Consumers</th>
        <th class="num">Realization (₹ Cr)</th>
        <th class="num">Outstanding Dues (₹ Cr)</th>
        <th style="text-align:center;">Download</th>
    """
    body_rows = []
    for rec in admin_df.to_dict(orient="records"):
        rtype = rec.get("_row_type", "detail")
        row_cls = "grand-total-row" if rtype == "grand_total" else ("subtotal-row" if rtype == "subtotal" else "")
        ov = json.loads(rec.get("_scope_json", "{}"))
        stem = "_".join(str(v[0]) for v in ov.values()) if ov else ("FILTERED" if is_filtered else "ALL_UP")

        tot_c = int(rec["Total Consumers"])
        bil_c = int(rec["Billed Consumers"])
        unb_c = int(rec["Unbilled Consumers"])
        pay_c = int(rec["Paying Consumers"])
        ca_c = int(rec["_ca_cnt"])
        out_c = int(rec["_out_cnt"])

        u_all, _ = make_download_url(export_state, active_parquet, active_filters, "all", tot_c, stem, overrides=ov)
        u_bil, _ = make_download_url(export_state, active_parquet, active_filters, "billed", bil_c, stem, overrides=ov)
        u_unb, _ = make_download_url(export_state, active_parquet, active_filters, "unbilled", unb_c, stem, overrides=ov)
        u_pay, _ = make_download_url(export_state, active_parquet, active_filters, "paid", pay_c, stem, overrides=ov)
        u_ca, _ = make_download_url(export_state, active_parquet, active_filters, "ca", ca_c, stem, overrides=ov)
        u_out, _ = make_download_url(export_state, active_parquet, active_filters, "outstanding", out_c, stem, overrides=ov)

        h_cells = "".join(
            f"<td>{cell_link(html.escape(str(rec[c])), u_all, rtype)}</td>"
            for c in hier_cols
        )
        btn_cls = "action-btn action-btn-gt" if rtype == "grand_total" else "action-btn"
        body_rows.append(f"""
        <tr class="{row_cls}">
            {h_cells}
            <td class="num">{cell_link(format_in(tot_c), u_all, rtype, True)}</td>
            <td class="num">{cell_link(format_in(bil_c), u_bil, rtype, True, style='color:#047857 !important;' if rtype == 'detail' else '')}</td>
            <td class="num">{cell_link(format_in(unb_c), u_unb, rtype, True, style='color:#b45309 !important;' if rtype == 'detail' else '')}</td>
            <td class="num">{cell_link(f"{rec['Billing %']:.1f}%", u_bil, rtype, True)}</td>
            <td class="num">{cell_link(format_in(rec['Sold Units (MU)'], 2), u_all, rtype, True)}</td>
            <td class="num">{cell_link(f"₹ {format_in(rec['Assessment (₹ Cr)'], 2)} Cr", u_ca, rtype, True, style='color:#0284c7 !important;' if rtype == 'detail' else '')}</td>
            <td class="num">{cell_link(f"₹ {format_in(rec['CA Excl. Subsidy (₹ Cr)'], 2)} Cr", u_ca, rtype, True)}</td>
            <td class="num">{cell_link(format_in(pay_c), u_pay, rtype, True)}</td>
            <td class="num">{cell_link(f"₹ {format_in(rec['Realization (₹ Cr)'], 2)} Cr", u_pay, rtype, True, style='color:#059669 !important;' if rtype == 'detail' else '')}</td>
            <td class="num">{cell_link(f"₹ {format_in(rec['Outstanding Dues (₹ Cr)'], 2)} Cr", u_out, rtype, True, style='color:#dc2626 !important;' if rtype == 'detail' else '')}</td>
            <td style="text-align:center;"><a class="{btn_cls}" href="{u_all}">⬇️ {format_in(tot_c)} Accts</a></td>
        </tr>
        """)
    render_html(f"""
    <div class="table-container">
        <table class="custom-table">
            <thead><tr>{thead_html}</tr></thead>
            <tbody>{"".join(body_rows)}</tbody>
        </table>
    </div>
    """)

# ----------------- VISUALIZATIONS & BREAKDOWN TABS -----------------
st.markdown("---")
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "📑 Billing Performance",
    "⚡ Energy Consumption Analysis",
    "💰 Revenue & Realization Assessment",
    "📟 Smart Metering & Open Access",
    "🔄 Breakdown Tables (1:1 Links)",
])

with tab1:
    vc1, vc2 = st.columns([1, 1.7])
    with vc1:
        fig_donut = go.Figure(data=[go.Pie(
            labels=["Billed Consumers", "Unbilled Consumers"],
            values=[kpi["billed_consumers"], kpi["unbilled_consumers"]],
            hole=0.55,
            marker=dict(colors=["#10B981", "#F59E0B"]),
            textinfo="label+percent",
        )])
        fig_donut.update_layout(title="<b>Billed vs Unbilled Consumers</b>", height=320, margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig_donut, use_container_width=True)
    with vc2:
        df_b = cached_chart(active_parquet, pq_mtime, filters_json, "billed_by_discom")
        if not df_b.empty:
            fig_b = px.bar(
                df_b, x="DISCOM", y="Consumers", color="BILLED_FLAG", barmode="group",
                title="<b>Billed vs Unbilled by DISCOM</b>",
                color_discrete_map={"Billed": "#10B981", "Unbilled": "#F59E0B"},
                text_auto=True,
            )
            fig_b.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_b, use_container_width=True)

with tab2:
    vc1, vc2 = st.columns(2)
    with vc1:
        df_ed = cached_chart(active_parquet, pq_mtime, filters_json, "energy_by_discom")
        if not df_ed.empty:
            fig_ed = px.bar(df_ed, x="DISCOM", y="MU", color="DISCOM", title="<b>Sold Units (MU) by DISCOM</b>", text_auto=".2f")
            fig_ed.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10), showlegend=False)
            st.plotly_chart(fig_ed, use_container_width=True)
    with vc2:
        df_el = cached_chart(active_parquet, pq_mtime, filters_json, "energy_by_load")
        if not df_el.empty:
            fig_el = px.bar(df_el, x="LOAD_RANGE", y="MU", color="LOAD_RANGE", title="<b>Sold Units (MU) by Load Range</b>", text_auto=".2f")
            fig_el.update_layout(height=320, margin=dict(l=10, r=10, t=40, b=10), showlegend=False)
            st.plotly_chart(fig_el, use_container_width=True)

with tab3:
    vc1, vc2 = st.columns(2)
    df_rev = cached_chart(active_parquet, pq_mtime, filters_json, "revenue_by_discom")
    with vc1:
        if not df_rev.empty:
            m_df = df_rev.melt(id_vars="DISCOM", value_vars=["Assessment (₹ Cr)", "CA Excl. Subsidy (₹ Cr)", "Realization (₹ Cr)"], var_name="Metric", value_name="Cr")
            fig_r = px.bar(
                m_df, x="DISCOM", y="Cr", color="Metric", barmode="group",
                title="<b>Assessment vs CA Excl. Subsidy vs Realization (₹ Cr)</b>",
                color_discrete_map={"Assessment (₹ Cr)": "#38BDF8", "CA Excl. Subsidy (₹ Cr)": "#6366F1", "Realization (₹ Cr)": "#10B981"},
                text_auto=".2f",
            )
            fig_r.update_layout(height=330, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_r, use_container_width=True)
    with vc2:
        if not df_rev.empty:
            fig_o = px.bar(df_rev, x="DISCOM", y="Outstanding (₹ Cr)", color="DISCOM", title="<b>Total Outstanding Dues by DISCOM (₹ Cr)</b>", text_auto=".2f")
            fig_o.update_layout(height=330, margin=dict(l=10, r=10, t=40, b=10), showlegend=False)
            st.plotly_chart(fig_o, use_container_width=True)

with tab4:
    vc1, vc2, vc3 = st.columns(3)
    with vc1:
        df_sm = cached_chart(active_parquet, pq_mtime, filters_json, "smart_meter_dist")
        if not df_sm.empty:
            fig_sm = px.pie(df_sm, names="Flag", values="Consumers", hole=0.5, title="<b>Smart Meter Distribution</b>", color="Flag", color_discrete_map={"YES": "#06B6D4", "NO": "#64748B"})
            fig_sm.update_layout(height=310, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_sm, use_container_width=True)
    with vc2:
        df_oa = cached_chart(active_parquet, pq_mtime, filters_json, "oa_dist")
        if not df_oa.empty:
            fig_oa = px.pie(df_oa, names="Flag", values="Consumers", hole=0.5, title="<b>Open Access Config Distribution</b>", color="Flag", color_discrete_map={"YES": "#8B5CF6", "NO": "#94A3B8"})
            fig_oa.update_layout(height=310, margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(fig_oa, use_container_width=True)
    with vc3:
        df_cyc = cached_chart(active_parquet, pq_mtime, filters_json, "bill_cyc_dist")
        if not df_cyc.empty:
            fig_cy = px.bar(df_cyc, x="Cycle", y="Consumers", color="Cycle", title="<b>Top Billing Cycles (BILL_CYC_CD)</b>", text_auto=True)
            fig_cy.update_layout(height=310, margin=dict(l=10, r=10, t=40, b=10), showlegend=False)
            st.plotly_chart(fig_cy, use_container_width=True)

with tab5:
    def _render_breakdown_table(dim_col: str, title: str, limit: int = 30, max_h: int = 320):
        st.markdown(f"**{title}**")
        bdf = cached_breakdown(active_parquet, pq_mtime, filters_json, dim_col, limit=limit)
        if bdf.empty:
            st.caption("No data for current filter scope.")
            return
        rows_h = []
        for rec in bdf.to_dict(orient="records"):
            dval = str(rec["Dimension"])
            ov = {dim_col: [dval]}
            stem = f"{dim_col}_{dval}"
            tot_c = int(rec["Total Consumers"])
            bil_c = int(rec["Billed Consumers"])
            pay_c = int(rec["Paying Consumers"])
            ca_c = int(rec["_ca_cnt"])
            out_c = int(rec["_out_cnt"])
            u_all, _ = make_download_url(export_state, active_parquet, active_filters, "all", tot_c, stem, overrides=ov)
            u_bil, _ = make_download_url(export_state, active_parquet, active_filters, "billed", bil_c, stem, overrides=ov)
            u_pay, _ = make_download_url(export_state, active_parquet, active_filters, "paid", pay_c, stem, overrides=ov)
            u_ca, _ = make_download_url(export_state, active_parquet, active_filters, "ca", ca_c, stem, overrides=ov)
            u_out, _ = make_download_url(export_state, active_parquet, active_filters, "outstanding", out_c, stem, overrides=ov)
            rows_h.append(f"""
            <tr>
                <td>{cell_link(html.escape(dval), u_all)}</td>
                <td class="num">{cell_link(format_in(tot_c), u_all, is_numeric=True)}</td>
                <td class="num">{cell_link(format_in(bil_c), u_bil, is_numeric=True)}</td>
                <td class="num">{cell_link(f"{rec['Billing %']:.1f}%", u_bil, is_numeric=True)}</td>
                <td class="num">{cell_link(format_in(rec['Sold Units (MU)'], 2), u_all, is_numeric=True)}</td>
                <td class="num">{cell_link(f"₹ {format_in(rec['Assessment (₹ Cr)'], 2)} Cr", u_ca, is_numeric=True)}</td>
                <td class="num">{cell_link(f"₹ {format_in(rec['Realization (₹ Cr)'], 2)} Cr", u_pay, is_numeric=True)}</td>
                <td class="num">{cell_link(f"₹ {format_in(rec['Outstanding Dues (₹ Cr)'], 2)} Cr", u_out, is_numeric=True)}</td>
            </tr>
            """)
        gt_h = f"""
        <tr class="grand-total-row">
            <td>{cell_link('GRAND TOTAL', kpi_url_all, 'grand_total')}</td>
            <td class="num">{cell_link(format_in(kpi['total_consumers']), kpi_url_all, 'grand_total')}</td>
            <td class="num">{cell_link(format_in(kpi['billed_consumers']), kpi_url_billed, 'grand_total')}</td>
            <td class="num">{cell_link(f"{kpi['billing_ratio']:.1f}%", kpi_url_billed, 'grand_total')}</td>
            <td class="num">{cell_link(format_in(kpi['sold_units_mu'], 2), kpi_url_all, 'grand_total')}</td>
            <td class="num">{cell_link(f"₹ {format_in(kpi['current_assessment']/1e7, 2)} Cr", kpi_url_ca, 'grand_total')}</td>
            <td class="num">{cell_link(f"₹ {format_in(kpi['payment_amount']/1e7, 2)} Cr", kpi_url_paid, 'grand_total')}</td>
            <td class="num">{cell_link(f"₹ {format_in(kpi['total_outstanding']/1e7, 2)} Cr", kpi_url_out, 'grand_total')}</td>
        </tr>
        """
        render_html(f"""
        <div class="table-container" style="max-height:{max_h}px;">
            <table class="custom-table">
                <thead>
                    <tr>
                        <th>Value</th><th class="num">Total</th><th class="num">Billed</th><th class="num">Billing %</th>
                        <th class="num">MU</th><th class="num">CA (₹ Cr)</th><th class="num">Paid (₹ Cr)</th><th class="num">Outst (₹ Cr)</th>
                    </tr>
                </thead>
                <tbody>{"".join(rows_h)}{gt_h}</tbody>
            </table>
        </div>
        """)

    t5_l, t5_r = st.columns(2)
    with t5_l:
        _render_breakdown_table("LOAD_RANGE", "⚡ Load Range Breakdown")
        _render_breakdown_table("BILL_CYC_CD", "🔄 Billing Cycle (BILL_CYC_CD) Breakdown", limit=40)
        _render_breakdown_table("CA_RULE_VALID", "📏 CA Rule Valid (0 ≤ CA ≤ LOAD_KW × ₹10k/Mo)")
        _render_breakdown_table("BILLED_FLAG", "🗓️ Billed Flag Breakdown")
        _render_breakdown_table("TARIFF_CATEGORY", "🏷️ Tariff Category Breakdown")
    with t5_r:
        _render_breakdown_table("CON_STATUS", "🔌 Connection Status (CON_STATUS)")
        _render_breakdown_table("SUPPLY_TYPE", "🏭 Top Supply Types (Top 30)", limit=30)
        _render_breakdown_table("INF_BILL", "⚠️ Infructuous Bill (INF_BILL)")
        _render_breakdown_table("SMART_METER_FLAG", "📟 Smart Meter Flag (CMPRESYS_CODE contains 'MD')")
        _render_breakdown_table("OA_CONFIG", "🔀 OA Config Flag (MTR_CONFIG_TY_CD contains 'OA')")

# ----------------- PAGINATED CONSUMER DRILLDOWN TABLE (STRICT 1:1 PARITY) -----------------
st.markdown("---")
all_user_cols = cached_columns(active_parquet, pq_mtime)
d1, d2, d3 = st.columns([3.0, 2.0, 1.4])
with d1:
    search_term = st.text_input(
        "Search consumers",
        placeholder="🔍 Search ACCT_ID, Name, Division, Serial No, Meter Badge, SCNO, KNO...",
        label_visibility="collapsed",
    ).strip()
with d2:
    preset_name = st.selectbox(
        "Column Preset",
        options=list(COLUMN_PRESETS.keys()) + ["All Available Columns"],
        index=0,
        label_visibility="collapsed",
    )
with d3:
    page_size = st.selectbox("Page Size", [25, 50, 100, 250, 500, 1000], index=1, label_visibility="collapsed")

sel_cols = all_user_cols if preset_name == "All Available Columns" else [c for c in COLUMN_PRESETS[preset_name] if c in all_user_cols]
preview_df, total_matching_rows = query_consumer_page(
    active_parquet,
    filters=active_filters,
    cohort=curr_cohort,
    search_term=search_term,
    columns=sel_cols,
    offset=0,
    limit=1,
)
total_pages = max(1, math.ceil(total_matching_rows / page_size))

h_left, h_right = st.columns([4, 2])
with h_left:
    render_html(
        f"<div style='font-size:1.1rem;font-weight:800;color:#0F172A;'>📋 Detailed Consumer Records (Strict 1:1 Parity) "
        f"<span style='font-size:0.84rem;color:#0284C7;margin-left:8px;'>Cohort: <b>{html.escape(curr_cohort.upper())}</b></span></div>"
    )
with h_right:
    render_html(
        f"<div style='text-align:right;font-size:0.88rem;font-weight:700;color:#059669;'>"
        f"✓ Exactly {format_in(total_matching_rows)} Qualifying Records</div>"
    )

pg_c1, pg_c2, pg_c3 = st.columns([2, 2.5, 2])
with pg_c2:
    page_num = st.number_input(f"Page (1 to {format_in(total_pages)})", min_value=1, max_value=total_pages, value=1, step=1)
offset = (page_num - 1) * page_size
page_df, _ = query_consumer_page(
    active_parquet,
    filters=active_filters,
    cohort=curr_cohort,
    search_term=search_term,
    columns=sel_cols,
    offset=offset,
    limit=page_size,
)
st.dataframe(page_df, use_container_width=True, hide_index=True)
start_lbl = offset + 1 if total_matching_rows > 0 else 0
end_lbl = min(offset + page_size, total_matching_rows)
st.caption(f"Showing rows {format_in(start_lbl)} to {format_in(end_lbl)} of {format_in(total_matching_rows)} qualifying records ({len(sel_cols)} columns displayed).")

# ----------------- EXPORT EXACT FILTERED RECORDS -----------------
exp_mode = st.radio(
    "Export Column Scope:",
    options=[
        f"All Available Columns ({len(all_user_cols)} Columns)",
        f"Active View Preset Only ({len(sel_cols)} Columns)",
    ],
    index=0,
    horizontal=True,
)
exp_cols = None if exp_mode.startswith("All Available") else sel_cols
n_exp_cols = len(all_user_cols) if exp_cols is None else len(exp_cols)

ex1, ex2, ex3 = st.columns(3)
with ex1:
    csv_url, csv_fname = make_download_url(
        export_state, active_parquet, active_filters, curr_cohort,
        total_matching_rows, f"MRI_Records_{scope_stem}",
        search_term=search_term, columns=exp_cols, force_gz=False,
    )
    render_html(f'<a class="dl-pill-link" href="{csv_url}">⬇️ Stream Exact CSV ({format_in(total_matching_rows)} Rows • {n_exp_cols} Cols)</a>')
with ex2:
    gz_url, gz_fname = make_download_url(
        export_state, active_parquet, active_filters, curr_cohort,
        total_matching_rows, f"MRI_Records_{scope_stem}",
        search_term=search_term, columns=exp_cols, force_gz=True,
    )
    render_html(f'<a class="dl-pill-link" href="{gz_url}" style="background:linear-gradient(90deg,#059669 0%,#047857 100%);">⬇️ Stream Exact CSV.GZ ({format_in(total_matching_rows)} Rows)</a>')
with ex3:
    if total_matching_rows == 0:
        st.button("📥 Excel (.xlsx) — 0 Rows", disabled=True, use_container_width=True)
    elif total_matching_rows > EXCEL_MAX_ROWS:
        st.caption(f"⚠️ {format_in(total_matching_rows)} rows exceeds Excel's 10,48,575-row limit. Use CSV or CSV.GZ.")
    elif st.button(f"📥 Prepare Excel (.xlsx) [{format_in(total_matching_rows)} Rows]", use_container_width=True):
        if total_matching_rows <= STYLED_EXCEL_MAX_ROWS:
            with st.spinner("Generating styled Excel workbook via DuckDB..."):
                x_df, _ = query_consumer_page(
                    active_parquet, filters=active_filters, cohort=curr_cohort,
                    search_term=search_term, columns=exp_cols, offset=0, limit=STYLED_EXCEL_MAX_ROWS,
                )
                x_bytes = generate_excel_export(x_df, sheet_title="Consumer Details")
                x_rows = len(x_df)
        else:
            with st.spinner(f"Streaming {format_in(total_matching_rows)} rows to Excel (write_only=True, Rule 13.9)..."):
                x_bytes, x_rows, _ = export_excel_streaming(
                    active_parquet, output_path=None, filters=active_filters,
                    cohort=curr_cohort, search_term=search_term, columns=exp_cols,
                    sheet_title="Consumer Details",
                )
        st.download_button(
            f"💾 Save Excel ({format_in(x_rows)} Rows)",
            data=x_bytes,
            file_name=f"MRI_Records_{curr_cohort}_{meta.get('billing_period_code', 'period')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
