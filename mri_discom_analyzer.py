#!/usr/bin/env python3
r"""
MRI Analysis - Master Billing Data Processor (All Billing Cycles with Superset Dossiers)
Author: santosh-mvvnl
Repository: MRI Analysis

Purpose:
  Reads compressed master billing data (.csv.gz) across UP DISCOMs
  (DVVNL, KESCO, MVVNL, PuVVNL, PVVNL) and generates DISCOM, Division,
  Multi-Dimensional Sliced summaries, and Division-wise Consumer Dossiers
  based on the following extraction criteria:
    - OPR_FLG == 'Y' (Operational active consumer accounts)
    - LOAD >= 5 kW (converted via CEIL and unit factor: KW*1.0, KVA*0.9, BHP*0.746)
    - Derived Filter Dimensions:
        * LOAD_RANGE (5-9 KW, 10-24 KW, 25-50 KW, Above 50 KW)
        * SUPPLY_TYPE & TARIFF_CATEGORY
        * CON_STATUS
        * BILL_CYC_CD (all billing cycles retained; used as interactive filter)
        * INF_BILL (used as interactive filter)
        * CA_RULE_VALID (YES/NO for 0 <= CURRENT_ASSESSMENT <= LOAD_KW * Rs 10,000/Month)
        * SMART_METER_FLAG (YES/NO from CMPRESYS_CODE containing 'MD')
        * BILLED_FLAG (Billed/Unbilled from LAST_BILL_DATE vs master month/year)
        * PAID_FLAG (Paid/Unpaid from TOTAL_PAY_AMT > 0)
        * OA_CONFIG_FLAG (YES/NO from MTR_CONFIG_TY_CD containing 'OA')
    - Paid Amount is taken from TOTAL_PAY_AMT
    - Total Outstanding: sum of TOTAL_OUTSTANDING
    - Mapped with D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx (Major Divisions)
    - Exports complete superset consumer dossiers (154 raw + 16 administrative/derived columns)
"""

import os
import re
import sys
import glob
import gzip
import csv
import json
import math
import time
import shutil
import argparse
from datetime import datetime
from typing import Any, Optional, Tuple
import pandas as pd
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import defaultdict

DEFAULT_MAPPING_FILE = r"D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx"
DISCOMS = ["DVVNL", "KESCO", "MVVNL", "PuVVNL", "PVVNL"]
DEFAULT_RATE_PER_KW = 10000.0  # Rs. 10,000 / kW / Month

MONTH_ABBR_MAP = {
    "JAN": ("January", "01"), "FEB": ("February", "02"), "MAR": ("March", "03"),
    "APR": ("April", "04"), "MAY": ("May", "05"), "JUN": ("June", "06"),
    "JUL": ("July", "07"), "AUG": ("August", "08"), "SEP": ("September", "09"),
    "OCT": ("October", "10"), "NOV": ("November", "11"), "DEC": ("December", "12"),
}
MONTH_SHORT_TO_NUM = {k: v[1] for k, v in MONTH_ABBR_MAP.items()}

LOAD_RANGE_SLUGS = {
    "5-9 KW": "5_9_KW",
    "10-24 KW": "10_24_KW",
    "25-50 KW": "25_50_KW",
    "Above 50 KW": "Above_50_KW",
}


# ----------------- DERIVED COLUMN TRANSFORMATIONS (SECTION 3) -----------------

