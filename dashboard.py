import os
import re
import sys
import io
import gzip
import json
import base64
import html
import textwrap
import subprocess
from datetime import datetime
import streamlit as st
import pandas as pd
import plotly.express as px
import numpy as np

def render_html(raw_html: str):
    """Cleanly renders raw HTML without markdown code-block interception."""
    cleaned = "\n".join(line.strip() for line in raw_html.splitlines() if line.strip())
    st.html(cleaned)

def make_cell_link(display_text, file_url, download_filename, is_numeric=False, is_gt=False, custom_style=""):
    """Wraps any table value into a clickable download hyperlink."""
    if is_gt:
        cls = "table-link-gt"
    elif is_numeric:
        cls = "table-link-num"
    else:
        cls = "table-link-text"
    style_attr = f' style="{custom_style}"' if custom_style else ""
    return f'<a class="{cls}" href="{file_url}" download="{download_filename}"{style_attr}>{display_text}</a>'

def format_in(val, decimals=0, prefix=""):
    """
    Formats integers and floats using the Indian numbering system:
    1,000, 10,000, 1,00,000, 10,00,000, 1,00,00,000.
    Preserves numerical precision and handles nulls, negatives, and currency.
    """
    if val is None or pd.isna(val):
        return "-"
    try:
        num = float(val)
    except (ValueError, TypeError):
        return str(val)
    is_neg = num < 0
    num = abs(num)
    if decimals > 0:
        dec_fmt = f"{num:.{decimals}f}"
        integer_part, decimal_part = dec_fmt.split(".")
        dec_suffix = "." + decimal_part
    else:
        integer_part = str(int(round(num)))
        dec_suffix = ""
    if len(integer_part) <= 3:
        res = integer_part
    else:
        last3 = integer_part[-3:]
        remaining = integer_part[:-3]
        groups = []
        while len(remaining) > 2:
            groups.insert(0, remaining[-2:])
            remaining = remaining[:-2]
        if remaining:
            groups.insert(0, remaining)
        res = ",".join(groups) + "," + last3
    sign = "-" if is_neg else ""
    return f"{sign}{prefix}{res}{dec_suffix}"

# ----------------- PAGE CONFIGURATION -----------------
st.set_page_config(
    page_title="UPPCL Master Billing Analysis",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ----------------- CUSTOM CSS FOR 100% VISIBILITY & READABILITY -----------------
render_html("""
<style>
    /* Global Typography & Spacing */
    body, .stApp {
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
        color: #0f172a;
    }
    .block-container {
        padding-top: 2rem !important;
        padding-bottom: 3rem !important;
        max-width: 98% !important;
    }

    /* KPI Metric Cards (Spacious, High-Contrast, Zero-Truncation) */
    .kpi-card {
        background-color: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 16px 20px;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
        margin-bottom: 12px;
        min-height: 110px;
        display: flex;
        flex-direction: column;
        justify-content: center;
    }
    .kpi-title {
        font-size: 13px;
        font-weight: 600;
        color: #475569;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        margin-bottom: 4px;
    }
    .kpi-value {
        font-size: 26px;
        font-weight: 800;
        color: #0f2b48;
        line-height: 1.2;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
    }
    .kpi-subtext {
        font-size: 12px;
        color: #64748b;
        font-weight: 500;
        margin-top: 4px;
        white-space: nowrap;
    }

    /* Table Container with Native Smooth Scrolling */
    .table-container {
        width: 100%;
        max-height: 620px;
        overflow-x: auto;
        overflow-y: auto;
        border: 1px solid #cbd5e1;
        border-radius: 8px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.06);
        background: #ffffff;
        margin-top: 10px;
        margin-bottom: 25px;
    }

    /* Custom Summary Tables (Zero-Clipping, Strict Auto-Fit) */
    .custom-table {
        width: 100%;
        border-collapse: separate;
        border-spacing: 0;
        font-size: 13.5px;
        color: #1e293b;
        white-space: nowrap !important;
    }

    /* Sticky Dark Navy Table Header */
    .custom-table thead th {
        position: sticky;
        top: 0;
        background-color: #0f172a !important;
        color: #ffffff !important;
        font-weight: 700;
        text-align: left;
        padding: 12px 14px;
        border-bottom: 2px solid #334155;
        z-index: 10;
        letter-spacing: 0.3px;
    }
    .custom-table thead th.num {
        text-align: right;
    }

    /* Table Body Rows */
    .custom-table tbody tr {
        transition: background-color 0.15s ease;
    }
    .custom-table tbody tr:nth-child(even) {
        background-color: #f8fafc;
    }
    .custom-table tbody tr:hover {
        background-color: #f1f5f9;
    }
    .custom-table td {
        padding: 10px 14px;
        border-bottom: 1px solid #e2e8f0;
        vertical-align: middle;
    }
    .custom-table td.num {
        text-align: right;
        font-variant-numeric: tabular-nums;
        font-weight: 500;
    }

    /* Sticky Bold Grand Total Row */
    .custom-table tr.grand-total-row {
        position: sticky;
        bottom: 0;
        background-color: #e0f2fe !important;
        font-weight: 700 !important;
        color: #0369a1 !important;
        border-top: 2px solid #0284c7 !important;
        border-bottom: 2px solid #0284c7 !important;
        z-index: 9;
    }
    .custom-table tr.grand-total-row td {
        padding: 13px 14px;
        font-size: 14px;
        border-bottom: none;
    }

    /* In-Cell Direct Hyperlinks Across All Values */
    .table-link, .table-link-text {
        color: #0284c7 !important;
        font-weight: 600;
        text-decoration: underline !important;
        text-underline-offset: 3px;
        cursor: pointer;
    }
    .table-link:hover, .table-link-text:hover {
        color: #0369a1 !important;
        text-decoration: underline !important;
    }
    .table-link-num {
        color: #0f172a !important;
        font-weight: 600;
        text-decoration: underline !important;
        text-underline-offset: 3px;
        font-variant-numeric: tabular-nums;
        cursor: pointer;
    }
    .table-link-num:hover {
        color: #0284c7 !important;
        text-decoration: underline !important;
    }
    .table-link-gt {
        color: #0369a1 !important;
        font-weight: 700;
        text-decoration: underline !important;
        text-underline-offset: 3px;
        font-variant-numeric: tabular-nums;
        cursor: pointer;
    }
    .table-link-gt:hover {
        color: #0284c7 !important;
        text-decoration: underline !important;
    }

    /* Download Action Buttons Inside Table */
    .action-btn {
        display: inline-block;
        background-color: #0284c7;
        color: #ffffff !important;
        font-weight: 600;
        font-size: 11.5px;
        padding: 5px 11px;
        border-radius: 4px;
        text-decoration: none !important;
        box-shadow: 0 1px 2px rgba(0,0,0,0.08);
        transition: background-color 0.15s ease;
        white-space: nowrap;
    }
    .action-btn:hover {
        background-color: #0369a1;
        color: #ffffff !important;
    }
    .action-btn-gt {
        background-color: #059669;
    }
    .action-btn-gt:hover {
        background-color: #047857;
    }

    /* Streamlit Download Button Customization */
    .stDownloadButton button {
        background-color: #0284c7 !important;
        color: white !important;
        font-weight: 600 !important;
        border-radius: 6px !important;
        padding: 8px 16px !important;
    }
</style>
""")

# ----------------- DIRECTORIES & FILE PATHS -----------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
DISCOM_CSV = os.path.join(OUTPUT_DIR, "discom_summary_092026.csv")
DIV_CSV = os.path.join(OUTPUT_DIR, "division_summary_092026.csv")
GRAN_CSV = os.path.join(OUTPUT_DIR, "mri_hv_granular_092026.csv")
METADATA_JSON = os.path.join(OUTPUT_DIR, "run_metadata.json")
DOSSIERS_DIR = os.path.join(OUTPUT_DIR, "consumer_dossiers")
STATIC_DIR = os.path.join(BASE_DIR, "static")

def get_file_mtime(path):
    return os.path.getmtime(path) if os.path.exists(path) else 0


def browse_for_master_folder(initial_dir: str = "") -> str:
    """Open a native folder selection dialog in an isolated child process."""
    start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else (BASE_DIR or os.getcwd())
    picker_script = (
        "import os, sys, tkinter as tk; "
        "from tkinter import filedialog; "
        "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); root.update(); "
        "d = filedialog.askdirectory(title='Select Master Data Folder', initialdir=sys.argv[1]); "
        "root.destroy(); "
        "print(os.path.normpath(d) if d else '')"
    )
    try:
        res = subprocess.run(
            [sys.executable, "-c", picker_script, start_dir],
            capture_output=True,
            text=True,
            timeout=120
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


def run_extraction_pipeline(master_dir: str):
    """Execute mri_discom_analyzer.py against the user-selected master data folder."""
    analyzer_path = os.path.join(BASE_DIR, "mri_discom_analyzer.py")
    res = subprocess.run(
        [
            sys.executable,
            analyzer_path,
            "--input-dir", master_dir,
            "--output-dir", OUTPUT_DIR
        ],
        cwd=BASE_DIR or os.getcwd(),
        capture_output=True,
        text=True
    )
    combined_log = "\n".join(part for part in (res.stdout, res.stderr) if part).strip()
    return res.returncode == 0, combined_log


def render_master_data_selector(key_prefix: str, run_label: str, in_sidebar: bool = False):
    """Render a reusable folder-chooser and pipeline-runner for master data."""
    input_key = f"{key_prefix}_path_input"
    synced_key = f"{key_prefix}_synced_master"

    current_master = st.session_state.get("master_data_dir", "")
    if st.session_state.get(synced_key) != current_master:
        st.session_state[input_key] = current_master
        st.session_state[synced_key] = current_master
    elif input_key not in st.session_state:
        st.session_state[input_key] = current_master
        st.session_state[synced_key] = current_master

    def _sync_manual_path():
        raw_val = st.session_state.get(input_key, "").strip().strip('"').strip("'")
        normalized = os.path.normpath(raw_val) if raw_val else ""
        st.session_state["master_data_dir"] = normalized
        st.session_state[synced_key] = normalized

    if in_sidebar:
        st.text_input(
            "Master Data Folder Path",
            key=input_key,
            placeholder="Choose or paste folder path...",
            on_change=_sync_manual_path
        )
        if st.button("📂 Browse Folder", key=f"{key_prefix}_browse_btn", use_container_width=True):
            chosen = browse_for_master_folder(st.session_state.get("master_data_dir", ""))
            if chosen:
                st.session_state["master_data_dir"] = chosen
                st.rerun()
            else:
                st.info("No folder selected (or dialog unavailable). You can enter the folder path above.")
    else:
        col_path, col_browse = st.columns([4, 1])
        with col_path:
            st.text_input(
                "Master Data Folder Path",
                key=input_key,
                placeholder="Click 'Browse Folder' or paste the master data folder path...",
                on_change=_sync_manual_path
            )
        with col_browse:
            st.write("")
            st.write("")
            if st.button("📂 Browse Folder", key=f"{key_prefix}_browse_btn", use_container_width=True):
                chosen = browse_for_master_folder(st.session_state.get("master_data_dir", ""))
                if chosen:
                    st.session_state["master_data_dir"] = chosen
                    st.rerun()
                else:
                    st.info("No folder selected (or dialog unavailable). Please type or paste the folder path.")

    selected_dir = st.session_state.get("master_data_dir", "").strip()
    is_valid_dir = bool(selected_dir and os.path.isdir(selected_dir))

    if selected_dir and not is_valid_dir:
        st.error(f"Folder not found: `{selected_dir}`")
    elif not selected_dir:
        st.caption("Please choose the folder where master data (DISCOM subfolders with `.csv.gz` files) is located.")

    if st.button(run_label, key=f"{key_prefix}_run_btn", disabled=not is_valid_dir, use_container_width=in_sidebar):
        with st.spinner(f"Processing master billing files from `{selected_dir}`..."):
            ok, log_output = run_extraction_pipeline(selected_dir)
        if ok:
            load_datasets.clear()
            saved_dir = st.session_state.get("master_data_dir", selected_dir)
            st.session_state.clear()
            st.session_state["master_data_dir"] = saved_dir
            st.success("Extraction completed successfully.")
            st.rerun()
        else:
            st.error("Extraction failed. Check the output log below.")
            if log_output:
                st.code(log_output)


GRAN_STRING_COLS = [
    "discom", "zone", "circle", "division_code", "division_name", "district",
    "supply_type", "load_category", "con_status", "bill_cyc_cd", "inf_bill",
    "ca_rule_valid", "smart_meter_flag", "billed_flag", "oa_config_flag"
]
REQUIRED_GRAN_FILTER_COLS = [
    "bill_cyc_cd", "inf_bill", "ca_rule_valid",
    "smart_meter_flag", "billed_flag", "oa_config_flag"
]

def load_range_slug(label: str) -> str:
    return str(label).strip().replace(" ", "_").replace("-", "_")

@st.cache_data
def load_datasets(discom_mtime, div_mtime, gran_mtime):
    if not os.path.exists(DISCOM_CSV) or not os.path.exists(DIV_CSV) or not os.path.exists(GRAN_CSV):
        return None, None, None
    discom_df = pd.read_csv(DISCOM_CSV)
    div_df = pd.read_csv(DIV_CSV)
    gran_df = pd.read_csv(GRAN_CSV, dtype={c: str for c in GRAN_STRING_COLS}, keep_default_na=False)
    for col in GRAN_STRING_COLS:
        if col in gran_df.columns:
            gran_df[col] = gran_df[col].astype(str).str.strip()
            gran_df.loc[gran_df[col] == "", col] = "-"
    return discom_df, div_df, gran_df


_MONTH_ABBR = {
    "JAN": ("January", "01"), "FEB": ("February", "02"), "MAR": ("March", "03"),
    "APR": ("April", "04"), "MAY": ("May", "05"), "JUN": ("June", "06"),
    "JUL": ("July", "07"), "AUG": ("August", "08"), "SEP": ("September", "09"),
    "OCT": ("October", "10"), "NOV": ("November", "11"), "DEC": ("December", "12"),
}


def get_active_run_metadata(div_df):
    """Load run metadata from run_metadata.json or infer authentically from division summary filenames."""
    meta = {}
    if os.path.exists(METADATA_JSON):
        try:
            with open(METADATA_JSON, "r", encoding="utf-8") as mf:
                meta = json.load(mf) or {}
        except Exception:
            meta = {}

    if not meta.get("billing_month_label") and div_df is not None and "file_name" in div_df.columns:
        counts = {}
        for fname in div_df["file_name"].dropna().astype(str):
            m = re.search(r"_(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[_-]?(\d{4})", fname, re.IGNORECASE)
            if m:
                key = (m.group(1).upper(), m.group(2))
                counts[key] = counts.get(key, 0) + 1
        if counts:
            (mon_abbr, year_str), _ = max(counts.items(), key=lambda kv: kv[1])
            mon_full, mon_num = _MONTH_ABBR[mon_abbr]
            meta["billing_month_label"] = f"{mon_full} {year_str}"
            meta["billing_period_code"] = f"{mon_num}{year_str}"

    if not meta.get("processed_at"):
        discom_mt = get_file_mtime(DISCOM_CSV)
        if discom_mt:
            meta["processed_at"] = datetime.fromtimestamp(discom_mt).strftime("%Y-%m-%d %H:%M:%S")

    return meta


discom_df, div_df, gran_df = load_datasets(
    get_file_mtime(DISCOM_CSV),
    get_file_mtime(DIV_CSV),
    get_file_mtime(GRAN_CSV)
)
run_meta = get_active_run_metadata(div_df)
billing_month_label = run_meta.get("billing_month_label") or "Master Billing Dataset"
billing_period_code = run_meta.get("billing_period_code") or ""
billing_badge = f"{billing_month_label} ({billing_period_code})" if billing_period_code else billing_month_label

if "master_data_dir" not in st.session_state and run_meta.get("master_data_dir"):
    st.session_state["master_data_dir"] = run_meta["master_data_dir"]

# ----------------- APP HEADER -----------------
st.title("⚡ UPPCL Master Billing Analysis")
st.caption(
    f"Billing Month: **{billing_badge}** | "
    "Criteria: `OPR_FLG == 'Y'`, `LOAD >= 5 kW` (CEIL converted: `KW×1.0`, `KVA×0.9`, `BHP×0.746`) | "
    "Interactive Filters: Admin Hierarchy, Load Range, Supply Type, Connection Status, `BILL_CYC_CD`, `INF_BILL`, CA Rule (`YES`/`NO`), Smart Meter, Billed Flag, OA Config"
)

with st.sidebar:
    st.markdown("### 📁 Master Data Source")
    if div_df is not None:
        loaded_info = f"**Loaded Month:** {billing_badge}"
        if run_meta.get("processed_at"):
            loaded_info += f"  \n**Updated:** `{run_meta['processed_at']}`"
        if run_meta.get("master_data_dir"):
            loaded_info += f"  \n**Source:** `{run_meta['master_data_dir']}`"
        st.info(loaded_info)
    render_master_data_selector("sidebar_master", "🚀 Process Selected Folder", in_sidebar=True)

if discom_df is None or div_df is None or gran_df is None:
    st.warning("⚠️ Processed summary datasets not found in `output/`. Please choose the Master Data folder and run the extraction pipeline.")
    render_master_data_selector("missing_master", "🚀 Run Extraction Pipeline Now", in_sidebar=False)
    st.stop()

missing_gran_cols = [c for c in REQUIRED_GRAN_FILTER_COLS if c not in gran_df.columns]
if missing_gran_cols:
    st.warning(
        "⚠️ The currently loaded `output/mri_hv_granular_092026.csv` was generated with an older schema "
        f"and is missing the new filter columns: `{', '.join(missing_gran_cols)}`. "
        "Please re-run the extraction pipeline below against your Master Data folder to populate all billing cycles and derived filter flags."
    )
    render_master_data_selector("schema_refresh_master", "🚀 Re-Run Extraction Pipeline Now", in_sidebar=False)
    st.stop()

# ----------------- HIERARCHICAL CHECKBOX FILTERING & PERSISTENT USER CHOICE STORAGE -----------------
# Master dimension domains across UP
discom_master = sorted(gran_df["discom"].dropna().unique().tolist())
zone_master = sorted(gran_df["zone"].dropna().unique().tolist())
circle_master = sorted(gran_df["circle"].dropna().unique().tolist())
div_master = sorted(gran_df["division_name"].dropna().unique().tolist())

LOAD_RANGE_ORDER = ["1-4 KW", "5-9 KW", "10-24 KW", "25-50 KW", "Above 50 KW", "Unknown/Invalid"]
_present_loads = set(gran_df["load_category"].dropna().unique().tolist())
load_cat_master = [r for r in LOAD_RANGE_ORDER if r in _present_loads] + sorted(_present_loads - set(LOAD_RANGE_ORDER))

supply_type_master = sorted(gran_df["supply_type"].dropna().unique().tolist())
status_master = sorted(gran_df["con_status"].dropna().unique().tolist())
bill_cyc_master = sorted(gran_df["bill_cyc_cd"].dropna().unique().tolist())
inf_bill_master = sorted(gran_df["inf_bill"].dropna().unique().tolist())
ca_rule_master = [v for v in ["YES", "NO"] if v in set(gran_df["ca_rule_valid"].dropna().unique().tolist())] or sorted(gran_df["ca_rule_valid"].dropna().unique().tolist())
smart_meter_master = [v for v in ["YES", "NO"] if v in set(gran_df["smart_meter_flag"].dropna().unique().tolist())] or sorted(gran_df["smart_meter_flag"].dropna().unique().tolist())
billed_flag_master = [v for v in ["Billed", "Unbilled"] if v in set(gran_df["billed_flag"].dropna().unique().tolist())] or sorted(gran_df["billed_flag"].dropna().unique().tolist())
oa_config_master = [v for v in ["YES", "NO"] if v in set(gran_df["oa_config_flag"].dropna().unique().tolist())] or sorted(gran_df["oa_config_flag"].dropna().unique().tolist())

# Initialize persistent user choice memory for all options across UP (default: all True)
def init_dim_choices(dim, all_options):
    key = f"user_choices_{dim}"
    if key not in st.session_state:
        st.session_state[key] = {opt: True for opt in all_options}
    else:
        # Reconcile with active dataset: preserve choices, add new options as True, prune stale options
        existing = st.session_state[key]
        st.session_state[key] = {opt: existing.get(opt, True) for opt in all_options}
    return st.session_state[key]

choices_discom = init_dim_choices("discom", discom_master)
choices_zone = init_dim_choices("zone", zone_master)
choices_circle = init_dim_choices("circle", circle_master)
choices_div = init_dim_choices("div", div_master)
choices_load_cat = init_dim_choices("load_cat", load_cat_master)
choices_supply_type = init_dim_choices("supply_type", supply_type_master)
choices_status = init_dim_choices("con_status", status_master)
choices_bill_cyc = init_dim_choices("bill_cyc_cd", bill_cyc_master)
choices_inf_bill = init_dim_choices("inf_bill", inf_bill_master)
choices_ca_rule = init_dim_choices("ca_rule_valid", ca_rule_master)
choices_smart_meter = init_dim_choices("smart_meter_flag", smart_meter_master)
choices_billed_flag = init_dim_choices("billed_flag", billed_flag_master)
choices_oa_config = init_dim_choices("oa_config_flag", oa_config_master)

def on_filter_checkbox_toggle(key_prefix, opt, is_searching, available_options, matching_options):
    widget_key = f"{key_prefix}_chk_{opt}"
    val = st.session_state.get(widget_key, False)
    choice_dict = st.session_state[f"user_choices_{key_prefix}"]
    add_to_curr = st.session_state.get(f"{key_prefix}_chk_add_to_filter", False)
    committed = st.session_state.get(f"committed_base_{key_prefix}", set())
    
    if is_searching:
        selected_in_search = {
            o for o in matching_options 
            if (st.session_state.get(f"{key_prefix}_chk_{o}", False) if o != opt else val)
        }
        if not add_to_curr:
            for o in available_options:
                choice_dict[o] = (o in selected_in_search)
        else:
            for o in available_options:
                choice_dict[o] = (o in committed or o in selected_in_search)
        st.session_state[f"{key_prefix}_chk_all_results"] = (
            len(selected_in_search) == len(matching_options) and len(matching_options) > 0
        )
    else:
        choice_dict[opt] = val

def on_toggle_select_all(key_prefix, available_options):
    new_val = st.session_state.get(f"{key_prefix}_chk_select_all", True)
    choice_dict = st.session_state[f"user_choices_{key_prefix}"]
    for opt in available_options:
        choice_dict[opt] = new_val
        st.session_state[f"{key_prefix}_chk_{opt}"] = new_val

def on_toggle_add_to_filter(key_prefix, matching_options, available_options):
    new_val = st.session_state.get(f"{key_prefix}_chk_add_to_filter", False)
    choice_dict = st.session_state[f"user_choices_{key_prefix}"]
    committed = st.session_state.get(f"committed_base_{key_prefix}", set())
    chk_all = st.session_state.get(f"{key_prefix}_chk_all_results", False)
    selected_in_search = set(matching_options) if chk_all else {
        opt for opt in matching_options if st.session_state.get(f"{key_prefix}_chk_{opt}", False)
    }
    if new_val:
        for opt in available_options:
            choice_dict[opt] = (opt in committed or opt in selected_in_search)
    else:
        for opt in available_options:
            choice_dict[opt] = (opt in selected_in_search)

def on_toggle_search_results(key_prefix, matching_options, available_options):
    new_val = st.session_state.get(f"{key_prefix}_chk_all_results", False)
    add_to_curr = st.session_state.get(f"{key_prefix}_chk_add_to_filter", False)
    choice_dict = st.session_state[f"user_choices_{key_prefix}"]
    committed = st.session_state.get(f"committed_base_{key_prefix}", set())
    for opt in matching_options:
        st.session_state[f"{key_prefix}_chk_{opt}"] = new_val
    if new_val:
        if add_to_curr:
            for opt in available_options:
                choice_dict[opt] = (opt in committed or opt in matching_options)
        else:
            for opt in available_options:
                choice_dict[opt] = (opt in matching_options)
    else:
        if add_to_curr:
            for opt in available_options:
                choice_dict[opt] = (opt in committed and opt not in matching_options)
        else:
            for opt in available_options:
                choice_dict[opt] = False

def render_hierarchical_checkbox_dropdown(label, available_options, key_prefix):
    """
    Renders an openable dropdown filter with exact Excel AutoFilter mechanics:
    search box at top, master (Select All) / (Select All Search Results),
    Add current selection to filter, and individual option checkboxes (no push buttons).
    """
    choice_dict = st.session_state[f"user_choices_{key_prefix}"]

    # Initialize committed base snapshot if not present
    base_key = f"committed_base_{key_prefix}"
    if base_key not in st.session_state:
        st.session_state[base_key] = {opt for opt in available_options if choice_dict.get(opt, True)}

    # Pre-render search query detection: reset search results to UNCHECKED so user explicitly chooses
    current_search = st.session_state.get(f"{key_prefix}_search_box", "").strip()
    last_search_key = f"{key_prefix}_last_search"
    last_search = st.session_state.get(last_search_key, "")

    if current_search and current_search != last_search:
        # Snapshot previous active selection as committed base before switching queries
        st.session_state[base_key] = {opt for opt in available_options if choice_dict.get(opt, True)}
        matching_now = [opt for opt in available_options if current_search.lower() in str(opt).lower()]
        # Do NOT auto-check: search results start UNCHECKED
        for opt in matching_now:
            st.session_state[f"{key_prefix}_chk_{opt}"] = False
        st.session_state[f"{key_prefix}_chk_all_results"] = False
        st.session_state[f"{key_prefix}_chk_add_to_filter"] = False
        st.session_state[last_search_key] = current_search
    elif not current_search and last_search:
        # Query cleared: snapshot current selection as committed base
        st.session_state[base_key] = {opt for opt in available_options if choice_dict.get(opt, True)}
        st.session_state[last_search_key] = ""

    # Identify active items among currently available options in scope
    active_selected = [opt for opt in available_options if choice_dict.get(opt, True)]
    total = len(available_options)
    n_sel = len(active_selected)

    if total == 0:
        badge = "0 Available"
    elif n_sel == total:
        badge = f"All ({total})"
    elif n_sel == 0:
        badge = "0 Selected"
    elif n_sel == 1:
        badge = str(active_selected[0])
        if len(badge) > 16:
            badge = badge[:13] + "..."
    else:
        badge = f"{n_sel}/{total} Selected"

    popover_label = f"{label}: {badge}"

    with st.popover(popover_label, use_container_width=True):
        st.markdown(f"**{label}**")
        if total > 0:
            # 1. Search Box at the very top (Excel AutoFilter style)
            search_query = st.text_input(
                "Search",
                key=f"{key_prefix}_search_box",
                placeholder="🔍 Search...",
                label_visibility="collapsed"
            ).strip()

            if search_query:
                matching_options = [opt for opt in available_options if search_query.lower() in str(opt).lower()]
            else:
                matching_options = available_options

            # 2. Pure Excel-style Master Checkboxes (No Push Buttons)
            if search_query:
                if f"{key_prefix}_chk_all_results" not in st.session_state:
                    st.session_state[f"{key_prefix}_chk_all_results"] = False

                st.checkbox(
                    f"(Select All Search Results) ({len(matching_options)})",
                    key=f"{key_prefix}_chk_all_results",
                    on_change=on_toggle_search_results,
                    args=(key_prefix, matching_options, available_options)
                )

                if f"{key_prefix}_chk_add_to_filter" not in st.session_state:
                    st.session_state[f"{key_prefix}_chk_add_to_filter"] = False

                st.checkbox(
                    "Add current selection to filter",
                    key=f"{key_prefix}_chk_add_to_filter",
                    on_change=on_toggle_add_to_filter,
                    args=(key_prefix, matching_options, available_options)
                )
            else:
                all_selected = (n_sel == total and total > 0)
                st.session_state[f"{key_prefix}_chk_select_all"] = all_selected

                st.checkbox(
                    f"(Select All) ({total})",
                    key=f"{key_prefix}_chk_select_all",
                    on_change=on_toggle_select_all,
                    args=(key_prefix, available_options)
                )

            st.markdown("<hr style='margin: 4px 0 8px 0; border: none; border-top: 1px solid #e2e8f0;'/>", unsafe_allow_html=True)

            # 3. Scrollable Container for Options
            container_height = 240 if len(matching_options) > 6 else min(200, max(80, len(matching_options) * 36))
            with st.container(height=container_height):
                if search_query:
                    if not matching_options:
                        st.caption(f"No results matching '{search_query}'.")
                    for opt in matching_options:
                        widget_key = f"{key_prefix}_chk_{opt}"
                        current_val = st.session_state.get(widget_key, False)
                        st.session_state[widget_key] = current_val
                        st.checkbox(
                            str(opt),
                            key=widget_key,
                            on_change=on_filter_checkbox_toggle,
                            args=(key_prefix, opt, True, available_options, matching_options)
                        )
                else:
                    for opt in available_options:
                        widget_key = f"{key_prefix}_chk_{opt}"
                        current_val = choice_dict.get(opt, True)
                        st.session_state[widget_key] = current_val
                        st.checkbox(
                            str(opt),
                            key=widget_key,
                            on_change=on_filter_checkbox_toggle,
                            args=(key_prefix, opt, False, available_options, available_options)
                        )
        else:
            st.caption("No options available for the current upstream selection.")

    return active_selected

def compute_omnidirectional_filter_options(gran_df, dim_configs):
    """
    Computes available options across all configured filter dimensions
    using high-performance omni-directional (universal bidirectional) cross-filtering (Rule #12).
    Pre-computes single-pass boolean masks and combines them with vectorized NumPy operations
    for sub-second responsiveness without compromising filtering integrity.
    """
    active_selections = {}
    is_narrowed = {}
    dim_masks = {}

    for k, cfg in dim_configs.items():
        choices = st.session_state.get(f"user_choices_{k}", {})
        sel = {opt for opt, val in choices.items() if val}
        active_selections[k] = sel
        narrowed = (len(sel) < len(cfg["master"]))
        is_narrowed[k] = narrowed
        if narrowed:
            dim_masks[k] = gran_df[cfg["col"]].isin(sel).to_numpy()

    narrowed_keys = [k for k in dim_configs if is_narrowed[k]]
    avail = {}

    for target_k, target_cfg in dim_configs.items():
        other_masks = [dim_masks[k] for k in narrowed_keys if k != target_k]
        if other_masks:
            mask = other_masks[0] if len(other_masks) == 1 else np.logical_and.reduce(other_masks)
            col_vals = gran_df[target_cfg["col"]].to_numpy()
            sub_vals = col_vals[mask]
            avail[target_k] = sorted(pd.unique(sub_vals[pd.notna(sub_vals)]).tolist())
        else:
            avail[target_k] = target_cfg["master"]

    return avail

# ----------------- 1. CONTEXTUAL DROPDOWN FILTERS ABOVE SUMMARIES (RULE #7) -----------------
with st.container():
    hdr_col, rst_col = st.columns([4, 1])
    with hdr_col:
        st.markdown("#### 🔍 Contextual Navigation, Attribute & Rule Filters")
    with rst_col:
        if st.button("🔄 Reset All Filters", use_container_width=True):
            saved_master_dir = st.session_state.get("master_data_dir", "")
            st.session_state.clear()
            if saved_master_dir:
                st.session_state["master_data_dir"] = saved_master_dir
            st.rerun()

    dim_configs = {
        "discom": {"col": "discom", "master": discom_master},
        "zone": {"col": "zone", "master": zone_master},
        "circle": {"col": "circle", "master": circle_master},
        "div": {"col": "division_name", "master": div_master},
        "load_cat": {"col": "load_category", "master": load_cat_master},
        "supply_type": {"col": "supply_type", "master": supply_type_master},
        "con_status": {"col": "con_status", "master": status_master},
        "bill_cyc_cd": {"col": "bill_cyc_cd", "master": bill_cyc_master},
        "inf_bill": {"col": "inf_bill", "master": inf_bill_master},
        "ca_rule_valid": {"col": "ca_rule_valid", "master": ca_rule_master},
        "smart_meter_flag": {"col": "smart_meter_flag", "master": smart_meter_master},
        "billed_flag": {"col": "billed_flag", "master": billed_flag_master},
        "oa_config_flag": {"col": "oa_config_flag", "master": oa_config_master},
    }

    avail_options = compute_omnidirectional_filter_options(gran_df, dim_configs)

    # Row 1: Administrative Hierarchy (Omni-Directional Cascading)
    f_c1, f_c2, f_c3, f_c4 = st.columns(4)
    with f_c1:
        active_discoms = render_hierarchical_checkbox_dropdown("1. DISCOMs", avail_options["discom"], "discom")
    with f_c2:
        active_zones = render_hierarchical_checkbox_dropdown("2. ZONES", avail_options["zone"], "zone")
    with f_c3:
        active_circles = render_hierarchical_checkbox_dropdown("3. CIRCLES", avail_options["circle"], "circle")
    with f_c4:
        active_divs = render_hierarchical_checkbox_dropdown("4. DIVISIONS", avail_options["div"], "div")

    # Row 2: Consumer & Billing Attributes (Omni-Directional Cascading)
    f_r1, f_r2, f_r3, f_r4 = st.columns(4)
    with f_r1:
        active_load_cats = render_hierarchical_checkbox_dropdown("5. LOAD RANGE", avail_options["load_cat"], "load_cat")
    with f_r2:
        active_supply_types = render_hierarchical_checkbox_dropdown("6. SUPPLY TYPE", avail_options["supply_type"], "supply_type")
    with f_r3:
        active_statuses = render_hierarchical_checkbox_dropdown("7. CONNECTION STATUS", avail_options["con_status"], "con_status")
    with f_r4:
        active_bill_cycs = render_hierarchical_checkbox_dropdown("8. BILL_CYC_CD", avail_options["bill_cyc_cd"], "bill_cyc_cd")

    # Row 3: Billing Rules & Derived Flags (Omni-Directional Cascading)
    f_b1, f_b2, f_b3, f_b4, f_b5 = st.columns(5)
    with f_b1:
        active_inf_bills = render_hierarchical_checkbox_dropdown("9. INF_BILL", avail_options["inf_bill"], "inf_bill")
    with f_b2:
        active_ca_rules = render_hierarchical_checkbox_dropdown("10. CA RULE (≤ ₹10k/kW)", avail_options["ca_rule_valid"], "ca_rule_valid")
    with f_b3:
        active_smart_meters = render_hierarchical_checkbox_dropdown("11. SMART METER FLAG", avail_options["smart_meter_flag"], "smart_meter_flag")
    with f_b4:
        active_billed_flags = render_hierarchical_checkbox_dropdown("12. BILLED FLAG", avail_options["billed_flag"], "billed_flag")
    with f_b5:
        active_oa_configs = render_hierarchical_checkbox_dropdown("13. OA_CONFIG FLAG", avail_options["oa_config_flag"], "oa_config_flag")

# Apply active selections simultaneously using fast narrowed-only NumPy filtering (Rule #12)
filter_conditions = []
if len(active_discoms) < len(discom_master):
    filter_conditions.append(gran_df["discom"].isin(active_discoms).to_numpy())
if len(active_zones) < len(zone_master):
    filter_conditions.append(gran_df["zone"].isin(active_zones).to_numpy())
if len(active_circles) < len(circle_master):
    filter_conditions.append(gran_df["circle"].isin(active_circles).to_numpy())
if len(active_divs) < len(div_master):
    filter_conditions.append(gran_df["division_name"].isin(active_divs).to_numpy())
if len(active_load_cats) < len(load_cat_master):
    filter_conditions.append(gran_df["load_category"].isin(active_load_cats).to_numpy())
if len(active_supply_types) < len(supply_type_master):
    filter_conditions.append(gran_df["supply_type"].isin(active_supply_types).to_numpy())
if len(active_statuses) < len(status_master):
    filter_conditions.append(gran_df["con_status"].isin(active_statuses).to_numpy())
if len(active_bill_cycs) < len(bill_cyc_master):
    filter_conditions.append(gran_df["bill_cyc_cd"].isin(active_bill_cycs).to_numpy())
if len(active_inf_bills) < len(inf_bill_master):
    filter_conditions.append(gran_df["inf_bill"].isin(active_inf_bills).to_numpy())
if len(active_ca_rules) < len(ca_rule_master):
    filter_conditions.append(gran_df["ca_rule_valid"].isin(active_ca_rules).to_numpy())
if len(active_smart_meters) < len(smart_meter_master):
    filter_conditions.append(gran_df["smart_meter_flag"].isin(active_smart_meters).to_numpy())
if len(active_billed_flags) < len(billed_flag_master):
    filter_conditions.append(gran_df["billed_flag"].isin(active_billed_flags).to_numpy())
if len(active_oa_configs) < len(oa_config_master):
    filter_conditions.append(gran_df["oa_config_flag"].isin(active_oa_configs).to_numpy())

if not filter_conditions:
    df_filtered = gran_df
elif len(filter_conditions) == 1:
    df_filtered = gran_df[filter_conditions[0]]
else:
    df_filtered = gran_df[np.logical_and.reduce(filter_conditions)]

st.markdown("---")

# ----------------- 2. DYNAMIC READABLE KPI CARDS (2 ROWS OF 3 — INDIAN NUMBERING) -----------------
total_consumers = int(df_filtered["matching_consumers"].sum())
paying_consumers = int(df_filtered["paying_consumers"].sum())
total_paid = float(df_filtered["total_paid_amt"].sum())
ca_consumers = int(df_filtered["ca_consumers"].sum())
total_ca = float(df_filtered["current_assessment"].sum())
total_outst = float(df_filtered["total_outstanding"].sum())

paid_cr = total_paid / 1e7
ca_cr = total_ca / 1e7
outst_cr = total_outst / 1e7
compliance_pct = (paying_consumers / total_consumers * 100) if total_consumers > 0 else 0.0

# Active scope descriptions for KPI cards
if len(active_discoms) == len(discom_master):
    scope_discom = "All DISCOMs"
elif len(active_discoms) == 1:
    scope_discom = str(active_discoms[0])
elif len(active_discoms) == 0:
    scope_discom = "No DISCOM"
else:
    scope_discom = f"{len(active_discoms)} DISCOMs"

if len(active_divs) == len(div_master):
    scope_div = "All Divisions"
elif len(active_divs) == 1:
    scope_div = str(active_divs[0])
elif len(active_divs) == 0:
    scope_div = "No Division"
else:
    scope_div = f"{len(active_divs)} Divisions"

# Determine KPI download URLs based on active filter scope
if len(active_divs) == 1 and not df_filtered.empty:
    div_code_series = gran_df[gran_df["division_name"] == active_divs[0]]["division_code"]
    kpi_slug = str(div_code_series.iloc[0]) if not div_code_series.empty else "ALL_UP"
elif len(active_discoms) == 1:
    kpi_slug = str(active_discoms[0])
elif len(active_load_cats) == 1:
    kpi_slug = load_range_slug(active_load_cats[0])
else:
    kpi_slug = "ALL_UP"

kpi_m_link = f"app/static/{kpi_slug}_matching.csv.gz"
kpi_m_fname = f"{kpi_slug}_matching_{total_consumers}_consumers.csv.gz"
kpi_p_link = f"app/static/{kpi_slug}_paying.csv.gz"
kpi_p_fname = f"{kpi_slug}_paying_{paying_consumers}_consumers.csv.gz"
kpi_c_link = f"app/static/{kpi_slug}_ca.csv.gz"
kpi_c_fname = f"{kpi_slug}_ca_consumers.csv.gz"
kpi_o_link = f"app/static/{kpi_slug}_outstanding.csv.gz"
kpi_o_fname = f"{kpi_slug}_outstanding_consumers.csv.gz"

# Statewide grand total file links for tables
gt_m_link = "app/static/ALL_UP_matching.csv.gz"
gt_m_fname = f"ALL_UP_matching_{total_consumers}_consumers.csv.gz"
gt_p_link = "app/static/ALL_UP_paying.csv.gz"
gt_p_fname = f"ALL_UP_paying_{paying_consumers}_consumers.csv.gz"
gt_c_link = "app/static/ALL_UP_ca.csv.gz"
gt_c_fname = "ALL_UP_ca_consumers.csv.gz"
gt_o_link = "app/static/ALL_UP_outstanding.csv.gz"
gt_o_fname = "ALL_UP_outstanding_consumers.csv.gz"

ca_rule_badge = ", ".join(active_ca_rules) if active_ca_rules else "None"
inf_bill_badge = ", ".join(active_inf_bills) if active_inf_bills else "None"

render_html(f"""
<div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 8px;">
    <div class="kpi-card">
        <div class="kpi-title">Matching Consumers (OPR=Y, LOAD ≥ 5 KW)</div>
        <div class="kpi-value"><a class="table-link-num" href="{kpi_m_link}" download="{kpi_m_fname}">{format_in(total_consumers)}</a></div>
        <div class="kpi-subtext">Active Scope: <b>{html.escape(scope_discom)}</b> | {html.escape(scope_div)}</div>
    </div>
    <div class="kpi-card">
        <div class="kpi-title">Paying Consumers Realization</div>
        <div class="kpi-value"><a class="table-link-num" href="{kpi_p_link}" download="{kpi_p_fname}">{format_in(paying_consumers)}</a></div>
        <div class="kpi-subtext">Compliance Ratio: <b>{compliance_pct:.1f}%</b> of total matching</div>
    </div>
    <div class="kpi-card">
        <div class="kpi-title">Current Assessment Accounts</div>
        <div class="kpi-value"><a class="table-link-num" href="{kpi_c_link}" download="{kpi_c_fname}">{format_in(ca_consumers)}</a></div>
        <div class="kpi-subtext">CA Rule: <b>{html.escape(ca_rule_badge)}</b> | INF_BILL: <b>{html.escape(inf_bill_badge)}</b></div>
    </div>
</div>
<div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 20px;">
    <div class="kpi-card">
        <div class="kpi-title">Total Paid Amount Realization</div>
        <div class="kpi-value"><a class="table-link-num" href="{kpi_p_link}" download="{kpi_p_fname}" style="color:#059669 !important;">₹ {format_in(paid_cr, 2)} Cr</a></div>
        <div class="kpi-subtext">Full Sum: <b>{format_in(total_paid, 2, prefix='₹ ')}</b></div>
    </div>
    <div class="kpi-card">
        <div class="kpi-title">Current Assessment Amount</div>
        <div class="kpi-value"><a class="table-link-num" href="{kpi_c_link}" download="{kpi_c_fname}" style="color:#0284c7 !important;">₹ {format_in(ca_cr, 2)} Cr</a></div>
        <div class="kpi-subtext">Full Sum: <b>{format_in(total_ca, 2, prefix='₹ ')}</b></div>
    </div>
    <div class="kpi-card">
        <div class="kpi-title">Total Cumulative Outstanding</div>
        <div class="kpi-value"><a class="table-link-num" href="{kpi_o_link}" download="{kpi_o_fname}" style="color:#dc2626 !important;">₹ {format_in(outst_cr, 2)} Cr</a></div>
        <div class="kpi-subtext">Full Sum: <b>{format_in(total_outst, 2, prefix='₹ ')}</b></div>
    </div>
</div>
""")

# ----------------- TABS NAVIGATION -----------------
tab1, tab2, tab3, tab4 = st.tabs([
    "📊 DISCOM & Zone Aggregate Summary", 
    "🏢 Division Master Breakdown & Dossiers", 
    "⚡ Category & Supply Type Breakdowns",
    "📋 Extraction Criteria & Methodology"
])

# ----------------- TAB 1: DISCOM & ZONE SUMMARY WITH GRAND TOTAL & HYPERLINKS -----------------
with tab1:
    st.subheader("DISCOM-Wise Aggregate Summary (with Grand Total & Superset Dossier Hyperlinks)")
    st.caption("Click on any DISCOM Name, Matching Consumers, or the Download Action link to download the complete superset consumer dossier.")

    discom_agg = df_filtered.groupby("discom", as_index=False).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "ca_consumers": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    }).sort_values(by="matching_consumers", ascending=False)

    # Build HTML table with clickable hyperlinks using fast itertuples
    table_rows_html = []
    for row in discom_agg.itertuples(index=False):
        d_name = str(row.discom)
        m_cnt = int(row.matching_consumers)
        p_cnt = int(row.paying_consumers)
        p_amt = float(row.total_paid_amt)
        c_amt = float(row.current_assessment)
        o_amt = float(row.total_outstanding)
        comp = (p_cnt / m_cnt * 100) if m_cnt > 0 else 0.0

        p_cr = p_amt / 1e7
        c_cr = c_amt / 1e7
        o_cr = o_amt / 1e7

        # Strict 1:1 metric count download links on EVERY cell
        m_link = f"app/static/{d_name}_matching.csv.gz"
        m_fname = f"{d_name}_matching_{m_cnt}_consumers.csv.gz"
        p_link = f"app/static/{d_name}_paying.csv.gz"
        p_fname = f"{d_name}_paying_{p_cnt}_consumers.csv.gz"
        c_link = f"app/static/{d_name}_ca.csv.gz"
        c_fname = f"{d_name}_ca_consumers.csv.gz"
        o_link = f"app/static/{d_name}_outstanding.csv.gz"
        o_fname = f"{d_name}_outstanding_consumers.csv.gz"

        c_dname = make_cell_link(d_name, m_link, m_fname, is_numeric=False)
        c_mcnt = make_cell_link(format_in(m_cnt), m_link, m_fname, is_numeric=True)
        c_pcnt = make_cell_link(format_in(p_cnt), p_link, p_fname, is_numeric=True)
        c_comp = make_cell_link(f"{comp:.1f}%", p_link, p_fname, is_numeric=True)
        c_pcr = make_cell_link(f"₹ {format_in(p_cr, 2)} Cr", p_link, p_fname, is_numeric=True, custom_style="color:#059669 !important;")
        c_ccr = make_cell_link(f"₹ {format_in(c_cr, 2)} Cr", c_link, c_fname, is_numeric=True, custom_style="color:#0284c7 !important;")
        c_ocr = make_cell_link(f"₹ {format_in(o_cr, 2)} Cr", o_link, o_fname, is_numeric=True, custom_style="color:#dc2626 !important;")
        c_pamt = make_cell_link(format_in(p_amt, 2, prefix="₹ "), p_link, p_fname, is_numeric=True)
        btn_cell = f'<a class="action-btn" href="{m_link}" download="{m_fname}">⬇️ Download {d_name} ({format_in(m_cnt)} Accts)</a>'

        table_rows_html.append(f"""
        <tr>
            <td>{c_dname}</td>
            <td class="num">{c_mcnt}</td>
            <td class="num">{c_pcnt}</td>
            <td class="num">{c_comp}</td>
            <td class="num">{c_pcr}</td>
            <td class="num">{c_ccr}</td>
            <td class="num">{c_ocr}</td>
            <td class="num">{c_pamt}</td>
            <td style="text-align:center;">{btn_cell}</td>
        </tr>
        """)

    # Sticky Grand Total Row with strict 1:1 metric count download links (Indian Numbering)
    gt_d_cell = make_cell_link("GRAND TOTAL", gt_m_link, gt_m_fname, is_gt=True)
    gt_m_cell = make_cell_link(format_in(total_consumers), gt_m_link, gt_m_fname, is_gt=True)
    gt_p_cell = make_cell_link(format_in(paying_consumers), gt_p_link, gt_p_fname, is_gt=True)
    gt_comp_cell = make_cell_link(f"{compliance_pct:.1f}%", gt_p_link, gt_p_fname, is_gt=True)
    gt_pcr_cell = make_cell_link(f"₹ {format_in(paid_cr, 2)} Cr", gt_p_link, gt_p_fname, is_gt=True)
    gt_ccr_cell = make_cell_link(f"₹ {format_in(ca_cr, 2)} Cr", gt_c_link, gt_c_fname, is_gt=True)
    gt_ocr_cell = make_cell_link(f"₹ {format_in(outst_cr, 2)} Cr", gt_o_link, gt_o_fname, is_gt=True)
    gt_pamt_cell = make_cell_link(format_in(total_paid, 2, prefix="₹ "), gt_p_link, gt_p_fname, is_gt=True)
    gt_btn_cell = f'<a class="action-btn action-btn-gt" href="{gt_m_link}" download="{gt_m_fname}">⬇️ Download Statewide ({format_in(total_consumers)} Accts)</a>'

    gt_row_html = f"""
    <tr class="grand-total-row">
        <td>{gt_d_cell}</td>
        <td class="num">{gt_m_cell}</td>
        <td class="num">{gt_p_cell}</td>
        <td class="num">{gt_comp_cell}</td>
        <td class="num">{gt_pcr_cell}</td>
        <td class="num">{gt_ccr_cell}</td>
        <td class="num">{gt_ocr_cell}</td>
        <td class="num">{gt_pamt_cell}</td>
        <td style="text-align:center;">{gt_btn_cell}</td>
    </tr>
    """

    discom_table_html = f"""
    <div class="table-container">
        <table class="custom-table">
            <thead>
                <tr>
                    <th>DISCOM Name</th>
                    <th class="num">Matching Consumers</th>
                    <th class="num">Paying Consumers</th>
                    <th class="num">Payment Compliance %</th>
                    <th class="num">Paid Realization (Cr)</th>
                    <th class="num">Current Assmt (Cr)</th>
                    <th class="num">Total Outstanding (Cr)</th>
                    <th class="num">Total Paid (Exact INR)</th>
                    <th style="text-align:center;">Superset Dossier Download</th>
                </tr>
            </thead>
            <tbody>
                {"".join(table_rows_html)}
                {gt_row_html}
            </tbody>
        </table>
    </div>
    """
    render_html(discom_table_html)

    # DISCOM Comparison Charts
    c1, c2 = st.columns(2)
    with c1:
        if len(discom_agg) > 0:
            fig_c = px.bar(
                discom_agg,
                x="discom",
                y=["matching_consumers", "paying_consumers"],
                barmode="group",
                title="Matching vs Paying Consumers by DISCOM",
                labels={"value": "Consumer Accounts", "variable": "Consumer Group"},
                color_discrete_sequence=["#0284c7", "#10b981"]
            )
            fig_c.update_layout(margin=dict(l=20, r=20, t=40, b=20), height=350)
            st.plotly_chart(fig_c, use_container_width=True)

    with c2:
        if len(discom_agg) > 0:
            discom_agg["Paid_Cr"] = (discom_agg["total_paid_amt"] / 1e7).round(2)
            discom_agg["CA_Cr"] = (discom_agg["current_assessment"] / 1e7).round(2)
            discom_agg["Outst_Cr"] = (discom_agg["total_outstanding"] / 1e7).round(2)
            fig_f = px.bar(
                discom_agg,
                x="discom",
                y=["Paid_Cr", "CA_Cr", "Outst_Cr"],
                barmode="group",
                title="Financial Metrics by DISCOM (₹ in Crores)",
                labels={"value": "Amount (₹ Crores)", "variable": "Financial Dimension"},
                color_discrete_sequence=["#10b981", "#0284c7", "#ef4444"]
            )
            fig_f.update_layout(margin=dict(l=20, r=20, t=40, b=20), height=350)
            st.plotly_chart(fig_f, use_container_width=True)