def derive_billed_flag(last_bill_date_str: str, master_month: str, master_year: str) -> str:
    """
    3.1 Billed Flag:
    - Billed: If LAST_BILL_DATE falls within the selected Master Month and Master Year.
    - Unbilled: Otherwise (blank, invalid, or outside month/year).
    """
    if not last_bill_date_str or pd.isna(last_bill_date_str):
        return "Unbilled"
    if not master_month or not master_year:
        return "Unbilled"
    s = str(last_bill_date_str).strip().upper()
    if not s or s in ("-", "NAN", "NULL", "NONE"):
        return "Unbilled"

    try:
        m_target_num = f"{int(master_month):02d}"
    except (ValueError, TypeError):
        return "Unbilled"
    m_target_short = [k for k, v in MONTH_SHORT_TO_NUM.items() if v == m_target_num]
    m_short = m_target_short[0] if m_target_short else ""
    y_target = str(master_year).strip()
    y_short = y_target[-2:]

    # Match format like DD-MMM-YYYY (e.g. 05-OCT-2026)
    match_dmy = re.search(r'(\d{1,2})[-/ ]([A-Z]{3})[-/ ](\d{2,4})', s)
    if match_dmy:
        d_mon = match_dmy.group(2)
        d_yr = match_dmy.group(3)
        if len(d_yr) == 2:
            yr_match = (d_yr == y_short)
        else:
            yr_match = (d_yr == y_target)
        if d_mon == m_short and yr_match:
            return "Billed"
        return "Unbilled"

    # Match format like YYYY-MM-DD
    match_num = re.search(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', s)
    if match_num:
        d_yr = match_num.group(1)
        d_mon = f"{int(match_num.group(2)):02d}"
        if d_yr == y_target and d_mon == m_target_num:
            return "Billed"
        return "Unbilled"

    # Match format like DD-MM-YYYY
    match_num2 = re.search(r'(\d{1,2})[-/](\d{1,2})[-/](\d{4})', s)
    if match_num2:
        d_mon = f"{int(match_num2.group(2)):02d}"
        d_yr = match_num2.group(3)
        if d_yr == y_target and d_mon == m_target_num:
            return "Billed"
        return "Unbilled"

    return "Unbilled"


def derive_paid_flag(total_pay_amt_val: Any) -> str:
    """
    3.2 Paid Flag:
    - Paid: If TOTAL_PAY_AMT > 0.
    - Unpaid: If TOTAL_PAY_AMT <= 0, blank, or null.
    """
    if total_pay_amt_val is None or pd.isna(total_pay_amt_val):
        return "Unpaid"
    try:
        val = float(total_pay_amt_val)
        return "Paid" if val > 0 else "Unpaid"
    except (ValueError, TypeError):
        return "Unpaid"


def derive_tariff_category(supply_type_val: Any) -> str:
    """
    3.3 Tariff Category:
    Evaluated with strict precedence:
    - LMV-10: Starts with 10 and length is exactly 3
    - LMV-11: Starts with 11 and length is exactly 3
    - LMV-1: Starts with 1, exactly 2 characters, numeric
    - LMV-2..LMV-9: Starts with 2..9
    - HV-1..HV-4: Starts with H1..H4 (case-insensitive)
    - Unknown: Otherwise
    """
    if supply_type_val is None or pd.isna(supply_type_val):
        return "Unknown"
    st = str(supply_type_val).strip().upper()
    if not st:
        return "Unknown"

    # Precedence rule: check 10 and 11 first
    if st.startswith("10") and len(st) == 3:
        return "LMV-10"
    if st.startswith("11") and len(st) == 3:
        return "LMV-11"
    if st.startswith("1") and len(st) == 2 and st.isdigit():
        return "LMV-1"

    if st.startswith("2"):
        return "LMV-2"
    if st.startswith("3"):
        return "LMV-3"
    if st.startswith("4"):
        return "LMV-4"
    if st.startswith("5"):
        return "LMV-5"
    if st.startswith("6"):
        return "LMV-6"
    if st.startswith("7"):
        return "LMV-7"
    if st.startswith("8"):
        return "LMV-8"
    if st.startswith("9"):
        return "LMV-9"

    if st.startswith("H1"):
        return "HV-1"
    if st.startswith("H2"):
        return "HV-2"
    if st.startswith("H3"):
        return "HV-3"
    if st.startswith("H4"):
        return "HV-4"

    return "Unknown"


def derive_oa_config(mtr_config_ty_cd: Any) -> str:
    """
    3.4 OA Configuration Flag:
    - YES: If MTR_CONFIG_TY_CD contains substring 'OA' (case-insensitive).
    - NO: Otherwise.
    """
    if mtr_config_ty_cd is None or pd.isna(mtr_config_ty_cd):
        return "NO"
    s = str(mtr_config_ty_cd).strip().upper()
    return "YES" if "OA" in s else "NO"


def derive_smart_meter_flag(cmpresys_cd: Any) -> str:
    """
    3.5 Smart Meter Flag:
    - YES: If CMPRESYS_CODE contains substring 'MD' (case-insensitive).
    - NO: Otherwise.
    """
    if cmpresys_cd is None or pd.isna(cmpresys_cd):
        return "NO"
    s = str(cmpresys_cd).strip().upper()
    return "YES" if "MD" in s else "NO"


def convert_load_kw_and_range(load_val: Any, unit_val: Any) -> Tuple[Optional[int], str]:
    """
    3.6 Load Conversion and Load Range:
    Rules:
    - Apply CEIL to original LOAD to obtain next whole number.
    - Identify original unit from LOAD_UNIT:
      - KW: LOAD * 1.0
      - KVA: LOAD * 0.9
      - BHP: LOAD * 0.746
    - Apply CEIL to converted load to obtain next whole number.
    - Do not round off using conventional rounding.
    - Example: 5.2 KVA -> CEIL(5.2)*0.9 = 6*0.9 = 5.4 -> CEIL(5.4) = 6 KW.
    - Example: 10.5 BHP -> CEIL(10.5)*0.746 = 11*0.746 = 8.206 -> CEIL(8.206) = 9 KW.
    - Unknown/Invalid for 0, negative, missing unit, or invalid loads.
    """
    if load_val is None or pd.isna(load_val) or unit_val is None or pd.isna(unit_val):
        return None, "Unknown/Invalid"

    try:
        raw_load = float(load_val)
    except (ValueError, TypeError):
        return None, "Unknown/Invalid"

    if raw_load <= 0:
        return None, "Unknown/Invalid"

    unit = str(unit_val).strip().upper()
    ceil_orig = math.ceil(raw_load)

    if unit == "KW":
        converted = float(ceil_orig)
    elif unit == "KVA":
        converted = ceil_orig * 0.9
    elif unit == "BHP":
        converted = ceil_orig * 0.746
    else:
        return None, "Unknown/Invalid"

    load_kw = math.ceil(converted)

    if 1 <= load_kw <= 4:
        rng = "1-4 KW"
    elif 5 <= load_kw <= 9:
        rng = "5-9 KW"
    elif 10 <= load_kw <= 24:
        rng = "10-24 KW"
    elif 25 <= load_kw <= 50:
        rng = "25-50 KW"
    elif load_kw > 50:
        rng = "Above 50 KW"
    else:
        rng = "Unknown/Invalid"

    return load_kw, rng


def infer_file_month_year(file_name: str, fallback_dir: str = "") -> Tuple[str, str]:
    """Infer (MM, YYYY) authentically from source filename or parent folder name."""
    m = re.search(r"_(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[_-]?(\d{4})", file_name, re.IGNORECASE)
    if m:
        return MONTH_SHORT_TO_NUM[m.group(1).upper()], m.group(2)
    if fallback_dir:
        folder_name = os.path.basename(os.path.normpath(fallback_dir))
        m_dir = re.match(r"^(0[1-9]|1[0-2])(\d{4})$", folder_name)
        if m_dir:
            return m_dir.group(1), m_dir.group(2)
    return "", ""


def choose_master_data_folder(initial_dir: str = "") -> str:
    """
    Prompt the user to select the folder containing master data.
    Uses a native folder-picker dialog when available and falls back to console input.
    """
    start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else os.getcwd()

    while True:
        selected_dir = ""
        gui_used = False
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            root.update()
            selected_dir = filedialog.askdirectory(
                title="Select Master Data Folder",
                initialdir=start_dir
            ) or ""
            root.destroy()
            gui_used = True
        except Exception:
            gui_used = False

        if not selected_dir:
            if gui_used:
                prompt = "No folder selected in dialog. Enter Master Data folder path (or press Enter to cancel): "
            else:
                prompt = "Enter Master Data folder path (or press Enter to cancel): "
            try:
                selected_dir = input(prompt).strip().strip('"').strip("'")
            except EOFError:
                selected_dir = ""

            if not selected_dir:
                print("Master data folder selection cancelled. Exiting.", file=sys.stderr)
                sys.exit(0)

        selected_dir = os.path.normpath(selected_dir)
        if os.path.isdir(selected_dir):
            return selected_dir

        print(f"[Error] Selected path is not a valid directory: {selected_dir}", file=sys.stderr)
        start_dir = os.getcwd()

def normalize_discom(d: str) -> str:
    """Normalize DISCOM names across variants (e.g. PUVNL -> PuVVNL)."""
    s = str(d).strip()
    if s.upper() in ("PUVNL", "PUVVNL"):
        return "PuVVNL"
    return s

def load_division_mapping(mapping_path: str):
    """
    Load division mapping from Excel sheets and reference hierarchies.
    Builds explicit division mappings and numeric prefix evaluators:
    - 1st digit -> DISCOM Name (1->PVVNL, 2->DVVNL, 3->MVVNL, 4->PuVVNL, 5->KESCO)
    - 1st 2 digits -> Zone Name
    - 1st 4 digits -> Circle Name
    """
    div_map = {}
    combined_refs = []

    # 1. Sheet 'Major Divisions'
    if os.path.exists(mapping_path):
        try:
            df1 = pd.read_excel(mapping_path, sheet_name="Major Divisions")
            for _, row in df1.iterrows():
                code = str(row.get("Div_Code", "")).strip().upper()
                if code:
                    discom_val = normalize_discom(row.get("DISCOM", ""))
                    div_map[code] = {
                        "division_name": str(row.get("Division Name", "")).strip(),
                        "circle": str(row.get("Circle Name", "")).strip(),
                        "zone": str(row.get("Zone Name", "")).strip(),
                        "discom": discom_val,
                        "district": str(row.get("District", "")).strip()
                    }
                    combined_refs.append({
                        "code": code,
                        "circle": str(row.get("Circle Name", "")).strip(),
                        "zone": str(row.get("Zone Name", "")).strip(),
                        "discom": discom_val
                    })
            print(f"[Loaded] {len(div_map)} division records from {mapping_path} (Major Divisions)")
        except Exception as e:
            print(f"[Warning] Could not load Major Divisions: {e}", file=sys.stderr)

        # 2. Sheet 'All Div as per Billed Oct-25'
        try:
            df2 = pd.read_excel(mapping_path, sheet_name="All Div as per Billed Oct-25")
            for _, row in df2.iterrows():
                code = str(row.get("DIV_CODE", "")).strip().upper()
                if code:
                    discom_val = normalize_discom(row.get("DISCOM", ""))
                    combined_refs.append({
                        "code": code,
                        "circle": str(row.get("CIRCLE_NAME", "")).strip(),
                        "zone": str(row.get("ZONE_NAME", "")).strip(),
                        "discom": discom_val
                    })
                    if code not in div_map:
                        div_map[code] = {
                            "division_name": str(row.get("DIV_NAME", "")).strip() or code,
                            "circle": str(row.get("CIRCLE_NAME", "")).strip(),
                            "zone": str(row.get("ZONE_NAME", "")).strip(),
                            "discom": discom_val,
                            "district": "Others"
                        }
            print(f"[Loaded] Total {len(div_map)} division records after incorporating 'All Div as per Billed Oct-25'")
        except Exception as e:
            print(f"[Warning] Could not load All Div as per Billed Oct-25: {e}", file=sys.stderr)
    else:
        print(f"[Warning] Division mapping file not found at {mapping_path}", file=sys.stderr)

    # 3. Supplemental hierarchy from TMP_HIR - Copy.xlsx if available
    tmp_hir_path = r"D:\Division Name Mapping\TMP_HIR - Copy.xlsx"
    if os.path.exists(tmp_hir_path):
        try:
            df3 = pd.read_excel(tmp_hir_path, sheet_name="all")
            for _, row in df3.iterrows():
                code = str(row.get("DIV_SP_ID", "")).strip().upper()
                if code:
                    discom_val = normalize_discom(row.get("DISCOM", ""))
                    combined_refs.append({
                        "code": code,
                        "circle": str(row.get("CIRCLE_NAME", "")).strip(),
                        "zone": str(row.get("ZONE_NAME", "")).strip(),
                        "discom": discom_val
                    })
        except Exception as e:
            print(f"[Warning] Could not load TMP_HIR: {e}", file=sys.stderr)

    # Build numeric prefix evaluators
    d1_to_discom = {'1': 'PVVNL', '2': 'DVVNL', '3': 'MVVNL', '4': 'PuVVNL', '5': 'KESCO'}
    d2_to_zone = {}
    d4_to_circle = {}

    if combined_refs:
        ref_df = pd.DataFrame(combined_refs).dropna().drop_duplicates()
        ref_df['num'] = ref_df['code'].astype(str).str.extract(r'(\d+)')
        ref_df['d1'] = ref_df['num'].str[:1]
        ref_df['d2'] = ref_df['num'].str[:2]
        ref_df['d4'] = ref_df['num'].str[:4]

        # Mode mappings for d2 (Zone) and d4 (Circle)
        d2_to_zone = ref_df.groupby('d2')['zone'].agg(lambda x: x.mode()[0] if not x.empty else "").to_dict()
        d4_to_circle = ref_df.groupby('d4')['circle'].agg(lambda x: x.mode()[0] if not x.empty else "").to_dict()

    evaluators = {
        "d1_to_discom": d1_to_discom,
        "d2_to_zone": d2_to_zone,
        "d4_to_circle": d4_to_circle
    }
    return div_map, evaluators

def resolve_division_info(dcode: str, discom_fallback: str, div_mapping: dict, evaluators: dict) -> dict:
    """
    Resolves division hierarchy. If unmapped in explicit records:
    - DISCOM Name: evaluated from 1st numeric digit (1->PVVNL, 2->DVVNL, 3->MVVNL, 4->PuVVNL, 5->KESCO)
    - Zone Name: evaluated from first two numeric digits
    - Circle Name: evaluated from first four numeric digits
    - Division Name: keeps the Division Code as Division Name
    """
    if dcode in div_mapping:
        info = dict(div_mapping[dcode])
        info["discom"] = normalize_discom(info["discom"])
        return info

    digits = "".join(filter(str.isdigit, dcode))
    d1 = digits[:1]
    d2 = digits[:2]
    d4 = digits[:4]

    d1_map = evaluators.get("d1_to_discom", {})
    d2_map = evaluators.get("d2_to_zone", {})
    d4_map = evaluators.get("d4_to_circle", {})

    discom_eval = normalize_discom(d1_map.get(d1, discom_fallback))
    zone_eval = d2_map.get(d2, f"{discom_eval} Zone {d2}")
    circle_eval = d4_map.get(d4, f"{discom_eval} Circle {d4}")
    div_name_eval = dcode  # Keep Division code as Division name!

    return {
        "division_name": div_name_eval,
        "circle": circle_eval,
        "zone": zone_eval,
        "discom": discom_eval,
        "district": "Others"
    }

def parse_division_code(file_name: str) -> str:
    """Extract division code from file name, e.g. DVVNL_DIV211211_SEP_2026.csv.gz -> DIV211211."""
    match = re.search(r'(DIV[0-9A-Za-z]+)', file_name, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    parts = file_name.split('_')
    if len(parts) >= 2:
        return parts[1].upper()
    return os.path.splitext(os.path.splitext(file_name)[0])[0]

def get_load_category(load_val: float) -> str:
    """Classify load into official UPPCL analytical brackets."""
    if load_val <= 9.0:
        return "5 to 9 kW"
    elif load_val <= 50.0:
        return "Above 9 to 50 kW"
    else:
        return "Above 50 kW"

def process_file(args_tuple):
    """
    Worker function to process a single .csv.gz file.
    Streams raw archive, filters matching rows (OPR_FLG == 'Y', converted LOAD >= 5 KW),
    derives filter dimensions, computes metrics, and streams division consumer dossiers
    directly to output/consumer_dossiers/<div_code>_<variant>.csv.gz to keep RAM flat.
    """
    file_path, rate_per_kw, dossiers_dir, div_info, master_month, master_year = args_tuple
    discom = os.path.basename(os.path.dirname(file_path))
    file_name = os.path.basename(file_path)
    div_code = parse_division_code(file_name)

    file_month, file_year = infer_file_month_year(file_name)
    if not file_month or not file_year:
        file_month, file_year = master_month, master_year

    total_rows = 0
    total_consumers = 0
    paying_consumers = 0
    total_paid_amt = 0.0
    ca_consumers = 0
    total_ca_amt = 0.0
    total_outstanding_amt = 0.0

    # Slices: (supply_type, load_range, con_status, bill_cyc_cd, inf_bill,
    #          ca_rule_valid, smart_meter_flag, billed_flag, oa_config_flag) -> metrics
    slices = defaultdict(lambda: [0, 0, 0.0, 0, 0.0, 0.0])
    header = None
    out_files = {}
    out_writers = {}

    try:
        with gzip.open(file_path, "rt", encoding="utf-8", errors="ignore") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if not header:
                return (discom, div_code, file_name, 0, 0, 0, 0.0, 0, 0.0, 0.0, {})

            # Map column indices safely
            col_map = {}
            for idx, col in enumerate(header):
                col_map[col.strip().strip('"').upper()] = idx

            opr_idx = col_map.get("OPR_FLG", col_map.get("OPR_FLAG", -1))
            load_idx = col_map.get("LOAD", -1)
            load_unit_idx = col_map.get("LOAD_UNIT", -1)
            cyc_idx = col_map.get("BILL_CYC_CD", col_map.get("BILL_CYC", -1))
            pay_idx = col_map.get("TOTAL_PAY_AMT", -1)
            ca_idx = col_map.get("CURRENT_ASSESSMENT", -1)
            inf_idx = col_map.get("INF_BILL", -1)
            tot_out_idx = col_map.get("TOTAL_OUTSTANDING", -1)
            st_idx = col_map.get("SUPPLY_TYPE", -1)
            cs_idx = col_map.get("CON_STATUS", -1)
            lbd_idx = col_map.get("LAST_BILL_DATE", -1)
            mtr_cfg_idx = col_map.get("MTR_CONFIG_TY_CD", -1)
            cmpresys_idx = col_map.get("CMPRESYS_CODE", -1)

            if -1 in (opr_idx, load_idx, load_unit_idx, pay_idx):
                return (discom, div_code, file_name, 0, 0, 0, 0.0, 0, 0.0, 0.0, {})

            if dossiers_dir:
                os.makedirs(dossiers_dir, exist_ok=True)
                extended_header = [
                    "DISCOM_MAPPED", "ZONE_NAME", "CIRCLE_NAME", "DIV_CODE_MAPPED",
                    "DIVISION_NAME", "DISTRICT_MAPPED", "LOAD_RANGE",
                    "LOAD_KW_CONVERTED", "TARIFF_CATEGORY", "BILL_CYC_CD_NORM",
                    "INF_BILL_NORM", "CA_RULE_VALID", "SMART_METER_FLAG",
                    "BILLED_FLAG", "PAID_FLAG", "OA_CONFIG_FLAG"
                ] + header
                for suffix in ("matching", "paying", "ca", "outstanding"):
                    variant_path = os.path.join(dossiers_dir, f"{div_code}_{suffix}.csv.gz")
                    out_f = gzip.open(variant_path, "wt", newline="", encoding="utf-8", compresslevel=5)
                    w = csv.writer(out_f)
                    w.writerow(extended_header)
                    out_files[suffix] = out_f
                    out_writers[suffix] = w

            def _cell(parts_row, idx):
                if idx == -1 or idx >= len(parts_row):
                    return ""
                return parts_row[idx].strip()

            for parts in reader:
                total_rows += 1
                if len(parts) <= max(opr_idx, load_idx, load_unit_idx):
                    continue

                if _cell(parts, opr_idx).upper() != "Y":
                    continue

                load_kw, load_range = convert_load_kw_and_range(
                    _cell(parts, load_idx),
                    _cell(parts, load_unit_idx)
                )
                if load_kw is None or load_kw < 5:
                    continue

                total_consumers += 1

                # Authentic & derived slicing dimensions (Rule #4: '-' when genuinely absent)
                raw_st = _cell(parts, st_idx).upper()
                st_val = raw_st if raw_st else "-"
                tariff_cat = derive_tariff_category(raw_st)

                raw_cs = _cell(parts, cs_idx).upper()
                cs_val = raw_cs if raw_cs else "-"

                raw_cyc = _cell(parts, cyc_idx).upper()
                cyc_val = raw_cyc if raw_cyc else "-"

                raw_inf = _cell(parts, inf_idx).upper()
                inf_val = raw_inf if raw_inf else "-"

                smart_meter_flag = derive_smart_meter_flag(_cell(parts, cmpresys_idx))
                billed_flag = derive_billed_flag(_cell(parts, lbd_idx), file_month, file_year)
                oa_config_flag = derive_oa_config(_cell(parts, mtr_cfg_idx))

                # Paid Amount & Paid Flag
                p_str = _cell(parts, pay_idx)
                p_amt = 0.0
                if p_str:
                    try:
                        p_amt = float(p_str)
                    except (ValueError, TypeError):
                        p_amt = 0.0
                paid_flag = derive_paid_flag(p_str)
                is_paying = 1 if paid_flag == "Paid" else 0
                total_paid_amt += p_amt
                paying_consumers += is_paying

                # Current Assessment & CA Rule (0 <= CA <= LOAD_KW * rate_per_kw)
                ca_str = _cell(parts, ca_idx)
                has_ca_num = 0
                ca_amt = 0.0
                ca_rule_valid = "NO"
                if ca_str:
                    try:
                        c_val = float(ca_str)
                        has_ca_num = 1
                        ca_amt = c_val
                        max_ca = load_kw * rate_per_kw
                        if 0.0 <= c_val <= max_ca:
                            ca_rule_valid = "YES"
                    except (ValueError, TypeError):
                        has_ca_num = 0
                        ca_amt = 0.0
                        ca_rule_valid = "NO"
                ca_consumers += has_ca_num
                total_ca_amt += ca_amt

                # Total Outstanding
                tot_str = _cell(parts, tot_out_idx)
                tot_amt = 0.0
                if tot_str:
                    try:
                        tot_amt = float(tot_str)
                        total_outstanding_amt += tot_amt
                    except (ValueError, TypeError):
                        tot_amt = 0.0

                slice_key = (
                    st_val, load_range, cs_val, cyc_val, inf_val,
                    ca_rule_valid, smart_meter_flag, billed_flag, oa_config_flag
                )
                s_row = slices[slice_key]
                s_row[0] += 1
                s_row[1] += is_paying
                s_row[2] += p_amt
                s_row[3] += has_ca_num
                s_row[4] += ca_amt
                s_row[5] += tot_amt

                if out_writers:
                    full_row = [
                        div_info["discom"],
                        div_info["zone"],
                        div_info["circle"],
                        div_code,
                        div_info["division_name"],
                        div_info["district"],
                        load_range,
                        load_kw,
                        tariff_cat,
                        cyc_val,
                        inf_val,
                        ca_rule_valid,
                        smart_meter_flag,
                        billed_flag,
                        paid_flag,
                        oa_config_flag,
                    ] + parts
                    out_writers["matching"].writerow(full_row)
                    if is_paying:
                        out_writers["paying"].writerow(full_row)
                    if has_ca_num:
                        out_writers["ca"].writerow(full_row)
                    if tot_amt > 0.0:
                        out_writers["outstanding"].writerow(full_row)

        for out_f in out_files.values():
            out_f.close()
        out_files.clear()

        if dossiers_dir and header:
            matching_path = os.path.join(dossiers_dir, f"{div_code}_matching.csv.gz")
            consumers_path = os.path.join(dossiers_dir, f"{div_code}_consumers.csv.gz")
            if os.path.exists(matching_path):
                shutil.copy2(matching_path, consumers_path)

    except Exception as e:
        for out_f in out_files.values():
            try:
                out_f.close()
            except Exception:
                pass
        print(f"Error processing {file_name}: {e}", file=sys.stderr)
        return (discom, div_code, file_name, 0, 0, 0, 0.0, 0, 0.0, 0.0, {})

    plain_slices = dict(slices)
    return (discom, div_code, file_name, total_rows, total_consumers,
            paying_consumers, total_paid_amt, ca_consumers, total_ca_amt,
            total_outstanding_amt, plain_slices)

def main():
    parser = argparse.ArgumentParser(description="UPPCL Master Billing Analysis (OPR_FLG=Y, LOAD>=5KW) with Derived Filters & Superset Dossiers")
    parser.add_argument("--input-dir", default=None, help="Directory containing DISCOM folders (if omitted, user is asked to choose the folder)")
    parser.add_argument("--output-dir", default="output", help="Directory where summary CSV files will be stored (default: output)")
    parser.add_argument("--mapping-file", default=DEFAULT_MAPPING_FILE, help="Path to UPPCL Division Code Mapping.xlsx")
    parser.add_argument("--workers", type=int, default=min(14, os.cpu_count() or 4), help="Number of parallel worker processes")
    parser.add_argument("--rate-per-kw", type=float, default=DEFAULT_RATE_PER_KW, help=f"Outlier ceiling rate in Rs/kW/Month (default: {DEFAULT_RATE_PER_KW})")
    args = parser.parse_args()

    if args.input_dir:
        input_dir = os.path.normpath(args.input_dir.strip().strip('"').strip("'"))
        if not os.path.isdir(input_dir):
            print(f"[Error] Specified master data folder does not exist: {input_dir}", file=sys.stderr)
            sys.exit(1)
    else:
        print("Waiting for user to choose the Master Data folder...")
        input_dir = choose_master_data_folder()

    start_time = time.time()
    os.makedirs(args.output_dir, exist_ok=True)
    dossiers_dir = os.path.join(args.output_dir, "consumer_dossiers")
    os.makedirs(dossiers_dir, exist_ok=True)
    # Remove stale dossier archives from earlier runs before writing fresh month dossiers
    for old_gz in glob.glob(os.path.join(dossiers_dir, "*.csv.gz")):
        try:
            os.remove(old_gz)
        except OSError:
            pass
    
    # 1. Load Division Mapping & Prefix Evaluators
    div_mapping, evaluators = load_division_mapping(args.mapping_file)

    print(f"Scanning base directory: {input_dir}")
    print("Criteria: OPR_FLG == 'Y', Converted LOAD >= 5 KW (CEIL + KW*1.0 / KVA*0.9 / BHP*0.746)")
    print(f"Filter Dimensions: Admin Hierarchy, Load Range, Supply Type, Con Status, BILL_CYC_CD, INF_BILL, CA Rule (0 <= CA <= LOAD_KW * Rs. {args.rate_per_kw:,.2f}/Month), Smart Meter, Billed Flag, OA Config")
    print(f"Consumer Dossiers Directory: {os.path.abspath(dossiers_dir)}")
    
    all_files = []
    for d in DISCOMS:
        d_path = os.path.join(input_dir, d)
        if os.path.exists(d_path):
            files = glob.glob(os.path.join(d_path, "*.csv.gz"))
            all_files.extend(files)
            print(f"  - {d}: {len(files)} files found")
        else:
            print(f"  - {d}: Directory not found at {d_path}")

    if not all_files:
        print("No .csv.gz files found to process. Exiting.")
        sys.exit(1)

    print(f"\nTotal files to process: {len(all_files)}")
    print(f"Executing parallel analysis across {args.workers} CPU workers...\n")

    discom_stats = defaultdict(lambda: {
        "files_count": 0,
        "total_rows": 0,
        "matching_consumers": 0,
        "paying_consumers": 0,
        "total_paid_amt": 0.0,
        "ca_consumers": 0,
        "total_ca_amt": 0.0,
        "total_outstanding_amt": 0.0
    })
    
    division_records = []
    granular_records = []
    
    # Infer master month/year for Billed Flag evaluation
    master_month, master_year = "", ""
    for f in all_files:
        m_f, y_f = infer_file_month_year(os.path.basename(f), input_dir)
        if m_f and y_f:
            master_month, master_year = m_f, y_f
            break
    if master_month and master_year:
        print(f"Master Billing Period (for Billed Flag): {master_month}/{master_year}")
    else:
        print("[Warning] Could not infer Master Month/Year from filenames or folder; Billed Flag will default to 'Unbilled'.", file=sys.stderr)

    # Build task args with division mapping info and evaluated fallbacks
    task_args = []
    for f in all_files:
        fname = os.path.basename(f)
        dcode = parse_division_code(fname)
        discom_folder = os.path.basename(os.path.dirname(f))
        dinfo = resolve_division_info(dcode, discom_folder, div_mapping, evaluators)
        task_args.append((f, args.rate_per_kw, dossiers_dir, dinfo, master_month, master_year))
    
    processed = 0
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(process_file, t_arg): t_arg[0] for t_arg in task_args}
        for future in as_completed(futures):
            (discom, div_code, file_name, rows, consumers, paying, paid_amt, 
             ca_cnt, ca_amt, tot_out_amt, file_slices) = future.result()
            
            div_info = resolve_division_info(div_code, discom, div_mapping, evaluators)
            actual_discom = div_info["discom"]
            
            discom_stats[actual_discom]["files_count"] += 1
            discom_stats[actual_discom]["total_rows"] += rows
            discom_stats[actual_discom]["matching_consumers"] += consumers
            discom_stats[actual_discom]["paying_consumers"] += paying
            discom_stats[actual_discom]["total_paid_amt"] += paid_amt
            discom_stats[actual_discom]["ca_consumers"] += ca_cnt
            discom_stats[actual_discom]["total_ca_amt"] += ca_amt
            discom_stats[actual_discom]["total_outstanding_amt"] += tot_out_amt
            
            division_records.append({
                "discom": actual_discom,
                "zone": div_info["zone"],
                "circle": div_info["circle"],
                "division_code": div_code,
                "division_name": div_info["division_name"],
                "district": div_info["district"],
                "file_name": file_name,
                "total_rows": rows,
                "matching_consumers": consumers,
                "paying_consumers": paying,
                "total_paid_amt": round(paid_amt, 2),
                "ca_consumers": ca_cnt,
                "current_assessment": round(ca_amt, 2),
                "total_outstanding": round(tot_out_amt, 2)
            })
            
            for (st_val, load_range, cs_val, cyc_val, inf_val,
                 ca_rule_valid, smart_meter_flag, billed_flag, oa_config_flag), s_vals in file_slices.items():
                granular_records.append({
                    "discom": actual_discom,
                    "zone": div_info["zone"],
                    "circle": div_info["circle"],
                    "division_code": div_code,
                    "division_name": div_info["division_name"],
                    "district": div_info["district"],
                    "supply_type": st_val,
                    "load_category": load_range,
                    "con_status": cs_val,
                    "bill_cyc_cd": cyc_val,
                    "inf_bill": inf_val,
                    "ca_rule_valid": ca_rule_valid,
                    "smart_meter_flag": smart_meter_flag,
                    "billed_flag": billed_flag,
                    "oa_config_flag": oa_config_flag,
                    "matching_consumers": s_vals[0],
                    "paying_consumers": s_vals[1],
                    "total_paid_amt": round(s_vals[2], 2),
                    "ca_consumers": s_vals[3],
                    "current_assessment": round(s_vals[4], 2),
                    "total_outstanding": round(s_vals[5], 2)
                })
            
            processed += 1
            if processed % 50 == 0 or processed == len(all_files):
                elapsed = time.time() - start_time
                print(f"[{processed:03d}/{len(all_files):03d}] Files processed ({elapsed:.1f}s) - {file_name}")

    total_time = time.time() - start_time
    print(f"\nProcessing completed successfully in {total_time:.2f} seconds!\n")

    # Display DISCOM Summary Table
    header_line = f"{'DISCOM':<8} | {'Files':<5} | {'Records':<12} | {'Matching':<10} | {'Paying':<9} | {'Paid Amt (Cr)':<14} | {'Current Assmt (Cr)':<19} | {'Total Outst (Cr)':<17}"
    print("=" * len(header_line))
    print(header_line)
    print("=" * len(header_line))
    
    grand_files = 0
    grand_rows = 0
    grand_consumers = 0
    grand_paying = 0
    grand_paid_amt = 0.0
    grand_ca_cnt = 0
    grand_ca_amt = 0.0
    grand_out_amt = 0.0
    
    discom_csv_rows = []
    for d in DISCOMS:
        s = discom_stats[d]
        grand_files += s["files_count"]
        grand_rows += s["total_rows"]
        grand_consumers += s["matching_consumers"]
        grand_paying += s["paying_consumers"]
        grand_paid_amt += s["total_paid_amt"]
        grand_ca_cnt += s["ca_consumers"]
        grand_ca_amt += s["total_ca_amt"]
        grand_out_amt += s["total_outstanding_amt"]
        
        paid_cr = s["total_paid_amt"] / 10000000.0
        ca_cr = s["total_ca_amt"] / 10000000.0
        out_cr = s["total_outstanding_amt"] / 10000000.0
        
        print(f"{d:<8} | {s['files_count']:<5} | {s['total_rows']:<12,d} | {s['matching_consumers']:<10,d} | {s['paying_consumers']:<9,d} | Rs. {paid_cr:>8.2f} Cr | Rs. {ca_cr:>13.2f} Cr | Rs. {out_cr:>11.2f} Cr")
        
        discom_csv_rows.append({
            "DISCOM": d,
            "Total_Files": s["files_count"],
            "Total_Records_Scanned": s["total_rows"],
            "Matching_Consumers_MRI_HV": s["matching_consumers"],
            "Consumers_With_Payment": s["paying_consumers"],
            "Total_Paid_Amount_INR": round(s["total_paid_amt"], 2),
            "Total_Paid_Amount_Cr": round(paid_cr, 2),
            "Current_Assessment_Consumers": s["ca_consumers"],
            "Current_Assessment_INR": round(s["total_ca_amt"], 2),
            "Current_Assessment_Cr": round(ca_cr, 2),
            "Total_Outstanding_INR": round(s["total_outstanding_amt"], 2),
            "Total_Outstanding_Cr": round(out_cr, 2)
        })

    grand_paid_cr = grand_paid_amt / 10000000.0
    grand_ca_cr = grand_ca_amt / 10000000.0
    grand_out_cr = grand_out_amt / 10000000.0
    
    print("-" * len(header_line))
    print(f"{'TOTAL':<8} | {grand_files:<5} | {grand_rows:<12,d} | {grand_consumers:<10,d} | {grand_paying:<9,d} | Rs. {grand_paid_cr:>8.2f} Cr | Rs. {grand_ca_cr:>13.2f} Cr | Rs. {grand_out_cr:>11.2f} Cr")
    print("=" * len(header_line))

    # 1. Save DISCOM Summary CSV with explicit Grand Total
    discom_csv_path = os.path.join(args.output_dir, "discom_summary_092026.csv")
    with open(discom_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "DISCOM", "Total_Files", "Total_Records_Scanned", 
            "Matching_Consumers_MRI_HV", "Consumers_With_Payment", 
            "Total_Paid_Amount_INR", "Total_Paid_Amount_Cr",
            "Current_Assessment_Consumers", "Current_Assessment_INR", "Current_Assessment_Cr",
            "Total_Outstanding_INR", "Total_Outstanding_Cr"
        ])
        writer.writeheader()
        writer.writerows(discom_csv_rows)
        writer.writerow({
            "DISCOM": "TOTAL",
            "Total_Files": grand_files,
            "Total_Records_Scanned": grand_rows,
            "Matching_Consumers_MRI_HV": grand_consumers,
            "Consumers_With_Payment": grand_paying,
            "Total_Paid_Amount_INR": round(grand_paid_amt, 2),
            "Total_Paid_Amount_Cr": round(grand_paid_cr, 2),
            "Current_Assessment_Consumers": grand_ca_cnt,
            "Current_Assessment_INR": round(grand_ca_amt, 2),
            "Current_Assessment_Cr": round(grand_ca_cr, 2),
            "Total_Outstanding_INR": round(grand_out_amt, 2),
            "Total_Outstanding_Cr": round(grand_out_cr, 2)
        })
    print(f"\n[Saved] DISCOM Summary CSV: {os.path.abspath(discom_csv_path)}")

    # 2. Save Division Summary CSV (joined with Zone & Circle) with explicit Grand Total
    division_records.sort(key=lambda x: (x["discom"], x["zone"], x["circle"], x["division_code"]))
    div_csv_path = os.path.join(args.output_dir, "division_summary_092026.csv")
    with open(div_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "discom", "zone", "circle", "division_code", "division_name", "district",
            "file_name", "total_rows", "matching_consumers", "paying_consumers", 
            "total_paid_amt", "ca_consumers", "current_assessment", "total_outstanding"
        ])
        writer.writeheader()
        writer.writerows(division_records)
        writer.writerow({
            "discom": "TOTAL",
            "zone": "STATEWIDE",
            "circle": "STATEWIDE",
            "division_code": "ALL",
            "division_name": "GRAND TOTAL",
            "district": "STATEWIDE",
            "file_name": "-",
            "total_rows": grand_rows,
            "matching_consumers": grand_consumers,
            "paying_consumers": grand_paying,
            "total_paid_amt": round(grand_paid_amt, 2),
            "ca_consumers": grand_ca_cnt,
            "current_assessment": round(grand_ca_amt, 2),
            "total_outstanding": round(grand_out_amt, 2)
        })
    print(f"[Saved] Division Summary CSV: {os.path.abspath(div_csv_path)}")

    # 3. Save Multi-Dimensional Granular Dataset
    granular_records.sort(key=lambda x: (
        x["discom"], x["zone"], x["circle"], x["division_code"],
        x["supply_type"], x["load_category"], x["bill_cyc_cd"], x["inf_bill"]
    ))
    gran_csv_path = os.path.join(args.output_dir, "mri_hv_granular_092026.csv")
    with open(gran_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "discom", "zone", "circle", "division_code", "division_name", "district",
            "supply_type", "load_category", "con_status", "bill_cyc_cd", "inf_bill",
            "ca_rule_valid", "smart_meter_flag", "billed_flag", "oa_config_flag",
            "matching_consumers", "paying_consumers", "total_paid_amt",
            "ca_consumers", "current_assessment", "total_outstanding"
        ])
        writer.writeheader()
        writer.writerows(granular_records)
    print(f"[Saved] Granular Multi-Dimensional CSV: {os.path.abspath(gran_csv_path)}")

    # 4. Build Consolidated DISCOM, Load Category & Statewide Dossiers
    build_consolidated_dossiers(dossiers_dir, division_records)

    # 5. Save Run Metadata (authentic billing month & source folder)
    period_label, period_code = infer_billing_period(division_records, input_dir)
    metadata = {
        "master_data_dir": os.path.abspath(input_dir),
        "billing_month_label": period_label,
        "billing_period_code": period_code,
        "processed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "files_processed": grand_files,
        "total_records_scanned": grand_rows,
        "matching_consumers": grand_consumers,
        "paying_consumers": grand_paying,
        "total_paid_cr": round(grand_paid_cr, 2),
        "current_assessment_cr": round(grand_ca_cr, 2),
        "total_outstanding_cr": round(grand_out_cr, 2),
    }
    meta_path = os.path.join(args.output_dir, "run_metadata.json")
    with open(meta_path, "w", encoding="utf-8") as mf:
        json.dump(metadata, mf, indent=2)
    print(f"[Saved] Run Metadata: {os.path.abspath(meta_path)} ({period_label})")