# ----------------- TAB 2: DIVISION HIERARCHY BREAKDOWN & SUPERSET DOSSIERS -----------------
with tab2:
    st.subheader("Division Hierarchy Breakdown & Superset Dossier Downloads")
    st.caption("Every division row features in-cell download hyperlinks on the Division Code, Division Name, and Matching Count to download the verified superset consumer dossier.")

    div_agg = df_filtered.groupby(
        ["discom", "zone", "circle", "division_code", "division_name", "district"], 
        as_index=False
    ).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    }).sort_values(by=["discom", "zone", "circle", "division_code"])

    # Search filter inside division table
    search_q = st.text_input("🔍 Quick Search Divisions (Type division name, code, circle, or district):", "").strip().lower()
    if search_q:
        div_agg = div_agg[
            div_agg["division_code"].str.lower().str.contains(search_q, na=False) |
            div_agg["division_name"].str.lower().str.contains(search_q, na=False) |
            div_agg["circle"].str.lower().str.contains(search_q, na=False) |
            div_agg["zone"].str.lower().str.contains(search_q, na=False) |
            div_agg["district"].str.lower().str.contains(search_q, na=False)
        ]

    st.write(f"Showing **{format_in(len(div_agg))}** matching divisions:")

    # Build HTML table for division rows using fast itertuples
    div_rows_html = []
    for row in div_agg.itertuples(index=False):
        d_discom = str(row.discom)
        d_zone = str(row.zone)
        d_circle = str(row.circle)
        d_code = str(row.division_code)
        d_name = str(row.division_name)
        d_dist = str(row.district)
        m_cnt = int(row.matching_consumers)
        p_cnt = int(row.paying_consumers)
        p_amt = float(row.total_paid_amt)
        c_amt = float(row.current_assessment)
        o_amt = float(row.total_outstanding)
        comp = (p_cnt / m_cnt * 100) if m_cnt > 0 else 0.0

        p_cr = p_amt / 1e7
        c_cr = c_amt / 1e7
        o_cr = o_amt / 1e7

        # Strict 1:1 metric count download links on EVERY cell
        m_link = f"app/static/{d_code}_matching.csv.gz"
        m_fname = f"{d_code}_matching_{m_cnt}_consumers.csv.gz"
        p_link = f"app/static/{d_code}_paying.csv.gz"
        p_fname = f"{d_code}_paying_{p_cnt}_consumers.csv.gz"
        c_link = f"app/static/{d_code}_ca.csv.gz"
        c_fname = f"{d_code}_ca_consumers.csv.gz"
        o_link = f"app/static/{d_code}_outstanding.csv.gz"
        o_fname = f"{d_code}_outstanding_consumers.csv.gz"

        c_discom = make_cell_link(d_discom, m_link, m_fname)
        c_zone = make_cell_link(d_zone, m_link, m_fname)
        c_circle = make_cell_link(d_circle, m_link, m_fname)
        c_code = make_cell_link(d_code, m_link, m_fname)
        c_name = make_cell_link(html.escape(d_name), m_link, m_fname)
        c_dist = make_cell_link(d_dist, m_link, m_fname)
        c_mcnt = make_cell_link(format_in(m_cnt), m_link, m_fname, is_numeric=True)
        c_pcnt = make_cell_link(format_in(p_cnt), p_link, p_fname, is_numeric=True)
        c_comp = make_cell_link(f"{comp:.1f}%", p_link, p_fname, is_numeric=True)
        c_pcr = make_cell_link(f"₹ {format_in(p_cr, 2)} Cr", p_link, p_fname, is_numeric=True, custom_style="color:#059669 !important;")
        c_ccr = make_cell_link(f"₹ {format_in(c_cr, 2)} Cr", c_link, c_fname, is_numeric=True, custom_style="color:#0284c7 !important;")
        c_ocr = make_cell_link(f"₹ {format_in(o_cr, 2)} Cr", o_link, o_fname, is_numeric=True, custom_style="color:#dc2626 !important;")
        btn_cell = f'<a class="action-btn" href="{m_link}" download="{m_fname}">⬇️ Download {d_code} ({format_in(m_cnt)} Accts)</a>'

        div_rows_html.append(f"""
        <tr>
            <td>{c_discom}</td>
            <td>{c_zone}</td>
            <td>{c_circle}</td>
            <td>{c_code}</td>
            <td>{c_name}</td>
            <td>{c_dist}</td>
            <td class="num">{c_mcnt}</td>
            <td class="num">{c_pcnt}</td>
            <td class="num">{c_comp}</td>
            <td class="num">{c_pcr}</td>
            <td class="num">{c_ccr}</td>
            <td class="num">{c_ocr}</td>
            <td style="text-align:center;">{btn_cell}</td>
        </tr>
        """)

    # Sticky Grand Total Row for Divisions with strict 1:1 metric count download links (Indian Numbering)
    gt_div_d_cell = make_cell_link("ALL", gt_m_link, gt_m_fname, is_gt=True)
    gt_div_z_cell = make_cell_link("STATEWIDE", gt_m_link, gt_m_fname, is_gt=True)
    gt_div_c_cell = make_cell_link("STATEWIDE", gt_m_link, gt_m_fname, is_gt=True)
    gt_div_code_cell = make_cell_link("GRAND TOTAL", gt_m_link, gt_m_fname, is_gt=True)
    gt_div_name = make_cell_link(f"STATEWIDE TOTAL ({format_in(len(div_agg))} DIVISIONS)", gt_m_link, gt_m_fname, is_gt=True)
    gt_div_dist_cell = make_cell_link("ALL DISTRICTS", gt_m_link, gt_m_fname, is_gt=True)
    gt_div_m_cell = make_cell_link(format_in(total_consumers), gt_m_link, gt_m_fname, is_gt=True)
    gt_div_p_cell = make_cell_link(format_in(paying_consumers), gt_p_link, gt_p_fname, is_gt=True)
    gt_div_comp = make_cell_link(f"{compliance_pct:.1f}%", gt_p_link, gt_p_fname, is_gt=True)
    gt_div_pcr = make_cell_link(f"₹ {format_in(paid_cr, 2)} Cr", gt_p_link, gt_p_fname, is_gt=True)
    gt_div_ccr = make_cell_link(f"₹ {format_in(ca_cr, 2)} Cr", gt_c_link, gt_c_fname, is_gt=True)
    gt_div_ocr = make_cell_link(f"₹ {format_in(outst_cr, 2)} Cr", gt_o_link, gt_o_fname, is_gt=True)
    gt_div_btn = f'<a class="action-btn action-btn-gt" href="{gt_m_link}" download="{gt_m_fname}">⬇️ Download Statewide ({format_in(total_consumers)} Accts)</a>'

    gt_div_row_html = f"""
    <tr class="grand-total-row">
        <td>{gt_div_d_cell}</td>
        <td>{gt_div_z_cell}</td>
        <td>{gt_div_c_cell}</td>
        <td>{gt_div_code_cell}</td>
        <td>{gt_div_name}</td>
        <td>{gt_div_dist_cell}</td>
        <td class="num">{gt_div_m_cell}</td>
        <td class="num">{gt_div_p_cell}</td>
        <td class="num">{gt_div_comp}</td>
        <td class="num">{gt_div_pcr}</td>
        <td class="num">{gt_div_ccr}</td>
        <td class="num">{gt_div_ocr}</td>
        <td style="text-align:center;">{gt_div_btn}</td>
    </tr>
    """

    div_table_html = f"""
    <div class="table-container">
        <table class="custom-table">
            <thead>
                <tr>
                    <th>DISCOM</th>
                    <th>Zone Name</th>
                    <th>Circle Name</th>
                    <th>Division Code</th>
                    <th>Division Name</th>
                    <th>District</th>
                    <th class="num">Matching Consumers</th>
                    <th class="num">Paying Consumers</th>
                    <th class="num">Compliance %</th>
                    <th class="num">Paid (₹ Cr)</th>
                    <th class="num">CA (₹ Cr)</th>
                    <th class="num">Outst (₹ Cr)</th>
                    <th style="text-align:center;">Superset Dossier Download</th>
                </tr>
            </thead>
            <tbody>
                {"".join(div_rows_html)}
                {gt_div_row_html}
            </tbody>
        </table>
    </div>
    """
    render_html(div_table_html)

    # Summary table export button
    st.markdown("---")
    c_exp1, c_exp2 = st.columns([2, 1])
    with c_exp1:
        st.write("##### 📄 Export Current Summary Table:")
        st.caption("Download the hierarchy breakdown table shown above with all filtered columns and summary metrics.")
    with c_exp2:
        csv_exp = div_agg.to_csv(index=False).encode('utf-8')
        st.download_button(
            "⬇️ Download Filtered Division Summary (CSV)",
            data=csv_exp,
            file_name="filtered_division_hierarchy_summary.csv",
            mime="text/csv",
            use_container_width=True
        )

# ----------------- TAB 3: CATEGORY & SUPPLY TYPE WITH GRAND TOTAL -----------------
with tab3:
    st.subheader("Multi-Dimensional Breakdowns (with Grand Total Rows)")
    st.caption("All financial values and consumer counts are fully visible with exact precision and bold Grand Total rows.")

    col_a, col_b = st.columns(2)
    with col_a:
        st.write("##### ⚡ Load Category Breakdown:")
        load_agg = df_filtered.groupby("load_category", as_index=False).agg({
            "matching_consumers": "sum",
            "paying_consumers": "sum",
            "total_paid_amt": "sum",
            "current_assessment": "sum",
            "total_outstanding": "sum"
        }).sort_values(by="matching_consumers", ascending=False)

        load_rows_html = []
        for row in load_agg.itertuples(index=False):
            l_cat = str(row.load_category)
            m_cnt = int(row.matching_consumers)
            p_cnt = int(row.paying_consumers)
            p_amt = float(row.total_paid_amt) / 1e7
            c_amt = float(row.current_assessment) / 1e7
            o_amt = float(row.total_outstanding) / 1e7
            comp = (p_cnt / m_cnt * 100) if m_cnt > 0 else 0.0

            slug = load_range_slug(l_cat)
            m_url = f"app/static/{slug}_matching.csv.gz"
            m_fname = f"{slug}_matching_{m_cnt}_consumers.csv.gz"
            p_url = f"app/static/{slug}_paying.csv.gz"
            p_fname = f"{slug}_paying_{p_cnt}_consumers.csv.gz"
            c_url = f"app/static/{slug}_ca.csv.gz"
            c_fname = f"{slug}_ca_consumers.csv.gz"
            o_url = f"app/static/{slug}_outstanding.csv.gz"
            o_fname = f"{slug}_outstanding_consumers.csv.gz"

            c_cat = make_cell_link(f"<b>{l_cat}</b>", m_url, m_fname)
            c_mcnt = make_cell_link(format_in(m_cnt), m_url, m_fname, is_numeric=True)
            c_pcnt = make_cell_link(format_in(p_cnt), p_url, p_fname, is_numeric=True)
            c_comp = make_cell_link(f"{comp:.1f}%", p_url, p_fname, is_numeric=True)
            c_pamt = make_cell_link(f"₹ {format_in(p_amt, 2)} Cr", p_url, p_fname, is_numeric=True, custom_style="color:#059669 !important;")
            c_camt = make_cell_link(f"₹ {format_in(c_amt, 2)} Cr", c_url, c_fname, is_numeric=True, custom_style="color:#0284c7 !important;")
            c_oamt = make_cell_link(f"₹ {format_in(o_amt, 2)} Cr", o_url, o_fname, is_numeric=True, custom_style="color:#dc2626 !important;")

            load_rows_html.append(f"""
            <tr>
                <td>{c_cat}</td>
                <td class="num">{c_mcnt}</td>
                <td class="num">{c_pcnt}</td>
                <td class="num">{c_comp}</td>
                <td class="num">{c_pamt}</td>
                <td class="num">{c_camt}</td>
                <td class="num">{c_oamt}</td>
            </tr>
            """)

        load_gt_html = f"""
        <tr class="grand-total-row">
            <td>{make_cell_link("GRAND TOTAL", gt_m_link, gt_m_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(format_in(total_consumers), gt_m_link, gt_m_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(format_in(paying_consumers), gt_p_link, gt_p_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(f"{compliance_pct:.1f}%", gt_p_link, gt_p_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(f"₹ {format_in(paid_cr, 2)} Cr", gt_p_link, gt_p_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(f"₹ {format_in(ca_cr, 2)} Cr", gt_c_link, gt_c_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(f"₹ {format_in(outst_cr, 2)} Cr", gt_o_link, gt_o_fname, is_gt=True)}</td>
        </tr>
        """

        load_table_html = f"""
        <div class="table-container" style="max-height: 380px;">
            <table class="custom-table">
                <thead>
                    <tr>
                        <th>Load Category</th>
                        <th class="num">Matching Consumers</th>
                        <th class="num">Paying Consumers</th>
                        <th class="num">Compliance %</th>
                        <th class="num">Paid (₹ Cr)</th>
                        <th class="num">CA (₹ Cr)</th>
                        <th class="num">Outst (₹ Cr)</th>
                    </tr>
                </thead>
                <tbody>
                    {"".join(load_rows_html)}
                    {load_gt_html}
                </tbody>
            </table>
        </div>
        """
        render_html(load_table_html)

    with col_b:
        st.write("##### 🔌 Connection Status (CON_STATUS) Breakdown:")
        cs_agg = df_filtered.groupby("con_status", as_index=False).agg({
            "matching_consumers": "sum",
            "paying_consumers": "sum",
            "total_paid_amt": "sum",
            "total_outstanding": "sum"
        }).sort_values(by="matching_consumers", ascending=False)

        cs_rows_html = []
        for row in cs_agg.itertuples(index=False):
            cs_val = str(row.con_status)
            m_cnt = int(row.matching_consumers)
            p_cnt = int(row.paying_consumers)
            p_amt = float(row.total_paid_amt) / 1e7
            o_amt = float(row.total_outstanding) / 1e7
            comp = (p_cnt / m_cnt * 100) if m_cnt > 0 else 0.0

            c_cs = make_cell_link(f"<b>{cs_val}</b>", gt_m_link, gt_m_fname)
            c_mcnt = make_cell_link(format_in(m_cnt), gt_m_link, gt_m_fname, is_numeric=True)
            c_pcnt = make_cell_link(format_in(p_cnt), gt_p_link, gt_p_fname, is_numeric=True)
            c_comp = make_cell_link(f"{comp:.1f}%", gt_p_link, gt_p_fname, is_numeric=True)
            c_pamt = make_cell_link(f"₹ {format_in(p_amt, 2)} Cr", gt_p_link, gt_p_fname, is_numeric=True, custom_style="color:#059669 !important;")
            c_oamt = make_cell_link(f"₹ {format_in(o_amt, 2)} Cr", gt_o_link, gt_o_fname, is_numeric=True, custom_style="color:#dc2626 !important;")

            cs_rows_html.append(f"""
            <tr>
                <td>{c_cs}</td>
                <td class="num">{c_mcnt}</td>
                <td class="num">{c_pcnt}</td>
                <td class="num">{c_comp}</td>
                <td class="num">{c_pamt}</td>
                <td class="num">{c_oamt}</td>
            </tr>
            """)

        cs_gt_html = f"""
        <tr class="grand-total-row">
            <td>{make_cell_link("GRAND TOTAL", gt_m_link, gt_m_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(format_in(total_consumers), gt_m_link, gt_m_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(format_in(paying_consumers), gt_p_link, gt_p_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(f"{compliance_pct:.1f}%", gt_p_link, gt_p_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(f"₹ {format_in(paid_cr, 2)} Cr", gt_p_link, gt_p_fname, is_gt=True)}</td>
            <td class="num">{make_cell_link(f"₹ {format_in(outst_cr, 2)} Cr", gt_o_link, gt_o_fname, is_gt=True)}</td>
        </tr>
        """

        cs_table_html = f"""
        <div class="table-container" style="max-height: 380px;">
            <table class="custom-table">
                <thead>
                    <tr>
                        <th>Status Code</th>
                        <th class="num">Matching Consumers</th>
                        <th class="num">Paying Consumers</th>
                        <th class="num">Compliance %</th>
                        <th class="num">Paid (₹ Cr)</th>
                        <th class="num">Outst (₹ Cr)</th>
                    </tr>
                </thead>
                <tbody>
                    {"".join(cs_rows_html)}
                    {cs_gt_html}
                </tbody>
            </table>
        </div>
        """
        render_html(cs_table_html)

    st.markdown("---")
    st.write("##### 🏭 Top Supply Types Breakdown (with Grand Total):")
    st_agg = df_filtered.groupby("supply_type", as_index=False).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    }).sort_values(by="matching_consumers", ascending=False).head(30)

    st_rows_html = []
    for row in st_agg.itertuples(index=False):
        st_code = str(row.supply_type)
        m_cnt = int(row.matching_consumers)
        p_cnt = int(row.paying_consumers)
        p_amt = float(row.total_paid_amt) / 1e7
        c_amt = float(row.current_assessment) / 1e7
        o_amt = float(row.total_outstanding) / 1e7
        comp = (p_cnt / m_cnt * 100) if m_cnt > 0 else 0.0

        c_st = make_cell_link(f"<b>{st_code}</b>", gt_m_link, gt_m_fname)
        c_mcnt = make_cell_link(format_in(m_cnt), gt_m_link, gt_m_fname, is_numeric=True)
        c_pcnt = make_cell_link(format_in(p_cnt), gt_p_link, gt_p_fname, is_numeric=True)
        c_comp = make_cell_link(f"{comp:.1f}%", gt_p_link, gt_p_fname, is_numeric=True)
        c_pamt = make_cell_link(f"₹ {format_in(p_amt, 2)} Cr", gt_p_link, gt_p_fname, is_numeric=True, custom_style="color:#059669 !important;")
        c_camt = make_cell_link(f"₹ {format_in(c_amt, 2)} Cr", gt_c_link, gt_c_fname, is_numeric=True, custom_style="color:#0284c7 !important;")
        c_oamt = make_cell_link(f"₹ {format_in(o_amt, 2)} Cr", gt_o_link, gt_o_fname, is_numeric=True, custom_style="color:#dc2626 !important;")

        st_rows_html.append(f"""
        <tr>
            <td>{c_st}</td>
            <td class="num">{c_mcnt}</td>
            <td class="num">{c_pcnt}</td>
            <td class="num">{c_comp}</td>
            <td class="num">{c_pamt}</td>
            <td class="num">{c_camt}</td>
            <td class="num">{c_oamt}</td>
        </tr>
        """)

    st_gt_html = f"""
    <tr class="grand-total-row">
        <td>{make_cell_link("GRAND TOTAL (ALL SUPPLY TYPES)", gt_m_link, gt_m_fname, is_gt=True)}</td>
        <td class="num">{make_cell_link(format_in(total_consumers), gt_m_link, gt_m_fname, is_gt=True)}</td>
        <td class="num">{make_cell_link(format_in(paying_consumers), gt_p_link, gt_p_fname, is_gt=True)}</td>
        <td class="num">{make_cell_link(f"{compliance_pct:.1f}%", gt_p_link, gt_p_fname, is_gt=True)}</td>
        <td class="num">{make_cell_link(f"₹ {format_in(paid_cr, 2)} Cr", gt_p_link, gt_p_fname, is_gt=True)}</td>
        <td class="num">{make_cell_link(f"₹ {format_in(ca_cr, 2)} Cr", gt_c_link, gt_c_fname, is_gt=True)}</td>
        <td class="num">{make_cell_link(f"₹ {format_in(outst_cr, 2)} Cr", gt_o_link, gt_o_fname, is_gt=True)}</td>
    </tr>
    """

    st_table_html = f"""
    <div class="table-container" style="max-height: 480px;">
        <table class="custom-table">
            <thead>
                <tr>
                    <th>Supply Type Code</th>
                    <th class="num">Matching Consumers</th>
                    <th class="num">Paying Consumers</th>
                    <th class="num">Compliance %</th>
                    <th class="num">Paid (₹ Cr)</th>
                    <th class="num">CA (₹ Cr)</th>
                    <th class="num">Outst (₹ Cr)</th>
                </tr>
            </thead>
            <tbody>
                {"".join(st_rows_html)}
                {st_gt_html}
            </tbody>
        </table>
    </div>
    """
    render_html(st_table_html)

    st.markdown("---")
    st.write("##### 🔄 Billing Cycle (`BILL_CYC_CD`) & Derived Flag Breakdowns:")

    def _render_dim_breakdown(col_name, heading, col_label, max_h=300):
        st.write(f"**{heading}**")
        agg = df_filtered.groupby(col_name, as_index=False).agg({
            "matching_consumers": "sum",
            "paying_consumers": "sum",
            "total_paid_amt": "sum",
            "current_assessment": "sum",
            "total_outstanding": "sum"
        }).sort_values(by="matching_consumers", ascending=False)
        rows_html = []
        for row in agg.itertuples(index=False):
            val = html.escape(str(getattr(row, col_name)))
            m_cnt = int(row.matching_consumers)
            p_cnt = int(row.paying_consumers)
            p_amt = float(row.total_paid_amt) / 1e7
            c_amt = float(row.current_assessment) / 1e7
            o_amt = float(row.total_outstanding) / 1e7
            comp = (p_cnt / m_cnt * 100) if m_cnt > 0 else 0.0
            rows_html.append(f"""
            <tr>
                <td><b>{val}</b></td>
                <td class="num">{format_in(m_cnt)}</td>
                <td class="num">{format_in(p_cnt)}</td>
                <td class="num">{comp:.1f}%</td>
                <td class="num" style="color:#059669;">₹ {format_in(p_amt, 2)} Cr</td>
                <td class="num" style="color:#0284c7;">₹ {format_in(c_amt, 2)} Cr</td>
                <td class="num" style="color:#dc2626;">₹ {format_in(o_amt, 2)} Cr</td>
            </tr>
            """)
        gt_html = f"""
        <tr class="grand-total-row">
            <td>GRAND TOTAL</td>
            <td class="num">{format_in(total_consumers)}</td>
            <td class="num">{format_in(paying_consumers)}</td>
            <td class="num">{compliance_pct:.1f}%</td>
            <td class="num">₹ {format_in(paid_cr, 2)} Cr</td>
            <td class="num">₹ {format_in(ca_cr, 2)} Cr</td>
            <td class="num">₹ {format_in(outst_cr, 2)} Cr</td>
        </tr>
        """
        render_html(f"""
        <div class="table-container" style="max-height: {max_h}px;">
            <table class="custom-table">
                <thead>
                    <tr>
                        <th>{col_label}</th>
                        <th class="num">Matching</th>
                        <th class="num">Paying</th>
                        <th class="num">Comp %</th>
                        <th class="num">Paid (₹ Cr)</th>
                        <th class="num">CA (₹ Cr)</th>
                        <th class="num">Outst (₹ Cr)</th>
                    </tr>
                </thead>
                <tbody>
                    {"".join(rows_html)}
                    {gt_html}
                </tbody>
            </table>
        </div>
        """)

    f_col1, f_col2 = st.columns(2)
    with f_col1:
        _render_dim_breakdown("bill_cyc_cd", "Billing Cycle (BILL_CYC_CD):", "BILL_CYC_CD", max_h=340)
        _render_dim_breakdown("ca_rule_valid", "Current Assessment Rule (0 ≤ CA ≤ LOAD_KW × ₹10,000):", "CA Rule Valid")
        _render_dim_breakdown("billed_flag", "Billed Flag (LAST_BILL_DATE in Master Month/Year):", "Billed Flag")
    with f_col2:
        _render_dim_breakdown("inf_bill", "Infructuous Bill Flag (INF_BILL):", "INF_BILL", max_h=340)
        _render_dim_breakdown("smart_meter_flag", "Smart Meter Flag (CMPRESYS_CODE contains 'MD'):", "Smart Meter")
        _render_dim_breakdown("oa_config_flag", "OA Config Flag (MTR_CONFIG_TY_CD contains 'OA'):", "OA Config")