def infer_billing_period(division_records, input_dir: str):
    """Infer billing month/year authentically from processed source filenames or folder name."""
    counts = defaultdict(int)
    for rec in division_records:
        fname = str(rec.get("file_name", ""))
        m = re.search(r"_(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[_-]?(\d{4})", fname, re.IGNORECASE)
        if m:
            counts[(m.group(1).upper(), m.group(2))] += 1

    if counts:
        (mon_abbr, year_str), _ = max(counts.items(), key=lambda kv: kv[1])
        mon_full, mon_num = MONTH_ABBR_MAP[mon_abbr]
        return f"{mon_full} {year_str}", f"{mon_num}{year_str}"

    folder_name = os.path.basename(os.path.normpath(input_dir))
    m_dir = re.match(r"^(0[1-9]|1[0-2])(\d{4})$", folder_name)
    if m_dir:
        mon_num, year_str = m_dir.group(1), m_dir.group(2)
        for full_name, num in MONTH_ABBR_MAP.values():
            if num == mon_num:
                return f"{full_name} {year_str}", folder_name

    return folder_name or "Selected Source", folder_name or "-"


def build_consolidated_dossiers(dossiers_dir, division_records):
    """Aggregates individual division dossiers into DISCOM, Load Category, and Statewide archives."""
    print("\nGenerating consolidated DISCOM, Load Category, and Statewide superset dossiers...")
    div_to_discom = {r["division_code"]: r["discom"] for r in division_records if r.get("discom") != "TOTAL"}
    discoms = ["DVVNL", "KESCO", "MVVNL", "PuVVNL", "PVVNL"]
    load_slugs = LOAD_RANGE_SLUGS
    variants = ["matching", "paying", "ca", "outstanding"]

    for suffix in variants:
        discom_writers = {
            d: gzip.open(os.path.join(dossiers_dir, f"{d}_{suffix}.csv.gz"), "wt", newline="", encoding="utf-8", compresslevel=5)
            for d in discoms
        }
        load_writers = {
            slug: gzip.open(os.path.join(dossiers_dir, f"{slug}_{suffix}.csv.gz"), "wt", newline="", encoding="utf-8", compresslevel=5)
            for slug in load_slugs.values()
        }
        state_path = os.path.join(dossiers_dir, f"ALL_UP_{suffix}.csv.gz")
        state_writer = gzip.open(state_path, "wt", newline="", encoding="utf-8", compresslevel=5)

        discom_hdr_written = {d: False for d in discoms}
        load_hdr_written = {slug: False for slug in load_slugs.values()}
        state_hdr_written = False

        pattern = os.path.join(dossiers_dir, f"DIV*_{suffix}.csv.gz")
        for fpath in sorted(glob.glob(pattern)):
            fname = os.path.basename(fpath)
            div_code = fname[: -len(f"_{suffix}.csv.gz")]
            discom = div_to_discom.get(div_code)
            if not discom or discom not in discom_writers:
                continue

            dw = discom_writers[discom]
            with gzip.open(fpath, "rt", encoding="utf-8") as f_in:
                hdr = f_in.readline()
                if not hdr:
                    continue
                if not discom_hdr_written[discom]:
                    dw.write(hdr)
                    discom_hdr_written[discom] = True
                if not state_hdr_written:
                    state_writer.write(hdr)
                    state_hdr_written = True
                for slug in load_slugs.values():
                    if not load_hdr_written[slug]:
                        load_writers[slug].write(hdr)
                        load_hdr_written[slug] = True

                for line in f_in:
                    dw.write(line)
                    state_writer.write(line)
                    # Determine load category (7th column) safely
                    row_cols = next(csv.reader([line]), None)
                    if row_cols and len(row_cols) > 6:
                        slug = load_slugs.get(row_cols[6])
                        if slug:
                            load_writers[slug].write(line)

        for w in discom_writers.values():
            w.close()
        for w in load_writers.values():
            w.close()
        state_writer.close()

    # Keep *_consumers.csv.gz aliases synchronized with *_matching.csv.gz
    for d in discoms:
        src = os.path.join(dossiers_dir, f"{d}_matching.csv.gz")
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(dossiers_dir, f"{d}_consumers.csv.gz"))
    all_up_src = os.path.join(dossiers_dir, "ALL_UP_matching.csv.gz")
    if os.path.exists(all_up_src):
        shutil.copy2(all_up_src, os.path.join(dossiers_dir, "ALL_UP_consumers.csv.gz"))

    print(f"[Saved] Consolidated DISCOM, Load Category & Statewide Dossiers in: {os.path.abspath(dossiers_dir)}")

if __name__ == "__main__":
    main()