# ----------------- TAB 4: EXTRACTION CRITERIA & METHODOLOGY -----------------
with tab4:
    st.subheader("Operational, Regulatory & Analytical Specifications")
    active_master_label = st.session_state.get("master_data_dir") or run_meta.get("master_data_dir") or "user-selected master data folder"
    st.markdown(f"This platform rigorously evaluates the complete **{billing_badge}** UPPCL master billing registers (`{active_master_label}`):")
    st.markdown(r"""
    ### 1. Extraction Criteria
    1. **Operational Status (`OPR_FLG == 'Y'`):**
       - Captures energized and active electrical connections across all 5 DISCOMs.
    2. **Converted Contracted Load (`LOAD >= 5 KW`):**
       - Applies `CEIL` to raw `LOAD`, multiplies by unit factor (`KW × 1.0`, `KVA × 0.9`, `BHP × 0.746`), and applies `CEIL` again (no conventional rounding).
       - Excludes zero, negative, missing-unit, or invalid loads (`Unknown/Invalid`).
       - All billing cycles (`MRI`, `HV`, `SBM`, `QB01`, `MD01`, `MD03`, etc.) are retained during extraction.

    ### 2. Interactive Contextual Filters (13 Omnidirectional Checkboxes)
    - **Administrative Hierarchy:** `DISCOM`, `Zone`, `Circle`, `Division`
    - **Load Range:** `5-9 KW`, `10-24 KW`, `25-50 KW`, `Above 50 KW`
    - **Supply Type (`SUPPLY_TYPE`)** & **Connection Status (`CON_STATUS`)**
    - **Billing Cycle (`BILL_CYC_CD`)** — moved from extraction criterion to interactive filter
    - **Infructuous Bill Flag (`INF_BILL`)** — interactive filter
    - **Current Assessment Rule (`YES` / `NO`):** `0 <= CURRENT_ASSESSMENT <= LOAD_KW × ₹10,000/Month`
    - **Smart Meter Flag (`YES` / `NO`):** `YES` if `CMPRESYS_CODE` contains `MD` (case-insensitive)
    - **Billed Flag (`Billed` / `Unbilled`):** `Billed` if `LAST_BILL_DATE` falls within Master Month & Year
    - **OA Config Flag (`YES` / `NO`):** `YES` if `MTR_CONFIG_TY_CD` contains `OA` (case-insensitive)

    ### 3. Additional Derived Columns (in Superset Consumer Dossiers)
    - **Paid Flag:** `Paid` if `TOTAL_PAY_AMT > 0`, else `Unpaid`.
    - **Tariff Category:** Precedence-ordered mapping from `SUPPLY_TYPE` (`LMV-10`, `LMV-11`, `LMV-1`..`LMV-9`, `HV-1`..`HV-4`, `Unknown`).
    - **Converted Load (KW)** & **Load Range** from `LOAD` and `LOAD_UNIT`.

    ### 4. Financial Metrics
    - **Total Paid Realization (`TOTAL_PAY_AMT`):** Sum of all payment receipts realized during the selected billing cycle.
    - **Current Assessment (`CURRENT_ASSESSMENT`):** Controlled interactively by `INF_BILL` and `CA Rule (YES/NO)` filters.
    - **Total Cumulative Outstanding (`TOTAL_OUTSTANDING`):** Net cumulative ledger dues and arrears owed by consumers.

    ### 5. Administrative Mapping & Superset Consumer Dossiers
    - Administrative hierarchy mapped using authoritative reference `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx` (`Major Divisions` sheet).
    - Each division dossier contains the raw master billing columns prepended with 16 administrative and derived columns (totaling 170 columns for standard 154-column raw registers).
    """)
