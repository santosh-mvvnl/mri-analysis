#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
UPPCL Master Billing MRI Analysis — Standalone DuckDB Engine & CLI
Author: santosh-mvvnl
Repository: MRI Analysis

Zero internal dependencies: this single file can be imported by dashboard.py
OR copied anywhere and executed directly via cmd:

Examples:
  # Extract from raw master billing folder into Parquet + export DISCOM summary (.xlsx/.csv)
  python mri_analysis_standalone.py --input-dir "D:\Master Data\112026" --level discom --export-summary

  # Export exact filtered consumer list as CSV/CSV.GZ/XLSX with repeatable --filter flags
  python mri_analysis_standalone.py --parquet "data_cache\112026_mri_dataset.parquet" ^
      --filter DISCOM=PVVNL --filter BILL_CYC_CD=MRI,HV --filter CA_RULE_VALID=YES ^
      --cohort billed --export-summary --export-list --format csv

  # Bootstrap Parquet cache instantly from an existing consolidated dossier (.csv.gz)
  python mri_analysis_standalone.py --bootstrap-csv "output\consumer_dossiers\ALL_UP_matching.csv.gz" ^
      --month 11 --year 2026 --level division --subtotals --export-summary

  # Interactive mode (prompts for Master Data folder if --input-dir / --parquet omitted)
  python mri_analysis_standalone.py

Extraction Criteria:
  - OPR_FLG == 'Y' (active operational consumer accounts)
  - Converted LOAD_KW >= 5 (CEIL raw LOAD -> KW*1.0 / KVA*0.9 / BHP*0.746 -> CEIL)
  - All billing cycles retained (BILL_CYC_CD used strictly as an interactive filter)
"""

import os
import re
import sys
import io
import csv
import glob
import gzip
import json
import math
import shutil
import time
import argparse
from datetime import datetime
from typing import Any, BinaryIO, Dict, Iterable, List, Optional, Sequence, Tuple

# ----------------- STANDALONE DEPENDENCY VALIDATION (RULE #13) -----------------
_REQUIRED_PACKAGES = {
    "duckdb": "duckdb>=1.0.0",
    "numpy": "numpy>=1.24.0",
    "openpyxl": "openpyxl>=3.1.0",
    "pandas": "pandas>=2.0.0",
}
_missing_pkgs = []
for _mod_name, _pip_spec in _REQUIRED_PACKAGES.items():
    try:
        __import__(_mod_name)
    except ImportError:
        _missing_pkgs.append(_pip_spec)
if _missing_pkgs:
    print(
        "[Error] Missing required Python packages for standalone execution:\n  "
        + "\n  ".join(_missing_pkgs)
        + "\n\nInstall them via Windows CMD:\n  pip install "
        + " ".join(f'"{p}"' for p in _missing_pkgs),
        file=sys.stderr,
    )
    sys.exit(1)

import duckdb
import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd

# ----------------- CONSTANTS & CONFIGURATION -----------------
DISCOMS: List[str] = ["DVVNL", "KESCO", "MVVNL", "PuVVNL", "PVVNL"]
# Rule 15: Optional hint only — never silently auto-imported!
SUGGESTED_MAPPING_FILE = r"D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx"
DEFAULT_MAPPING_FILE = ""
DEFAULT_RATE_PER_KW = 10000.0
DEFAULT_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_cache")
DEFAULT_TEMP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "duckdb_temp")
DEFAULT_OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
PLAIN_CSV_MAX_ROWS = 200_000
EXCEL_MAX_ROWS = 1_048_575
# Rule 13.9: Configurable practical thresholds for high-performance exports
AUTO_EXCEL_MAX_ROWS = 100_000
AUTO_EXCEL_MAX_CELLS = 5_000_000
STYLED_EXCEL_MAX_ROWS = 10_000
STREAM_EXCEL_PROGRESS_EVERY = 50_000
_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_GIB = 1024 ** 3
_MIB = 1024 ** 2


# ----------------- RULE 14.12: DYNAMIC HOST-AWARE DUCKDB RESOURCE SIZING -----------------
def _detect_host_memory() -> Tuple[int, int]:
    """Returns (total_bytes, available_bytes) via psutil or OS stdlib fallbacks."""
    try:
        import psutil  # type: ignore
        vm = psutil.virtual_memory()
        return int(vm.total), int(vm.available)
    except Exception:
        pass

    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return int(stat.ullTotalPhys), int(stat.ullAvailPhys)
        except Exception:
            pass

    if os.path.exists("/proc/meminfo"):
        try:
            info = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as mf:
                for line in mf:
                    parts = line.split()
                    if len(parts) >= 2:
                        info[parts[0].rstrip(":")] = int(parts[1]) * 1024
            tot = info.get("MemTotal", 0)
            avail = info.get("MemAvailable", info.get("MemFree", tot // 2))
            if tot > 0:
                return int(tot), int(avail)
        except Exception:
            pass

    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_sz = os.sysconf("SC_PAGE_SIZE")
        tot = int(pages * page_sz)
        if tot > 0:
            return tot, tot // 2
    except Exception:
        pass

    return 4 * _GIB, 2 * _GIB


def _parse_size_bytes(size_str: str) -> int:
    s = str(size_str).strip().upper()
    m = re.match(r"^([0-9.]+)\s*(B|KB|KIB|MB|MIB|GB|GIB|TB|TIB)?$", s)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2) or "B"
    scale = {
        "B": 1,
        "KB": 1000, "KIB": 1024,
        "MB": 1000 ** 2, "MIB": _MIB,
        "GB": 1000 ** 3, "GIB": _GIB,
        "TB": 1000 ** 4, "TIB": 1024 ** 4,
    }[unit]
    return int(val * scale)


def get_duckdb_resource_config(
    temp_dir: Optional[str] = None,
    threads_override: Optional[int] = None,
    memory_limit_override: Optional[str] = None,
    max_temp_size_override: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Computes dynamic, host-aware DuckDB resource limits (Rule 14.12):
    - memory_limit = max(512 MiB, min(65% of available RAM, 50% of total RAM))
    - threads bounded by CPU headroom (cores // 2, min 1) & ~0.75 GiB per thread
    - max_temp_directory_size = max(1 GiB, 50% of free disk space on temp_dir volume)
    Honors overrides via args or DUCKDB_THREADS / DUCKDB_MEMORY_LIMIT / DUCKDB_TEMP_DIR / DUCKDB_MAX_TEMP_SIZE.
    """
    total_ram, avail_ram = _detect_host_memory()
    cpu_cores = max(1, os.cpu_count() or 2)

    resolved_temp = (
        temp_dir
        or os.environ.get("DUCKDB_TEMP_DIR", "").strip()
        or DEFAULT_TEMP_DIR
    )
    resolved_temp = os.path.abspath(resolved_temp)
    os.makedirs(resolved_temp, exist_ok=True)

    env_mem = os.environ.get("DUCKDB_MEMORY_LIMIT", "").strip()
    mem_str_ov = (memory_limit_override or env_mem).strip()
    if mem_str_ov:
        mem_limit_str = mem_str_ov
        mem_bytes = _parse_size_bytes(mem_str_ov) or max(512 * _MIB, int(min(avail_ram * 0.65, total_ram * 0.50)))
    else:
        mem_bytes = max(512 * _MIB, int(min(avail_ram * 0.65, total_ram * 0.50)))
        mem_limit_str = f"{int(mem_bytes // _MIB)}MiB"

    env_thr = os.environ.get("DUCKDB_THREADS", "").strip()
    thr_ov = threads_override if (threads_override and threads_override > 0) else (int(env_thr) if env_thr.isdigit() and int(env_thr) > 0 else 0)
    if thr_ov > 0:
        threads = thr_ov
    else:
        cpu_bound = max(1, cpu_cores // 2)
        mem_bound = max(1, int(mem_bytes // int(0.75 * _GIB)))
        threads = max(1, min(cpu_bound, mem_bound))

    try:
        free_disk = shutil.disk_usage(resolved_temp).free
    except Exception:
        free_disk = 4 * _GIB

    env_max_temp = os.environ.get("DUCKDB_MAX_TEMP_SIZE", "").strip()
    max_temp_str = (max_temp_size_override or env_max_temp).strip()
    if not max_temp_str:
        max_temp_bytes = max(1 * _GIB, int(free_disk * 0.50))
        max_temp_str = f"{int(max_temp_bytes // _MIB)}MiB"

    return {
        "threads": int(threads),
        "memory_limit": mem_limit_str,
        "memory_bytes": int(mem_bytes),
        "temp_directory": resolved_temp,
        "max_temp_directory_size": max_temp_str,
        "host_cpu_cores": int(cpu_cores),
        "host_total_ram_gb": round(total_ram / _GIB, 2),
        "host_avail_ram_gb": round(avail_ram / _GIB, 2),
        "host_free_disk_gb": round(free_disk / _GIB, 2),
    }


def configure_duckdb_connection(
    con: duckdb.DuckDBPyConnection,
    preserve_order: bool = False,
    resource_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Applies dynamic host-aware limits, disk spilling & cache hygiene (Rule 14.12)."""
    cfg = resource_cfg or get_duckdb_resource_config()
    temp_sql = cfg["temp_directory"].replace("\\", "/").replace("'", "''")
    con.execute(f"SET threads TO {int(cfg['threads'])};")
    con.execute(f"SET memory_limit = '{cfg['memory_limit']}';")
    con.execute(f"SET temp_directory = '{temp_sql}';")
    con.execute(f"SET max_temp_directory_size = '{cfg['max_temp_directory_size']}';")
    con.execute("SET enable_external_file_cache = false;")
    con.execute(f"SET preserve_insertion_order = {'true' if preserve_order else 'false'};")
    return cfg


def _is_schema_mismatch_error(err: Exception) -> bool:
    msg = str(err).lower()
    return any(tok in msg for tok in (
        "column", "mismatch", "schema", "binder", "number of columns", "union_by_name", "type"
    ))


def _compute_file_batch_size(file_sizes_mb: Sequence[float], memory_bytes: int) -> int:
    """Computes safe RAM-scaled multi-file batch size from allocated DuckDB memory budget."""
    if not file_sizes_mb:
        return 1
    avg_mb = max(0.5, sum(file_sizes_mb) / len(file_sizes_mb))
    budget_mb = max(64.0, (memory_bytes / _MIB) * 0.25)
    est_batch = int(budget_mb / (avg_mb * 6.0))
    return max(1, min(len(file_sizes_mb), max(10, est_batch)))

MONTH_NAMES: Dict[str, str] = {
    "01": "January", "02": "February", "03": "March", "04": "April",
    "05": "May", "06": "June", "07": "July", "08": "August",
    "09": "September", "10": "October", "11": "November", "12": "December",
}
MONTH_SHORT_TO_NUM: Dict[str, str] = {
    "JAN": "01", "FEB": "02", "MAR": "03", "APR": "04",
    "MAY": "05", "JUN": "06", "JUL": "07", "AUG": "08",
    "SEP": "09", "OCT": "10", "NOV": "11", "DEC": "12",
}
MONTH_NUM_TO_SHORT: Dict[str, str] = {v: k for k, v in MONTH_SHORT_TO_NUM.items()}

LOAD_RANGE_ORDER: List[str] = [
    "1-4 KW", "5-9 KW", "10-24 KW", "25-50 KW", "Above 50 KW", "Unknown/Invalid"
]

# All 24 Interactive Filter Dimensions (Config-driven, Rule #9)
FILTER_DIMENSIONS: List[Dict[str, Any]] = [
    # Band 1: Administrative Hierarchy (1-4)
    {"col": "DISCOM", "label": "1. DISCOM", "band": 1},
    {"col": "ZONE_NAME", "label": "2. Zone", "band": 1},
    {"col": "CIRCLE_NAME", "label": "3. Circle", "band": 1},
    {"col": "DIVISION_NAME", "label": "4. Division", "band": 1},
    # Band 2: Operational, Billing & Rule Flags (5-12)
    {"col": "OPR_FLG", "label": "5. OPR_FLAG", "band": 2},
    {"col": "TARIFF_CATEGORY", "label": "6. Tariff Category", "band": 2},
    {"col": "BILLED_FLAG", "label": "7. Billed Flag", "band": 2},
    {"col": "PAID_FLAG", "label": "8. Paid Flag", "band": 2},
    {"col": "OA_CONFIG", "label": "9. OA Config", "band": 2},
    {"col": "SMART_METER_FLAG", "label": "10. Smart Meter Flag", "band": 2},
    {"col": "LOAD_RANGE", "label": "11. Load Range", "band": 2},
    {"col": "CA_RULE_VALID", "label": "12. CA Rule (≤ ₹10k/kW)", "band": 2},
    # Band 3: Metering, Reading & Connection Profile (13-24)
    {"col": "SUPPLY_TYPE", "label": "13. SUPPLY_TYPE", "band": 3},
    {"col": "CONNECTION_TYPE", "label": "14. CONNECTION_TYPE", "band": 3},
    {"col": "CON_STATUS", "label": "15. CON_STATUS", "band": 3},
    {"col": "BILL_CYC_CD", "label": "16. BILL_CYC_CD", "band": 3},
    {"col": "MTR_TYPE_CD", "label": "17. MTR_TYPE_CD", "band": 3},
    {"col": "MTR_CONFIG_TY_CD", "label": "18. MTR_CONFIG_TY_CD", "band": 3},
    {"col": "MTR_MAKE", "label": "19. MTR_MAKE", "band": 3},
    {"col": "MR_SOURCE_CD", "label": "20. MR_SOURCE_CD", "band": 3},
    {"col": "METER_READ_REMARK", "label": "21. METER_READ_REMARK", "band": 3},
    {"col": "BILL_BASIS", "label": "22. BILL_BASIS", "band": 3},
    {"col": "INF_BILL", "label": "23. INF_BILL", "band": 3},
    {"col": "CMPRESYS_CODE", "label": "24. PRESYS_CD", "band": 3},
]

FILTER_COL_NAMES: List[str] = [d["col"] for d in FILTER_DIMENSIONS]
ALLOWED_FILTER_COLS = set(FILTER_COL_NAMES) | {"DIV_CODE", "DISTRICT"}

HIERARCHY_LEVEL_CHAINS: Dict[str, List[str]] = {
    "DISCOM": ["DISCOM"],
    "ZONE_NAME": ["DISCOM", "ZONE_NAME"],
    "CIRCLE_NAME": ["DISCOM", "ZONE_NAME", "CIRCLE_NAME"],
    "DIVISION_NAME": ["DISCOM", "ZONE_NAME", "CIRCLE_NAME", "DIV_CODE", "DIVISION_NAME"],
}

LEVEL_ALIAS: Dict[str, str] = {
    "discom": "DISCOM",
    "zone": "ZONE_NAME",
    "zone_name": "ZONE_NAME",
    "circle": "CIRCLE_NAME",
    "circle_name": "CIRCLE_NAME",
    "division": "DIVISION_NAME",
    "division_name": "DIVISION_NAME",
}

COLUMN_PRESETS: Dict[str, List[str]] = {
    "Standard Executive View": [
        "DISCOM_ACCT_ID", "ACCT_ID", "NAME", "DISCOM", "ZONE_NAME", "CIRCLE_NAME",
        "DIV_CODE", "DIVISION_NAME", "DISTRICT", "SUPPLY_TYPE", "TARIFF_CATEGORY",
        "LOAD", "LOAD_UNIT", "LOAD_KW", "LOAD_RANGE", "CON_STATUS", "OPR_FLG",
        "BILL_CYC_CD", "INF_BILL", "CA_RULE_VALID", "BILLED_FLAG", "PAID_FLAG",
        "LAST_BILL_DATE", "CONSUMPTION_CURR_MNTH", "CURRENT_ASSESSMENT",
        "CA_EX_SUBS", "TOTAL_PAY_AMT", "TOTAL_OUTSTANDING",
        "MTR_CONFIG_TY_CD", "OA_CONFIG", "SMART_METER_FLAG",
    ],
    "Billing & Financial": [
        "DISCOM_ACCT_ID", "ACCT_ID", "NAME", "DISCOM", "DIVISION_NAME",
        "SUPPLY_TYPE", "TARIFF_CATEGORY", "BILL_CYC_CD", "INF_BILL",
        "LAST_BILL_DATE", "BILLED_FLAG", "CONSUMPTION_CURR_MNTH", "BILLED_AMOUNT",
        "CURRENT_ASSESSMENT", "CA_RULE_VALID", "CA_EX_SUBS", "ENERGY_AMT",
        "NON_ENERGY_AMT", "PAY_AMT", "TOTAL_PAY_AMT", "PAID_FLAG", "PAY_DATE",
        "TOTAL_OUTSTANDING", "ARREAR",
    ],
    "Technical & Metering": [
        "DISCOM_ACCT_ID", "ACCT_ID", "NAME", "DISCOM", "DIVISION_NAME",
        "LOAD", "LOAD_UNIT", "LOAD_KW", "LOAD_RANGE", "BILL_CYC_CD",
        "SERIAL_NBR", "METER_BADGE_NO", "MTR_MAKE", "MTR_TYPE_CD",
        "MTR_CONFIG_TY_CD", "OA_CONFIG", "CMPRESYS_CODE", "SMART_METER_FLAG",
        "MR_SOURCE_CD", "OPENING_READING_KWH", "CLOSING_READING_KWH",
        "CONSUMPTION_CURR_MNTH", "POWER_FACTOR", "METER_READ_REMARK",
    ],
}

SEARCH_FIELDS: List[str] = [
    "DISCOM_ACCT_ID", "ACCT_ID", "NAME", "DIV_CODE", "DIVISION_NAME",
    "SERIAL_NBR", "METER_BADGE_NO", "SCNO", "KNO",
]

INTERNAL_HELPER_COLS = {"_HAS_CA"}

RAW_TEXT_NORMALIZE_COLS = [
    "OPR_FLG", "SUPPLY_TYPE", "CONNECTION_TYPE", "CON_STATUS", "BILL_CYC_CD",
    "MTR_TYPE_CD", "MTR_CONFIG_TY_CD", "MTR_MAKE", "MR_SOURCE_CD",
    "METER_READ_REMARK", "BILL_BASIS", "INF_BILL", "CMPRESYS_CODE",
]

# Pre-derived columns generated by earlier mri_discom_analyzer.py dossiers (dropped before canonical re-derivation)
LEGACY_DOSSIER_PREFIX_COLS = {
    "DISCOM_MAPPED", "ZONE_NAME", "CIRCLE_NAME", "DIV_CODE_MAPPED",
    "DIVISION_NAME", "DISTRICT_MAPPED", "LOAD_CATEGORY_MAPPED", "LOAD_RANGE",
    "LOAD_KW_CONVERTED", "TARIFF_CATEGORY", "BILL_CYC_CD_NORM", "INF_BILL_NORM",
    "CA_RULE_VALID", "SMART_METER_FLAG", "BILLED_FLAG", "PAID_FLAG",
    "OA_CONFIG_FLAG",
}


# ----------------- FORMATTING UTILITIES (RULE #8: INDIAN NUMBERING) -----------------
def format_in(val: Any, decimals: int = 0, prefix: str = "") -> str:
    """Formats numbers using Indian comma grouping (1,000; 1,00,000; 1,00,00,000)."""
    if val is None or (isinstance(val, float) and math.isnan(val)) or pd.isna(val) or val == "":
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


def format_currency_dual(val: Any) -> str:
    """Formats financial figures in ₹ Crores when >= 1 Cr, else exact ₹."""
    if val is None or pd.isna(val) or val == "":
        return "₹ 0.00"
    try:
        num = float(val)
    except (ValueError, TypeError):
        return str(val)
    abs_num = abs(num)
    sign = "-" if num < 0 else ""
    if abs_num >= 10_000_000:
        cr = abs_num / 10_000_000.0
        return f"{sign}₹ {format_in(cr, 2)} Cr"
    return format_in(num, 2, prefix="₹ ")


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name)).strip("_.")
    return cleaned or "mri_export"


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


# ----------------- PERIOD & DISCOM UTILITIES -----------------
def normalize_discom(d: Any) -> str:
    s = str(d).strip() if d is not None and not pd.isna(d) else ""
    if s.upper() in ("PUVNL", "PUVVNL"):
        return "PuVVNL"
    if s.upper() in ("DVVNL", "KESCO", "MVVNL", "PVVNL"):
        return s.upper()
    return s


def parse_folder_period(folder_path: str) -> Dict[str, str]:
    """Extracts Master Month (MM) and Master Year (YYYY) from folder name or filenames."""
    if not folder_path:
        return {"month": "", "month_name": "Unknown", "year": "", "code": "", "display": "Unknown"}

    base = os.path.basename(os.path.normpath(folder_path)).strip()
    m_dir = re.match(r"^(0[1-9]|1[0-2])(\d{4})$", base)
    if m_dir:
        m_str, y_str = m_dir.group(1), m_dir.group(2)
        return {
            "month": m_str,
            "month_name": MONTH_NAMES[m_str],
            "year": y_str,
            "code": f"{m_str}{y_str}",
            "display": f"{MONTH_NAMES[m_str]} {y_str}",
        }

    m_name = re.search(r"(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[_-]?(\d{4})", base, re.IGNORECASE)
    if m_name:
        m_str = MONTH_SHORT_TO_NUM[m_name.group(1).upper()]
        y_str = m_name.group(2)
        return {
            "month": m_str,
            "month_name": MONTH_NAMES[m_str],
            "year": y_str,
            "code": f"{m_str}{y_str}",
            "display": f"{MONTH_NAMES[m_str]} {y_str}",
        }

    # Probe filenames inside folder
    if os.path.isdir(folder_path):
        counts: Dict[Tuple[str, str], int] = {}
        for fpath in glob.glob(os.path.join(folder_path, "*", "*.csv.gz"))[:50] + glob.glob(os.path.join(folder_path, "*.csv.gz"))[:50]:
            m_f = re.search(r"_(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[_-]?(\d{4})", os.path.basename(fpath), re.IGNORECASE)
            if m_f:
                key = (MONTH_SHORT_TO_NUM[m_f.group(1).upper()], m_f.group(2))
                counts[key] = counts.get(key, 0) + 1
        if counts:
            (m_str, y_str), _ = max(counts.items(), key=lambda kv: kv[1])
            return {
                "month": m_str,
                "month_name": MONTH_NAMES[m_str],
                "year": y_str,
                "code": f"{m_str}{y_str}",
                "display": f"{MONTH_NAMES[m_str]} {y_str}",
            }

    digits = "".join(re.findall(r"\d+", base))
    if len(digits) >= 6 and 1 <= int(digits[:2]) <= 12:
        m_str, y_str = digits[:2], digits[-4:]
        return {
            "month": m_str,
            "month_name": MONTH_NAMES[m_str],
            "year": y_str,
            "code": f"{m_str}{y_str}",
            "display": f"{MONTH_NAMES[m_str]} {y_str}",
        }

    return {"month": "", "month_name": "Unknown", "year": "", "code": _sanitize_filename(base), "display": base or "Selected Source"}


# ----------------- DERIVED COLUMN HELPERS (PYTHON REFERENCE) -----------------
def derive_billed_flag(last_bill_date_str: Any, master_month: str, master_year: str) -> str:
    if not last_bill_date_str or pd.isna(last_bill_date_str) or not master_month or not master_year:
        return "Unbilled"
    s = str(last_bill_date_str).strip().upper()
    if not s or s in ("-", "NAN", "NULL", "NONE"):
        return "Unbilled"
    try:
        m_target_num = f"{int(master_month):02d}"
    except (ValueError, TypeError):
        return "Unbilled"
    m_short = MONTH_NUM_TO_SHORT.get(m_target_num, "")
    y_target = str(master_year).strip()
    y_short = y_target[-2:]

    match_dmy = re.search(r"(\d{1,2})[-/ ]([A-Z]{3})[-/ ](\d{2,4})", s)
    if match_dmy:
        d_mon, d_yr = match_dmy.group(2), match_dmy.group(3)
        yr_match = (d_yr == y_short) if len(d_yr) == 2 else (d_yr == y_target)
        return "Billed" if (d_mon == m_short and yr_match) else "Unbilled"

    match_num = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if match_num:
        return "Billed" if (match_num.group(1) == y_target and f"{int(match_num.group(2)):02d}" == m_target_num) else "Unbilled"

    match_num2 = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", s)
    if match_num2:
        return "Billed" if (f"{int(match_num2.group(2)):02d}" == m_target_num and match_num2.group(3) == y_target) else "Unbilled"

    return "Unbilled"


def derive_paid_flag(total_pay_amt_val: Any) -> str:
    if total_pay_amt_val is None or pd.isna(total_pay_amt_val):
        return "Unpaid"
    try:
        return "Paid" if float(total_pay_amt_val) > 0 else "Unpaid"
    except (ValueError, TypeError):
        return "Unpaid"


def derive_tariff_category(supply_type_val: Any) -> str:
    if supply_type_val is None or pd.isna(supply_type_val):
        return "Unknown"
    st = str(supply_type_val).strip().upper()
    if not st:
        return "Unknown"
    if st.startswith("10") and len(st) == 3:
        return "LMV-10"
    if st.startswith("11") and len(st) == 3:
        return "LMV-11"
    if st.startswith("1") and len(st) == 2 and st.isdigit():
        return "LMV-1"
    for digit in "23456789":
        if st.startswith(digit):
            return f"LMV-{digit}"
    for hv in ("H1", "H2", "H3", "H4"):
        if st.startswith(hv):
            return f"HV-{hv[1]}"
    return "Unknown"


def derive_oa_config(mtr_config_ty_cd: Any) -> str:
    if mtr_config_ty_cd is None or pd.isna(mtr_config_ty_cd):
        return "NO"
    return "YES" if "OA" in str(mtr_config_ty_cd).strip().upper() else "NO"


def derive_smart_meter_flag(cmpresys_cd: Any) -> str:
    if cmpresys_cd is None or pd.isna(cmpresys_cd):
        return "NO"
    return "YES" if "MD" in str(cmpresys_cd).strip().upper() else "NO"


def convert_load_kw_and_range(load_val: Any, unit_val: Any) -> Tuple[Optional[int], str]:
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


# ----------------- AUTHORITATIVE DIVISION MAPPING -----------------
def load_division_mapping_df(mapping_path: str = "") -> Tuple[pd.DataFrame, Dict[str, str], Dict[str, str]]:
    """
    Loads authoritative division hierarchy mapping as a DataFrame (for fast DuckDB SQL join)
    plus numeric-prefix mode evaluators for any unmapped division codes.
    """
    records: Dict[str, Dict[str, str]] = {}
    combined_refs: List[Dict[str, str]] = []

    if mapping_path and os.path.exists(mapping_path):
        try:
            xl = pd.ExcelFile(mapping_path)
            preferred = ["Major Divisions", "All Div as per Billed Oct-25"]
            ordered_sheets = [s for s in preferred if s in xl.sheet_names] + [s for s in xl.sheet_names if s not in preferred]
            for sheet in ordered_sheets:
                try:
                    df_s = xl.parse(sheet)
                except Exception:
                    continue
                cols_u = {str(c).strip().upper(): c for c in df_s.columns}
                code_c = cols_u.get("DIV_CODE") or cols_u.get("DIV_SP_ID")
                if not code_c:
                    continue
                name_c = cols_u.get("DIVISION NAME") or cols_u.get("DIV_NAME") or cols_u.get("DIVISION_NAME")
                circ_c = cols_u.get("CIRCLE NAME") or cols_u.get("CIRCLE_NAME")
                zone_c = cols_u.get("ZONE NAME") or cols_u.get("ZONE_NAME")
                disc_c = cols_u.get("DISCOM")
                dist_c = cols_u.get("DISTRICT")

                for _, row in df_s.iterrows():
                    code = str(row.get(code_c, "")).strip().upper()
                    if not code or code == "NAN":
                        continue
                    disc_val = normalize_discom(row.get(disc_c, "")) if disc_c else ""
                    zone_val = str(row.get(zone_c, "")).strip() if zone_c and not pd.isna(row.get(zone_c)) else ""
                    circ_val = str(row.get(circ_c, "")).strip() if circ_c and not pd.isna(row.get(circ_c)) else ""
                    name_val = str(row.get(name_c, "")).strip() if name_c and not pd.isna(row.get(name_c)) else ""
                    dist_val = str(row.get(dist_c, "")).strip() if dist_c and not pd.isna(row.get(dist_c)) else ""
                    combined_refs.append({"code": code, "circle": circ_val, "zone": zone_val, "discom": disc_val})
                    if code not in records:
                        records[code] = {
                            "DIV_CODE_MAP": code,
                            "DISCOM_MAP": disc_val,
                            "ZONE_MAP": zone_val,
                            "CIRCLE_MAP": circ_val,
                            "DIVISION_MAP": name_val or code,
                            "DISTRICT_MAP": dist_val or "-",
                        }
        except Exception as e:
            print(f"[Warning] Could not read division mapping {mapping_path}: {e}", file=sys.stderr)

    # Supplemental hierarchy file if present alongside mapping file
    if mapping_path:
        tmp_hir = os.path.join(os.path.dirname(mapping_path), "TMP_HIR - Copy.xlsx")
        if os.path.exists(tmp_hir):
            try:
                df_h = pd.read_excel(tmp_hir, sheet_name="all")
                for _, row in df_h.iterrows():
                    code = str(row.get("DIV_SP_ID", "")).strip().upper()
                    if not code or code == "NAN":
                        continue
                    combined_refs.append({
                        "code": code,
                        "circle": str(row.get("CIRCLE_NAME", "")).strip() if not pd.isna(row.get("CIRCLE_NAME")) else "",
                        "zone": str(row.get("ZONE_NAME", "")).strip() if not pd.isna(row.get("ZONE_NAME")) else "",
                        "discom": normalize_discom(row.get("DISCOM", "")),
                    })
            except Exception:
                pass

    d2_to_zone: Dict[str, str] = {}
    d4_to_circle: Dict[str, str] = {}
    if combined_refs:
        ref_df = pd.DataFrame(combined_refs).dropna()
        ref_df = ref_df[(ref_df["zone"] != "") | (ref_df["circle"] != "")]
        if not ref_df.empty:
            ref_df["num"] = ref_df["code"].astype(str).str.extract(r"(\d+)")
            ref_df["d2"] = ref_df["num"].str[:2]
            ref_df["d4"] = ref_df["num"].str[:4]
            z_df = ref_df[ref_df["zone"] != ""]
            c_df = ref_df[ref_df["circle"] != ""]
            if not z_df.empty:
                d2_to_zone = z_df.groupby("d2")["zone"].agg(lambda x: x.mode().iloc[0] if not x.empty else "").to_dict()
            if not c_df.empty:
                d4_to_circle = c_df.groupby("d4")["circle"].agg(lambda x: x.mode().iloc[0] if not x.empty else "").to_dict()

    map_df = pd.DataFrame(list(records.values())) if records else pd.DataFrame(
        columns=["DIV_CODE_MAP", "DISCOM_MAP", "ZONE_MAP", "CIRCLE_MAP", "DIVISION_MAP", "DISTRICT_MAP"]
    )
    return map_df, d2_to_zone, d4_to_circle


# ----------------- FILE DISCOVERY -----------------
def discover_master_files(base_dir: str) -> pd.DataFrame:
    """Scans base_dir for non-empty .csv.gz master billing registers (>500 bytes)."""
    if not base_dir or not os.path.isdir(base_dir):
        return pd.DataFrame()
    all_files = sorted(set(
        glob.glob(os.path.join(base_dir, "*", "*.csv.gz")) +
        glob.glob(os.path.join(base_dir, "*.csv.gz"))
    ))
    rows = []
    for f in all_files:
        try:
            sz = os.path.getsize(f)
        except OSError:
            continue
        if sz < 500:
            continue
        fname = os.path.basename(f)
        parent = os.path.basename(os.path.dirname(f)).upper()
        m = re.search(r"(DIV[0-9A-Za-z]+)", fname, re.IGNORECASE)
        div_code = m.group(1).upper() if m else ""
        discom = normalize_discom(parent) if parent in ("DVVNL", "KESCO", "MVVNL", "PUVVNL", "PUVNL", "PVVNL") else ""
        if not discom:
            if div_code.startswith("DIV1"):
                discom = "PVVNL"
            elif div_code.startswith("DIV2"):
                discom = "DVVNL"
            elif div_code.startswith("DIV3"):
                discom = "MVVNL"
            elif div_code.startswith("DIV4"):
                discom = "PuVVNL"
            elif div_code.startswith("DIV5"):
                discom = "KESCO"
            else:
                discom = "-"
        rows.append({
            "filepath": f.replace("\\", "/"),
            "discom": discom,
            "div_code": div_code,
            "filename": fname,
            "size_mb": round(sz / (1024 * 1024), 2),
        })
    return pd.DataFrame(rows)


# ----------------- DUCKDB VECTORIZED EXTRACTION TO PARQUET -----------------
def _build_derivation_sql(
    raw_cols: List[str],
    master_month: str,
    master_year: str,
    rate_per_kw: float,
    source_expr: str,
    base_where_sql: str,
) -> str:
    """
    Constructs a pure vectorized DuckDB SQL SELECT that enriches raw master columns with:
    - Authoritative administrative hierarchy (via LEFT JOIN div_map_tbl + numeric prefix fallback)
    - LOAD_KW & LOAD_RANGE (strict CEIL rules)
    - BILLED_FLAG (dynamic regex against master_month / master_year — NO hardcoding!)
    - PAID_FLAG, TARIFF_CATEGORY, OA_CONFIG, SMART_METER_FLAG, CA_RULE_VALID, DISCOM_ACCT_ID
    - Clean blank -> '-' normalization on filter columns (Zero Synthetic Data Policy, Rule #4)
    """
    cols_u = {c.upper(): c for c in raw_cols}

    def _raw_ref(name: str, default_sql: str = "''") -> str:
        c = cols_u.get(name.upper())
        return f"src.{_quote_ident(c)}" if c else default_sql

    m_pad = f"{int(master_month):02d}" if str(master_month).isdigit() and 1 <= int(master_month) <= 12 else ""
    m_short = MONTH_NUM_TO_SHORT.get(m_pad, "")
    y_full = str(master_year).strip() if str(master_year).strip().isdigit() else ""
    y_short = y_full[-2:] if len(y_full) >= 2 else ""

    if m_pad and m_short and y_full:
        lbd_expr = f"UPPER(TRIM(COALESCE({_raw_ref('LAST_BILL_DATE')}, '')))"
        billed_sql = f"""
            CASE
                WHEN {lbd_expr} IN ('', '-', 'NAN', 'NULL', 'NONE') THEN 'Unbilled'
                WHEN regexp_matches({lbd_expr}, '\\d{{1,2}}[-/ ]{m_short}[-/ ]{y_full}\\b') THEN 'Billed'
                WHEN regexp_matches({lbd_expr}, '\\d{{1,2}}[-/ ]{m_short}[-/ ]{y_short}\\b') THEN 'Billed'
                WHEN regexp_matches({lbd_expr}, '{y_full}[-/]0?{int(m_pad)}[-/]\\d{{1,2}}') THEN 'Billed'
                WHEN regexp_matches({lbd_expr}, '\\d{{1,2}}[-/]0?{int(m_pad)}[-/]{y_full}') THEN 'Billed'
                ELSE 'Unbilled'
            END
        """
    else:
        billed_sql = "'Unbilled'"

    load_raw = f"TRY_CAST(NULLIF(TRIM({_raw_ref('LOAD')}), '') AS DOUBLE)"
    unit_raw = f"UPPER(TRIM(COALESCE({_raw_ref('LOAD_UNIT')}, '')))"
    load_kw_expr = f"""
        CASE
            WHEN {load_raw} > 0 AND {unit_raw} IN ('KW', 'KVA', 'BHP') THEN
                CAST(CEIL(
                    CEIL({load_raw}) *
                    CASE {unit_raw}
                        WHEN 'KW' THEN 1.0
                        WHEN 'KVA' THEN 0.9
                        WHEN 'BHP' THEN 0.746
                    END
                ) AS BIGINT)
            ELSE NULL
        END
    """

    st_expr = f"UPPER(TRIM(COALESCE({_raw_ref('SUPPLY_TYPE')}, '')))"
    tariff_sql = f"""
        CASE
            WHEN {st_expr} = '' THEN 'Unknown'
            WHEN starts_with({st_expr}, '10') AND length({st_expr}) = 3 THEN 'LMV-10'
            WHEN starts_with({st_expr}, '11') AND length({st_expr}) = 3 THEN 'LMV-11'
            WHEN starts_with({st_expr}, '1') AND length({st_expr}) = 2 AND regexp_matches({st_expr}, '^1[0-9]$') THEN 'LMV-1'
            WHEN starts_with({st_expr}, '2') THEN 'LMV-2'
            WHEN starts_with({st_expr}, '3') THEN 'LMV-3'
            WHEN starts_with({st_expr}, '4') THEN 'LMV-4'
            WHEN starts_with({st_expr}, '5') THEN 'LMV-5'
            WHEN starts_with({st_expr}, '6') THEN 'LMV-6'
            WHEN starts_with({st_expr}, '7') THEN 'LMV-7'
            WHEN starts_with({st_expr}, '8') THEN 'LMV-8'
            WHEN starts_with({st_expr}, '9') THEN 'LMV-9'
            WHEN starts_with({st_expr}, 'H1') THEN 'HV-1'
            WHEN starts_with({st_expr}, 'H2') THEN 'HV-2'
            WHEN starts_with({st_expr}, 'H3') THEN 'HV-3'
            WHEN starts_with({st_expr}, 'H4') THEN 'HV-4'
            ELSE 'Unknown'
        END
    """

    div_code_expr = f"UPPER(TRIM(COALESCE({_raw_ref('DIV_CODE')}, '')))"
    digits_expr = f"regexp_replace({div_code_expr}, '[^0-9]', '', 'g')"
    discom_fallback = f"""
        CASE substr({digits_expr}, 1, 1)
            WHEN '1' THEN 'PVVNL'
            WHEN '2' THEN 'DVVNL'
            WHEN '3' THEN 'MVVNL'
            WHEN '4' THEN 'PuVVNL'
            WHEN '5' THEN 'KESCO'
            ELSE '-'
        END
    """
    discom_expr = f"""
        CASE
            WHEN UPPER(TRIM(COALESCE(dm.DISCOM_MAP, ''))) IN ('PUVNL', 'PUVVNL') THEN 'PuVVNL'
            WHEN NULLIF(TRIM(COALESCE(dm.DISCOM_MAP, '')), '') IS NOT NULL THEN TRIM(dm.DISCOM_MAP)
            ELSE ({discom_fallback})
        END
    """
    zone_expr = f"COALESCE(NULLIF(TRIM(dm.ZONE_MAP), ''), NULLIF(z2.ZONE_FALLBACK, ''), ({discom_fallback}) || ' Zone ' || substr({digits_expr}, 1, 2))"
    circle_expr = f"COALESCE(NULLIF(TRIM(dm.CIRCLE_MAP), ''), NULLIF(c4.CIRCLE_FALLBACK, ''), ({discom_fallback}) || ' Circle ' || substr({digits_expr}, 1, 4))"
    div_name_expr = f"COALESCE(NULLIF(TRIM(dm.DIVISION_MAP), ''), NULLIF({div_code_expr}, ''), '-')"
    district_expr = "COALESCE(NULLIF(TRIM(dm.DISTRICT_MAP), ''), '-')"

    ca_num_expr = f"TRY_CAST(NULLIF(TRIM({_raw_ref('CURRENT_ASSESSMENT')}), '') AS DOUBLE)"
    pay_num_expr = f"COALESCE(TRY_CAST(NULLIF(TRIM({_raw_ref('TOTAL_PAY_AMT')}), '') AS DOUBLE), 0.0)"
    ca_ex_subs_num = f"COALESCE(TRY_CAST(NULLIF(TRIM({_raw_ref('CA_EX_SUBS')}), '') AS DOUBLE), 0.0)"
    cons_num_expr = f"COALESCE(TRY_CAST(NULLIF(TRIM({_raw_ref('CONSUMPTION_CURR_MNTH')}), '') AS DOUBLE), 0.0)"
    out_num_expr = f"COALESCE(TRY_CAST(NULLIF(TRIM({_raw_ref('TOTAL_OUTSTANDING')}), '') AS DOUBLE), 0.0)"
    billed_amt_expr = f"COALESCE(TRY_CAST(NULLIF(TRIM({_raw_ref('BILLED_AMOUNT')}), '') AS DOUBLE), 0.0)"
    arrear_expr = f"COALESCE(TRY_CAST(NULLIF(TRIM({_raw_ref('ARREAR')}), '') AS DOUBLE), 0.0)"

    # Keep all original raw columns except ones we explicitly emit in canonical typed/normalized form
    override_upper = {
        "DISCOM", "ZONE_NAME", "CIRCLE_NAME", "DIV_CODE", "DIVISION_NAME", "DISTRICT",
        "DISCOM_ACCT_ID", "LOAD_KW", "LOAD_RANGE", "TARIFF_CATEGORY",
        "BILLED_FLAG", "PAID_FLAG", "OA_CONFIG", "SMART_METER_FLAG", "CA_RULE_VALID",
        "_HAS_CA", "CONSUMPTION_CURR_MNTH", "CURRENT_ASSESSMENT", "CA_EX_SUBS",
        "TOTAL_PAY_AMT", "TOTAL_OUTSTANDING", "BILLED_AMOUNT", "ARREAR",
        *RAW_TEXT_NORMALIZE_COLS,
    }
    pass_through_selects = [
        f"src.{_quote_ident(c)} AS {_quote_ident(c.upper())}"
        for c in raw_cols
        if c.upper() not in override_upper and c.upper() not in LEGACY_DOSSIER_PREFIX_COLS
    ]

    norm_selects = []
    for nc in RAW_TEXT_NORMALIZE_COLS:
        norm_selects.append(
            f"COALESCE(NULLIF(UPPER(TRIM(COALESCE({_raw_ref(nc)}, ''))), ''), '-') AS {_quote_ident(nc)}"
        )

    acct_expr = f"TRIM(COALESCE({_raw_ref('ACCT_ID')}, ''))"
    base_ctes = f"""
        WITH raw_src AS (
            SELECT
                *,
                {load_kw_expr} AS _LOAD_KW_CALC
            FROM {source_expr} AS src
            WHERE {base_where_sql}
        )
        SELECT
            {discom_expr} AS "DISCOM",
            {zone_expr} AS "ZONE_NAME",
            {circle_expr} AS "CIRCLE_NAME",
            COALESCE(NULLIF({div_code_expr}, ''), '-') AS "DIV_CODE",
            {div_name_expr} AS "DIVISION_NAME",
            {district_expr} AS "DISTRICT",
            CASE
                WHEN UPPER({acct_expr}) IN ('', '-', 'NAN', 'NULL', 'NONE') THEN ''
                ELSE UPPER({discom_expr}) || '_' || {acct_expr}
            END AS "DISCOM_ACCT_ID",
            src._LOAD_KW_CALC AS "LOAD_KW",
            CASE
                WHEN src._LOAD_KW_CALC BETWEEN 1 AND 4 THEN '1-4 KW'
                WHEN src._LOAD_KW_CALC BETWEEN 5 AND 9 THEN '5-9 KW'
                WHEN src._LOAD_KW_CALC BETWEEN 10 AND 24 THEN '10-24 KW'
                WHEN src._LOAD_KW_CALC BETWEEN 25 AND 50 THEN '25-50 KW'
                WHEN src._LOAD_KW_CALC > 50 THEN 'Above 50 KW'
                ELSE 'Unknown/Invalid'
            END AS "LOAD_RANGE",
            {tariff_sql} AS "TARIFF_CATEGORY",
            {billed_sql} AS "BILLED_FLAG",
            CASE WHEN {pay_num_expr} > 0 THEN 'Paid' ELSE 'Unpaid' END AS "PAID_FLAG",
            CASE WHEN UPPER(COALESCE({_raw_ref('MTR_CONFIG_TY_CD')}, '')) LIKE '%OA%' THEN 'YES' ELSE 'NO' END AS "OA_CONFIG",
            CASE WHEN UPPER(COALESCE({_raw_ref('CMPRESYS_CODE')}, '')) LIKE '%MD%' THEN 'YES' ELSE 'NO' END AS "SMART_METER_FLAG",
            CASE
                WHEN {ca_num_expr} IS NOT NULL AND {ca_num_expr} >= 0.0 AND {ca_num_expr} <= (src._LOAD_KW_CALC * {float(rate_per_kw)}) THEN 'YES'
                ELSE 'NO'
            END AS "CA_RULE_VALID",
            ({ca_num_expr} IS NOT NULL) AS "_HAS_CA",
            {cons_num_expr} AS "CONSUMPTION_CURR_MNTH",
            COALESCE({ca_num_expr}, 0.0) AS "CURRENT_ASSESSMENT",
            {ca_ex_subs_num} AS "CA_EX_SUBS",
            {pay_num_expr} AS "TOTAL_PAY_AMT",
            {out_num_expr} AS "TOTAL_OUTSTANDING",
            {billed_amt_expr} AS "BILLED_AMOUNT",
            {arrear_expr} AS "ARREAR",
            {", ".join(norm_selects)},
            {", ".join(pass_through_selects)}
        FROM raw_src src
        LEFT JOIN div_map_tbl dm ON {div_code_expr} = dm.DIV_CODE_MAP
        LEFT JOIN d2_zone_tbl z2 ON substr({digits_expr}, 1, 2) = z2.D2
        LEFT JOIN d4_circle_tbl c4 ON substr({digits_expr}, 1, 4) = c4.D4
        WHERE src._LOAD_KW_CALC >= 5
    """
    return base_ctes


def _register_mapping_tables(con: duckdb.DuckDBPyConnection, mapping_path: str):
    map_df, d2_to_zone, d4_to_circle = load_division_mapping_df(mapping_path)
    z2_df = pd.DataFrame([{"D2": k, "ZONE_FALLBACK": v} for k, v in d2_to_zone.items()]) if d2_to_zone else pd.DataFrame(columns=["D2", "ZONE_FALLBACK"])
    c4_df = pd.DataFrame([{"D4": k, "CIRCLE_FALLBACK": v} for k, v in d4_to_circle.items()]) if d4_to_circle else pd.DataFrame(columns=["D4", "CIRCLE_FALLBACK"])
    con.register("div_map_tbl", map_df)
    con.register("d2_zone_tbl", z2_df)
    con.register("d4_circle_tbl", c4_df)


def _save_cache_meta(meta_path: str, meta: Dict[str, Any]):
    with open(meta_path, "w", encoding="utf-8") as mf:
        json.dump(meta, mf, indent=2)


def build_parquet_from_master_dir(
    input_dir: str,
    cache_dir: str = DEFAULT_CACHE_DIR,
    mapping_path: str = "",
    master_month: str = "",
    master_year: str = "",
    rate_per_kw: float = DEFAULT_RATE_PER_KW,
    force_refresh: bool = False,
    progress_callback=None,
) -> Tuple[str, Dict[str, Any]]:
    """
    Extracts all qualifying records (OPR_FLG='Y', converted LOAD_KW >= 5) from raw .csv.gz
    master billing registers using dynamic host-aware DuckDB SQL (Rule 14.12):
    - Dynamic threads, memory_limit, temp_directory, max_temp_directory_size & cache hygiene
    - RAM-scaled batched execution across large DISCOM file sets
    - Standard multi-file reads first, enabling union_by_name=true ONLY on schema mismatch
    """
    os.makedirs(cache_dir, exist_ok=True)
    period = parse_folder_period(input_dir)
    eff_month = master_month.strip().zfill(2) if master_month.strip().isdigit() else period["month"]
    eff_year = master_year.strip() if master_year.strip().isdigit() else period["year"]
    period_code = f"{eff_month}{eff_year}" if (eff_month and eff_year) else (period["code"] or "dataset")
    period_label = f"{MONTH_NAMES.get(eff_month, '')} {eff_year}".strip() if (eff_month and eff_year) else period["display"]

    parquet_path = os.path.join(cache_dir, f"{period_code}_mri_dataset.parquet")
    meta_path = os.path.join(cache_dir, f"{period_code}_mri_metadata.json")

    if os.path.exists(parquet_path) and os.path.exists(meta_path) and not force_refresh:
        try:
            with open(meta_path, "r", encoding="utf-8") as mf:
                meta = json.load(mf)
            if (
                meta.get("source_dir") == os.path.abspath(input_dir)
                and meta.get("master_month") == eff_month
                and meta.get("master_year") == eff_year
                and float(meta.get("rate_per_kw", DEFAULT_RATE_PER_KW)) == float(rate_per_kw)
            ):
                return parquet_path, meta
        except Exception:
            pass

    t0 = time.time()
    catalog = discover_master_files(input_dir)
    if catalog.empty:
        raise FileNotFoundError(f"No valid .csv.gz master billing files found in: {input_dir}")

    flist = catalog["filepath"].tolist()
    total_mb = round(float(catalog["size_mb"].sum()), 2)
    res_cfg = get_duckdb_resource_config()
    if progress_callback:
        progress_callback(
            0.05,
            f"Discovered {len(flist)} files ({total_mb:.1f} MB). "
            f"DuckDB: {res_cfg['threads']} thr, {res_cfg['memory_limit']}, spill={res_cfg['max_temp_directory_size']}...",
        )

    con = duckdb.connect(database=":memory:")
    try:
        configure_duckdb_connection(con, preserve_order=False, resource_cfg=res_cfg)
        _register_mapping_tables(con, mapping_path)

        sample_cols = [
            r[0] for r in con.execute(
                "DESCRIBE SELECT * FROM read_csv_auto(?, all_varchar=true, ignore_errors=true)",
                [flist[0]]
            ).fetchall()
        ]
        cols_u = {c.upper(): c for c in sample_cols}
        opr_col = cols_u.get("OPR_FLG") or cols_u.get("OPR_FLAG")
        if not opr_col:
            raise ValueError("Required column OPR_FLG not found in source CSV header.")

        base_where = f"UPPER(TRIM(COALESCE({_quote_ident(opr_col)}, ''))) = 'Y'"
        part_files: List[str] = []
        discom_groups = list(catalog.groupby("discom"))
        tmp_dir = os.path.join(res_cfg["temp_directory"], f"_shards_{period_code}_{int(t0)}")
        os.makedirs(tmp_dir, exist_ok=True)
        union_used = False

        try:
            for idx, (discom, grp) in enumerate(discom_groups):
                g_files = grp["filepath"].tolist()
                g_sizes = grp["size_mb"].tolist()
                batch_sz = _compute_file_batch_size(g_sizes, res_cfg["memory_bytes"])
                batches = [g_files[i:i + batch_sz] for i in range(0, len(g_files), batch_sz)]
                for b_idx, b_files in enumerate(batches):
                    if progress_callback:
                        frac = 0.08 + 0.80 * ((idx + b_idx / max(1, len(batches))) / max(1, len(discom_groups)))
                        progress_callback(frac, f"DuckDB extracting {discom} batch {b_idx + 1}/{len(batches)} ({len(b_files)} files)...")
                    part_path = os.path.join(tmp_dir, f"{_sanitize_filename(discom)}_b{b_idx}.parquet").replace("\\", "/")
                    flist_sql = "[" + ", ".join("'" + p.replace("'", "''") + "'" for p in b_files) + "]"
                    src_std = f"read_csv_auto({flist_sql}, all_varchar=true, ignore_errors=true)"
                    sel_std = _build_derivation_sql(sample_cols, eff_month, eff_year, rate_per_kw, src_std, base_where)
                    try:
                        con.execute(f"COPY ({sel_std}) TO '{part_path}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000)")
                    except Exception as e:
                        if not _is_schema_mismatch_error(e):
                            raise
                        union_used = True
                        print(f"[Info] Schema mismatch in {discom} batch {b_idx + 1}; retrying with union_by_name=true", file=sys.stderr)
                        src_uni = f"read_csv_auto({flist_sql}, all_varchar=true, union_by_name=true, ignore_errors=true)"
                        sel_uni = _build_derivation_sql(sample_cols, eff_month, eff_year, rate_per_kw, src_uni, base_where)
                        con.execute(f"COPY ({sel_uni}) TO '{part_path}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000)")
                    part_files.append(part_path)

            if progress_callback:
                progress_callback(0.92, "Merging Parquet shards into unified ZSTD dataset...")

            tmp_out = parquet_path + ".tmp"
            p_sql = "[" + ", ".join("'" + p.replace("'", "''") + "'" for p in part_files) + "]"
            try:
                con.execute(f"COPY (SELECT * FROM read_parquet({p_sql})) TO '{tmp_out.replace(os.sep, '/')}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000)")
            except Exception as e:
                if not _is_schema_mismatch_error(e):
                    raise
                union_used = True
                print("[Info] Shard schema mismatch detected; merging with union_by_name=true", file=sys.stderr)
                con.execute(f"COPY (SELECT * FROM read_parquet({p_sql}, union_by_name=true)) TO '{tmp_out.replace(os.sep, '/')}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000)")
            os.replace(tmp_out, parquet_path)

            row_cnt = int(con.execute("SELECT COUNT(*) FROM read_parquet(?)", [parquet_path]).fetchone()[0])
            col_cnt = len(con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall())
        finally:
            for pf in part_files:
                try:
                    os.remove(pf)
                except OSError:
                    pass
            try:
                os.rmdir(tmp_dir)
            except OSError:
                pass
    finally:
        con.close()

    elapsed = round(time.time() - t0, 2)
    meta = {
        "parquet_path": os.path.abspath(parquet_path),
        "source_dir": os.path.abspath(input_dir),
        "mapping_file": os.path.abspath(mapping_path) if mapping_path else "",
        "source_type": "raw_master_dir",
        "files_processed": len(flist),
        "source_size_mb": total_mb,
        "union_by_name_triggered": union_used,
        "duckdb_resources": {k: res_cfg[k] for k in ("threads", "memory_limit", "max_temp_directory_size")},
        "master_month": eff_month,
        "master_year": eff_year,
        "billing_period_code": period_code,
        "billing_month_label": period_label,
        "rate_per_kw": float(rate_per_kw),
        "row_count": row_cnt,
        "column_count": col_cnt,
        "parquet_size_mb": round(os.path.getsize(parquet_path) / (1024 * 1024), 2),
        "build_seconds": elapsed,
        "processed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_cache_meta(meta_path, meta)
    if progress_callback:
        progress_callback(1.0, f"Parquet cache ready: {format_in(row_cnt)} rows in {elapsed}s.")
    return parquet_path, meta


def build_parquet_from_dossier_csv(
    csv_gz_path: str,
    cache_dir: str = DEFAULT_CACHE_DIR,
    mapping_path: str = DEFAULT_MAPPING_FILE,
    master_month: str = "",
    master_year: str = "",
    rate_per_kw: float = DEFAULT_RATE_PER_KW,
    force_refresh: bool = False,
    progress_callback=None,
) -> Tuple[str, Dict[str, Any]]:
    """
    Bootstraps a canonical DuckDB Parquet dataset from an existing consolidated dossier CSV/CSV.GZ
    (e.g., output/consumer_dossiers/ALL_UP_matching.csv.gz) without re-scanning all raw DISCOM files.
    """
    if not os.path.exists(csv_gz_path):
        raise FileNotFoundError(f"Bootstrap dossier file not found: {csv_gz_path}")

    os.makedirs(cache_dir, exist_ok=True)
    eff_month = master_month.strip().zfill(2) if master_month.strip().isdigit() else ""
    eff_year = master_year.strip() if master_year.strip().isdigit() else ""
    if not (eff_month and eff_year):
        run_meta_guess = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(csv_gz_path))), "run_metadata.json")
        if os.path.exists(run_meta_guess):
            try:
                rm = json.load(open(run_meta_guess, "r", encoding="utf-8"))
                pc = str(rm.get("billing_period_code", ""))
                if re.match(r"^(0[1-9]|1[0-2])\d{4}$", pc):
                    eff_month, eff_year = pc[:2], pc[2:]
            except Exception:
                pass
    period_code = f"{eff_month}{eff_year}" if (eff_month and eff_year) else "mri_bootstrap"
    period_label = f"{MONTH_NAMES.get(eff_month, '')} {eff_year}".strip() if (eff_month and eff_year) else "Master Billing Dataset"

    parquet_path = os.path.join(cache_dir, f"{period_code}_mri_dataset.parquet")
    meta_path = os.path.join(cache_dir, f"{period_code}_mri_metadata.json")

    if os.path.exists(parquet_path) and os.path.exists(meta_path) and not force_refresh:
        try:
            meta = json.load(open(meta_path, "r", encoding="utf-8"))
            if meta.get("row_count", 0) > 0:
                return parquet_path, meta
        except Exception:
            pass

    t0 = time.time()
    if progress_callback:
        progress_callback(0.1, f"Converting {os.path.basename(csv_gz_path)} to ZSTD Parquet via DuckDB...")

    con = duckdb.connect(database=":memory:")
    try:
        configure_duckdb_connection(con, preserve_order=False)
        _register_mapping_tables(con, mapping_path)

        norm_path = csv_gz_path.replace("\\", "/")
        raw_cols = [
            r[0] for r in con.execute(
                "DESCRIBE SELECT * FROM read_csv_auto(?, all_varchar=true, ignore_errors=true)",
                [norm_path]
            ).fetchall()
        ]
        cols_u = {c.upper(): c for c in raw_cols}
        opr_col = cols_u.get("OPR_FLG") or cols_u.get("OPR_FLAG")
        base_where = f"UPPER(TRIM(COALESCE({_quote_ident(opr_col)}, ''))) = 'Y'" if opr_col else "1=1"
        src_expr = f"read_csv_auto('{norm_path.replace(chr(39), chr(39)*2)}', all_varchar=true, ignore_errors=true)"
        select_sql = _build_derivation_sql(raw_cols, eff_month, eff_year, rate_per_kw, src_expr, base_where)

        tmp_out = parquet_path + ".tmp"
        con.execute(f"COPY ({select_sql}) TO '{tmp_out.replace(os.sep, '/')}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000)")
        os.replace(tmp_out, parquet_path)

        row_cnt = int(con.execute("SELECT COUNT(*) FROM read_parquet(?)", [parquet_path]).fetchone()[0])
        col_cnt = len(con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall())
    finally:
        con.close()

    elapsed = round(time.time() - t0, 2)
    meta = {
        "parquet_path": os.path.abspath(parquet_path),
        "source_dir": os.path.abspath(csv_gz_path),
        "source_type": "bootstrap_dossier",
        "files_processed": 1,
        "master_month": eff_month,
        "master_year": eff_year,
        "billing_period_code": period_code,
        "billing_month_label": period_label,
        "rate_per_kw": float(rate_per_kw),
        "row_count": row_cnt,
        "column_count": col_cnt,
        "parquet_size_mb": round(os.path.getsize(parquet_path) / (1024 * 1024), 2),
        "build_seconds": elapsed,
        "processed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_cache_meta(meta_path, meta)
    if progress_callback:
        progress_callback(1.0, f"Parquet cache ready: {format_in(row_cnt)} rows in {elapsed}s.")
    return parquet_path, meta


def list_cached_parquets(cache_dir: str = DEFAULT_CACHE_DIR) -> List[Dict[str, Any]]:
    """Lists available Parquet caches in cache_dir with metadata, newest first."""
    if not os.path.isdir(cache_dir):
        return []
    items = []
    for p in glob.glob(os.path.join(cache_dir, "*_mri_dataset.parquet")):
        mp = p.replace("_mri_dataset.parquet", "_mri_metadata.json")
        meta = {}
        if os.path.exists(mp):
            try:
                meta = json.load(open(mp, "r", encoding="utf-8"))
            except Exception:
                meta = {}
        meta.setdefault("parquet_path", os.path.abspath(p))
        meta.setdefault("billing_month_label", os.path.basename(p))
        meta.setdefault("parquet_size_mb", round(os.path.getsize(p) / (1024 * 1024), 2))
        items.append(meta)
    items.sort(key=lambda x: x.get("processed_at", ""), reverse=True)
    return items


# ----------------- PARAMETERIZED DUCKDB QUERY HELPERS -----------------
def _connect_ro() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(database=":memory:")
    configure_duckdb_connection(con, preserve_order=False)
    return con


def get_parquet_columns(parquet_path: str, include_internal: bool = False) -> List[str]:
    con = _connect_ro()
    try:
        cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
    finally:
        con.close()
    if include_internal:
        return cols
    return [c for c in cols if c not in INTERNAL_HELPER_COLS]


def _cohort_clause(cohort: str) -> str:
    c = (cohort or "all").strip().lower()
    if c in ("all", "matching", "total"):
        return ""
    if c == "billed":
        return '"BILLED_FLAG" = \'Billed\''
    if c == "unbilled":
        return '"BILLED_FLAG" = \'Unbilled\''
    if c in ("paid", "paying"):
        return '"PAID_FLAG" = \'Paid\''
    if c == "unpaid":
        return '"PAID_FLAG" = \'Unpaid\''
    if c == "ca":
        return '"_HAS_CA" = TRUE'
    if c == "ca_valid":
        return '"CA_RULE_VALID" = \'YES\''
    if c in ("outstanding", "dues"):
        return 'COALESCE("TOTAL_OUTSTANDING", 0.0) > 0'
    return ""


def _build_where(
    filters: Optional[Dict[str, Sequence[str]]],
    exclude_col: Optional[str] = None,
    cohort: str = "all",
    search_term: str = "",
    available_cols: Optional[Iterable[str]] = None,
) -> Tuple[str, List[Any]]:
    clauses: List[str] = []
    params: List[Any] = []
    avail_set = set(available_cols) if available_cols is not None else None

    if filters:
        for col, vals in filters.items():
            if col == exclude_col:
                continue
            if col not in ALLOWED_FILTER_COLS:
                continue
            if avail_set is not None and col not in avail_set:
                continue
            if vals is None:
                continue
            clean_vals = [str(v) for v in vals]
            if len(clean_vals) == 0:
                clauses.append("1 = 0")
            else:
                placeholders = ", ".join(["?"] * len(clean_vals))
                clauses.append(f"{_quote_ident(col)} IN ({placeholders})")
                params.extend(clean_vals)

    c_sql = _cohort_clause(cohort)
    if c_sql:
        clauses.append(c_sql)

    s_term = (search_term or "").strip().upper()
    if s_term:
        s_cols = [sc for sc in SEARCH_FIELDS if (avail_set is None or sc in avail_set)]
        if s_cols:
            like_val = f"%{s_term}%"
            or_parts = [f"UPPER(COALESCE(CAST({_quote_ident(sc)} AS VARCHAR), '')) LIKE ?" for sc in s_cols]
            clauses.append("(" + " OR ".join(or_parts) + ")")
            params.extend([like_val] * len(s_cols))

    return (" AND ".join(clauses) if clauses else "1 = 1"), params


def query_unfiltered_domains(parquet_path: str, cols: Optional[List[str]] = None) -> Dict[str, List[str]]:
    """Loads full distinct option domains for all configured filter columns in one fast DuckDB pass."""
    target_cols = cols or FILTER_COL_NAMES
    con = _connect_ro()
    try:
        avail = {r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()}
        domains: Dict[str, List[str]] = {}
        for col in target_cols:
            if col not in avail:
                domains[col] = []
                continue
            vals = [
                str(r[0]) for r in con.execute(
                    f"SELECT DISTINCT {_quote_ident(col)} FROM read_parquet(?) WHERE {_quote_ident(col)} IS NOT NULL ORDER BY 1",
                    [parquet_path]
                ).fetchall()
            ]
            if col == "LOAD_RANGE":
                vals_set = set(vals)
                vals = [r for r in LOAD_RANGE_ORDER if r in vals_set] + sorted(vals_set - set(LOAD_RANGE_ORDER))
            domains[col] = vals
        return domains
    finally:
        con.close()


def query_omnidirectional_options(
    parquet_path: str,
    active_filters: Dict[str, Sequence[str]],
    master_domains: Dict[str, List[str]],
    target_cols: Optional[List[str]] = None,
) -> Dict[str, List[str]]:
    """
    True Rule #12 omnidirectional cascading options via DuckDB SQL:
    For each filter column, applies active criteria on ALL OTHER columns while excluding itself.
    When no other filter is narrowed, returns cached master_domains directly with zero query overhead.
    """
    targets = target_cols or FILTER_COL_NAMES
    narrowed_cols = [c for c, vals in (active_filters or {}).items() if c in master_domains and len(vals) < len(master_domains[c])]
    narrowed_set = set(narrowed_cols)
    con = _connect_ro()
    try:
        avail = set(master_domains.keys())
        result: Dict[str, List[str]] = {}
        for col in targets:
            other_narrowed = narrowed_set - {col}
            if not other_narrowed:
                result[col] = master_domains.get(col, [])
                continue
            narrowed_dict = {c: active_filters[c] for c in other_narrowed}
            where_sql, params = _build_where(narrowed_dict, exclude_col=col, available_cols=avail)
            rows = con.execute(
                f"SELECT DISTINCT {_quote_ident(col)} FROM read_parquet(?) WHERE {where_sql} AND {_quote_ident(col)} IS NOT NULL ORDER BY 1",
                [parquet_path] + params
            ).fetchall()
            vals = [str(r[0]) for r in rows]
            if col == "LOAD_RANGE":
                vals_set = set(vals)
                vals = [r for r in LOAD_RANGE_ORDER if r in vals_set] + sorted(vals_set - set(LOAD_RANGE_ORDER))
            result[col] = vals
        return result
    finally:
        con.close()


def query_kpi_summary(parquet_path: str, filters: Optional[Dict[str, Sequence[str]]] = None) -> Dict[str, Any]:
    """Calculates all 8 Open Access KPI metrics + CA accounts strictly via DuckDB SQL."""
    con = _connect_ro()
    try:
        avail = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        where_sql, params = _build_where(filters, available_cols=avail)
        sql = f"""
            SELECT
                COUNT(DISTINCT NULLIF("DISCOM_ACCT_ID", '')) AS total_consumers,
                COUNT(*) AS total_rows,
                COUNT(DISTINCT CASE WHEN "BILLED_FLAG" = 'Billed' THEN NULLIF("DISCOM_ACCT_ID", '') END) AS billed_consumers,
                COUNT(DISTINCT CASE WHEN "BILLED_FLAG" = 'Unbilled' THEN NULLIF("DISCOM_ACCT_ID", '') END) AS unbilled_consumers,
                COALESCE(SUM("CONSUMPTION_CURR_MNTH"), 0.0) AS sold_units_kwh,
                COALESCE(SUM("CURRENT_ASSESSMENT"), 0.0) AS current_assessment,
                COALESCE(SUM(CASE WHEN "_HAS_CA" THEN 1 ELSE 0 END), 0) AS ca_consumers,
                COALESCE(SUM("CA_EX_SUBS"), 0.0) AS ca_ex_subs,
                COUNT(DISTINCT CASE WHEN "PAID_FLAG" = 'Paid' THEN NULLIF("DISCOM_ACCT_ID", '') END) AS payment_count,
                COALESCE(SUM("TOTAL_PAY_AMT"), 0.0) AS payment_amount,
                COALESCE(SUM("TOTAL_OUTSTANDING"), 0.0) AS total_outstanding,
                COUNT(CASE WHEN COALESCE("TOTAL_OUTSTANDING", 0.0) > 0 THEN 1 END) AS outstanding_consumers
            FROM read_parquet(?)
            WHERE {where_sql}
        """
        r = con.execute(sql, [parquet_path] + params).fetchone()
    finally:
        con.close()

    tot_c = int(r[0] or 0)
    tot_rows = int(r[1] or 0)
    b_c = int(r[2] or 0)
    unb_c = max(0, tot_c - b_c)
    sold_kwh = float(r[4] or 0.0)
    return {
        "total_consumers": tot_c,
        "total_rows": tot_rows,
        "billed_consumers": b_c,
        "unbilled_consumers": unb_c,
        "billing_ratio": round((b_c / tot_c * 100.0), 2) if tot_c > 0 else 0.0,
        "sold_units_kwh": round(sold_kwh, 2),
        "sold_units_mu": round(sold_kwh / 1e6, 4),
        "current_assessment": round(float(r[5] or 0.0), 2),
        "ca_consumers": int(r[6] or 0),
        "ca_ex_subs": round(float(r[7] or 0.0), 2),
        "payment_count": int(r[8] or 0),
        "payment_amount": round(float(r[9] or 0.0), 2),
        "total_outstanding": round(float(r[10] or 0.0), 2),
        "outstanding_consumers": int(r[11] or 0),
    }


def _agg_metrics_sql() -> str:
    return """
        COUNT(DISTINCT NULLIF("DISCOM_ACCT_ID", '')) AS "Total Consumers",
        COUNT(DISTINCT CASE WHEN "BILLED_FLAG" = 'Billed' THEN NULLIF("DISCOM_ACCT_ID", '') END) AS "Billed Consumers",
        COUNT(DISTINCT CASE WHEN "BILLED_FLAG" = 'Unbilled' THEN NULLIF("DISCOM_ACCT_ID", '') END) AS "Unbilled Consumers",
        COALESCE(SUM("CONSUMPTION_CURR_MNTH"), 0.0) / 1e6 AS "Sold Units (MU)",
        COALESCE(SUM("CURRENT_ASSESSMENT"), 0.0) / 1e7 AS "Assessment (₹ Cr)",
        COALESCE(SUM("CA_EX_SUBS"), 0.0) / 1e7 AS "CA Excl. Subsidy (₹ Cr)",
        COUNT(DISTINCT CASE WHEN "PAID_FLAG" = 'Paid' THEN NULLIF("DISCOM_ACCT_ID", '') END) AS "Paying Consumers",
        COALESCE(SUM("TOTAL_PAY_AMT"), 0.0) / 1e7 AS "Realization (₹ Cr)",
        COALESCE(SUM("TOTAL_OUTSTANDING"), 0.0) / 1e7 AS "Outstanding Dues (₹ Cr)",
        COALESCE(SUM(CASE WHEN "_HAS_CA" THEN 1 ELSE 0 END), 0) AS "_ca_cnt",
        COUNT(CASE WHEN COALESCE("TOTAL_OUTSTANDING", 0.0) > 0 THEN 1 END) AS "_out_cnt"
    """


def query_admin_hierarchy_summary(
    parquet_path: str,
    filters: Optional[Dict[str, Sequence[str]]] = None,
    group_col: str = "DISCOM",
    include_subtotals: bool = True,
) -> pd.DataFrame:
    """
    Computes exact Open Access hierarchy summary columns via DuckDB SQL:
    [DISCOM, (ZONE_NAME), (CIRCLE_NAME), (DIV_CODE, DIVISION_NAME),
     Total Consumers, Billed Consumers, Unbilled Consumers, Billing %,
     Sold Units (MU), Assessment (₹ Cr), CA Excl. Subsidy (₹ Cr),
     Paying Consumers, Realization (₹ Cr), Outstanding Dues (₹ Cr)]
    Also attaches metadata columns `_row_type` ('detail'|'subtotal'|'grand_total')
    and `_scope_json` (exact override dict for strict 1:1 hyperlink parity!).
    """
    grp = LEVEL_ALIAS.get(str(group_col).lower(), group_col)
    if grp not in HIERARCHY_LEVEL_CHAINS:
        grp = "DISCOM"
    chain = HIERARCHY_LEVEL_CHAINS[grp]

    con = _connect_ro()
    try:
        avail = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        where_sql, params = _build_where(filters, available_cols=avail)
        grp_select = ", ".join(_quote_ident(c) for c in chain)
        sql = f"""
            SELECT {grp_select}, {_agg_metrics_sql()}
            FROM read_parquet(?)
            WHERE {where_sql}
            GROUP BY {grp_select}
            ORDER BY {grp_select}
        """
        detail_df = con.execute(sql, [parquet_path] + params).df()

        # Always compute exact SQL rollup rows for subtotals and Grand Total (distinct-safe!)
        def _rollup_df(cols: List[str]) -> pd.DataFrame:
            if not cols:
                rsql = f"SELECT {_agg_metrics_sql()} FROM read_parquet(?) WHERE {where_sql}"
                return con.execute(rsql, [parquet_path] + params).df()
            gs = ", ".join(_quote_ident(c) for c in cols)
            rsql = f"SELECT {gs}, {_agg_metrics_sql()} FROM read_parquet(?) WHERE {where_sql} GROUP BY {gs} ORDER BY {gs}"
            return con.execute(rsql, [parquet_path] + params).df()

        gt_df = _rollup_df([])
        disc_sub = _rollup_df(["DISCOM"]) if (include_subtotals and grp in ("ZONE_NAME", "CIRCLE_NAME", "DIVISION_NAME")) else pd.DataFrame()
        zone_sub = _rollup_df(["DISCOM", "ZONE_NAME"]) if (include_subtotals and grp in ("CIRCLE_NAME", "DIVISION_NAME")) else pd.DataFrame()
        circ_sub = _rollup_df(["DISCOM", "ZONE_NAME", "CIRCLE_NAME"]) if (include_subtotals and grp == "DIVISION_NAME") else pd.DataFrame()
    finally:
        con.close()

    if detail_df.empty:
        return pd.DataFrame()

    def _fmt_metric_row(r: Any) -> Dict[str, Any]:
        tot = int(r["Total Consumers"] or 0)
        bil = int(r["Billed Consumers"] or 0)
        return {
            "Total Consumers": tot,
            "Billed Consumers": bil,
            "Unbilled Consumers": max(0, tot - bil),
            "Billing %": round(bil / tot * 100.0, 1) if tot > 0 else 0.0,
            "Sold Units (MU)": round(float(r["Sold Units (MU)"] or 0.0), 2),
            "Assessment (₹ Cr)": round(float(r["Assessment (₹ Cr)"] or 0.0), 2),
            "CA Excl. Subsidy (₹ Cr)": round(float(r["CA Excl. Subsidy (₹ Cr)"] or 0.0), 2),
            "Paying Consumers": int(r["Paying Consumers"] or 0),
            "Realization (₹ Cr)": round(float(r["Realization (₹ Cr)"] or 0.0), 2),
            "Outstanding Dues (₹ Cr)": round(float(r["Outstanding Dues (₹ Cr)"] or 0.0), 2),
            "_ca_cnt": int(r["_ca_cnt"] or 0),
            "_out_cnt": int(r["_out_cnt"] or 0),
        }

    records: List[Dict[str, Any]] = []
    if not include_subtotals:
        for _, r in detail_df.iterrows():
            rec = {c: str(r[c]) for c in chain}
            rec.update(_fmt_metric_row(r))
            ov = {c: [str(r[c])] for c in chain} if grp != "DIVISION_NAME" else {"DIV_CODE": [str(r["DIV_CODE"])]}
            rec["_row_type"] = "detail"
            rec["_scope_json"] = json.dumps(ov)
            records.append(rec)
    elif grp == "DIVISION_NAME":
        disc_map = {str(r["DISCOM"]): r for _, r in disc_sub.iterrows()}
        zone_map = {(str(r["DISCOM"]), str(r["ZONE_NAME"])): r for _, r in zone_sub.iterrows()}
        circ_map = {(str(r["DISCOM"]), str(r["ZONE_NAME"]), str(r["CIRCLE_NAME"])): r for _, r in circ_sub.iterrows()}
        for d_name, dg in detail_df.groupby("DISCOM", sort=True):
            for z_name, zg in dg.groupby("ZONE_NAME", sort=True):
                for c_name, cg in zg.groupby("CIRCLE_NAME", sort=True):
                    for _, r in cg.iterrows():
                        rec = {c: str(r[c]) for c in chain}
                        rec.update(_fmt_metric_row(r))
                        rec["_row_type"] = "detail"
                        rec["_scope_json"] = json.dumps({"DIV_CODE": [str(r["DIV_CODE"])]})
                        records.append(rec)
                    cr = circ_map[(str(d_name), str(z_name), str(c_name))]
                    c_rec = {"DISCOM": str(d_name), "ZONE_NAME": str(z_name), "CIRCLE_NAME": f"Subtotal ({c_name})", "DIV_CODE": "-", "DIVISION_NAME": "-"}
                    c_rec.update(_fmt_metric_row(cr))
                    c_rec["_row_type"] = "subtotal"
                    c_rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)], "ZONE_NAME": [str(z_name)], "CIRCLE_NAME": [str(c_name)]})
                    records.append(c_rec)
                zr = zone_map[(str(d_name), str(z_name))]
                z_rec = {"DISCOM": str(d_name), "ZONE_NAME": f"Subtotal ({z_name})", "CIRCLE_NAME": "-", "DIV_CODE": "-", "DIVISION_NAME": "-"}
                z_rec.update(_fmt_metric_row(zr))
                z_rec["_row_type"] = "subtotal"
                z_rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)], "ZONE_NAME": [str(z_name)]})
                records.append(z_rec)
            dr = disc_map[str(d_name)]
            d_rec = {"DISCOM": f"Subtotal ({d_name})", "ZONE_NAME": "-", "CIRCLE_NAME": "-", "DIV_CODE": "-", "DIVISION_NAME": "-"}
            d_rec.update(_fmt_metric_row(dr))
            d_rec["_row_type"] = "subtotal"
            d_rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)]})
            records.append(d_rec)
    elif grp == "CIRCLE_NAME":
        disc_map = {str(r["DISCOM"]): r for _, r in disc_sub.iterrows()}
        zone_map = {(str(r["DISCOM"]), str(r["ZONE_NAME"])): r for _, r in zone_sub.iterrows()}
        for d_name, dg in detail_df.groupby("DISCOM", sort=True):
            for z_name, zg in dg.groupby("ZONE_NAME", sort=True):
                for _, r in zg.iterrows():
                    rec = {c: str(r[c]) for c in chain}
                    rec.update(_fmt_metric_row(r))
                    rec["_row_type"] = "detail"
                    rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)], "ZONE_NAME": [str(z_name)], "CIRCLE_NAME": [str(r["CIRCLE_NAME"])]})
                    records.append(rec)
                zr = zone_map[(str(d_name), str(z_name))]
                z_rec = {"DISCOM": str(d_name), "ZONE_NAME": f"Subtotal ({z_name})", "CIRCLE_NAME": "-"}
                z_rec.update(_fmt_metric_row(zr))
                z_rec["_row_type"] = "subtotal"
                z_rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)], "ZONE_NAME": [str(z_name)]})
                records.append(z_rec)
            dr = disc_map[str(d_name)]
            d_rec = {"DISCOM": f"Subtotal ({d_name})", "ZONE_NAME": "-", "CIRCLE_NAME": "-"}
            d_rec.update(_fmt_metric_row(dr))
            d_rec["_row_type"] = "subtotal"
            d_rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)]})
            records.append(d_rec)
    elif grp == "ZONE_NAME":
        disc_map = {str(r["DISCOM"]): r for _, r in disc_sub.iterrows()}
        for d_name, dg in detail_df.groupby("DISCOM", sort=True):
            for _, r in dg.iterrows():
                rec = {c: str(r[c]) for c in chain}
                rec.update(_fmt_metric_row(r))
                rec["_row_type"] = "detail"
                rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)], "ZONE_NAME": [str(r["ZONE_NAME"])]})
                records.append(rec)
            dr = disc_map[str(d_name)]
            d_rec = {"DISCOM": f"Subtotal ({d_name})", "ZONE_NAME": "-"}
            d_rec.update(_fmt_metric_row(dr))
            d_rec["_row_type"] = "subtotal"
            d_rec["_scope_json"] = json.dumps({"DISCOM": [str(d_name)]})
            records.append(d_rec)
    else:
        for _, r in detail_df.iterrows():
            rec = {"DISCOM": str(r["DISCOM"])}
            rec.update(_fmt_metric_row(r))
            rec["_row_type"] = "detail"
            rec["_scope_json"] = json.dumps({"DISCOM": [str(r["DISCOM"])]})
            records.append(rec)

    # Grand Total row (exact SQL rollup, zero double counting)
    gt_r = gt_df.iloc[0]
    gt_rec = {c: ("GRAND TOTAL" if idx == 0 else "-") for idx, c in enumerate(chain)}
    gt_rec.update(_fmt_metric_row(gt_r))
    gt_rec["_row_type"] = "grand_total"
    gt_rec["_scope_json"] = json.dumps({})
    records.append(gt_rec)

    return pd.DataFrame(records)


def query_dimension_breakdown(
    parquet_path: str,
    filters: Optional[Dict[str, Sequence[str]]],
    dim_col: str,
    limit: int = 50,
) -> pd.DataFrame:
    """Returns DuckDB-aggregated breakdown for any filter/analysis dimension."""
    if dim_col not in ALLOWED_FILTER_COLS:
        return pd.DataFrame()
    con = _connect_ro()
    try:
        avail = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        if dim_col not in avail:
            return pd.DataFrame()
        where_sql, params = _build_where(filters, available_cols=avail)
        sql = f"""
            SELECT {_quote_ident(dim_col)} AS "Dimension", {_agg_metrics_sql()}
            FROM read_parquet(?)
            WHERE {where_sql}
            GROUP BY {_quote_ident(dim_col)}
            ORDER BY "Total Consumers" DESC
            LIMIT {int(limit)}
        """
        df = con.execute(sql, [parquet_path] + params).df()
    finally:
        con.close()
    if df.empty:
        return df
    df["Billing %"] = df.apply(lambda r: round(r["Billed Consumers"] / r["Total Consumers"] * 100.0, 1) if r["Total Consumers"] > 0 else 0.0, axis=1)
    return df


def query_chart_series(parquet_path: str, filters: Optional[Dict[str, Sequence[str]]], chart_type: str) -> pd.DataFrame:
    """Fast DuckDB aggregations powering dashboard visualization tabs."""
    con = _connect_ro()
    try:
        avail = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        where_sql, params = _build_where(filters, available_cols=avail)
        if chart_type == "billed_by_discom":
            sql = f"""
                SELECT "DISCOM", "BILLED_FLAG", COUNT(DISTINCT NULLIF("DISCOM_ACCT_ID", '')) AS "Consumers"
                FROM read_parquet(?) WHERE {where_sql}
                GROUP BY "DISCOM", "BILLED_FLAG" ORDER BY "DISCOM", "BILLED_FLAG"
            """
        elif chart_type == "energy_by_discom":
            sql = f"""
                SELECT "DISCOM", COALESCE(SUM("CONSUMPTION_CURR_MNTH"), 0.0) / 1e6 AS "MU"
                FROM read_parquet(?) WHERE {where_sql}
                GROUP BY "DISCOM" ORDER BY "MU" DESC
            """
        elif chart_type == "energy_by_load":
            sql = f"""
                SELECT "LOAD_RANGE", COALESCE(SUM("CONSUMPTION_CURR_MNTH"), 0.0) / 1e6 AS "MU"
                FROM read_parquet(?) WHERE {where_sql}
                GROUP BY "LOAD_RANGE"
            """
        elif chart_type == "revenue_by_discom":
            sql = f"""
                SELECT "DISCOM",
                       COALESCE(SUM("CURRENT_ASSESSMENT"), 0.0) / 1e7 AS "Assessment (₹ Cr)",
                       COALESCE(SUM("CA_EX_SUBS"), 0.0) / 1e7 AS "CA Excl. Subsidy (₹ Cr)",
                       COALESCE(SUM("TOTAL_PAY_AMT"), 0.0) / 1e7 AS "Realization (₹ Cr)",
                       COALESCE(SUM("TOTAL_OUTSTANDING"), 0.0) / 1e7 AS "Outstanding (₹ Cr)"
                FROM read_parquet(?) WHERE {where_sql}
                GROUP BY "DISCOM" ORDER BY "Assessment (₹ Cr)" DESC
            """
        elif chart_type == "smart_meter_dist":
            sql = f"""
                SELECT "SMART_METER_FLAG" AS "Flag", COUNT(DISTINCT NULLIF("DISCOM_ACCT_ID", '')) AS "Consumers"
                FROM read_parquet(?) WHERE {where_sql}
                GROUP BY "SMART_METER_FLAG" ORDER BY "Flag" DESC
            """
        elif chart_type == "oa_dist":
            sql = f"""
                SELECT "OA_CONFIG" AS "Flag", COUNT(DISTINCT NULLIF("DISCOM_ACCT_ID", '')) AS "Consumers"
                FROM read_parquet(?) WHERE {where_sql}
                GROUP BY "OA_CONFIG" ORDER BY "Flag" DESC
            """
        elif chart_type == "bill_cyc_dist":
            sql = f"""
                SELECT "BILL_CYC_CD" AS "Cycle", COUNT(DISTINCT NULLIF("DISCOM_ACCT_ID", '')) AS "Consumers"
                FROM read_parquet(?) WHERE {where_sql}
                GROUP BY "BILL_CYC_CD" ORDER BY "Consumers" DESC LIMIT 15
            """
        else:
            return pd.DataFrame()
        return con.execute(sql, [parquet_path] + params).df()
    finally:
        con.close()


def query_consumer_page(
    parquet_path: str,
    filters: Optional[Dict[str, Sequence[str]]] = None,
    cohort: str = "all",
    search_term: str = "",
    columns: Optional[List[str]] = None,
    offset: int = 0,
    limit: int = 50,
) -> Tuple[pd.DataFrame, int]:
    """Returns paginated consumer records and exact total qualifying row count."""
    con = _connect_ro()
    try:
        all_cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        user_cols = [c for c in all_cols if c not in INTERNAL_HELPER_COLS]
        sel_cols = [c for c in columns if c in user_cols] if columns else user_cols
        where_sql, params = _build_where(filters, cohort=cohort, search_term=search_term, available_cols=all_cols)
        total_cnt = int(con.execute(f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}", [parquet_path] + params).fetchone()[0])
        if total_cnt == 0 or not sel_cols:
            return pd.DataFrame(columns=sel_cols), 0
        col_sql = ", ".join(_quote_ident(c) for c in sel_cols)
        df = con.execute(
            f"SELECT {col_sql} FROM read_parquet(?) WHERE {where_sql} LIMIT ? OFFSET ?",
            [parquet_path] + params + [int(limit), int(offset)]
        ).df()
        return df, total_cnt
    finally:
        con.close()


# ----------------- STREAMING CSV/CSV.GZ & STYLED EXCEL EXPORTS -----------------
def stream_export_csv(
    parquet_path: str,
    out_sink: BinaryIO,
    filters: Optional[Dict[str, Sequence[str]]] = None,
    cohort: str = "all",
    search_term: str = "",
    columns: Optional[List[str]] = None,
    use_gzip: bool = False,
    expected_count: Optional[int] = None,
    label: str = "export",
    batch_size: int = 5000,
) -> int:
    """
    O(1)-memory DuckDB streaming export to any binary file/socket sink.
    Logs strict 1:1 count parity against expected_count when provided.
    """
    con = _connect_ro()
    written = 0
    gz_stream = gzip.GzipFile(fileobj=out_sink, mode="wb", compresslevel=4) if use_gzip else None
    target = gz_stream if use_gzip else out_sink
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")

    def _flush():
        data = buf.getvalue()
        if data:
            target.write(data.encode("utf-8"))
            buf.seek(0)
            buf.truncate(0)

    try:
        all_cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        user_cols = [c for c in all_cols if c not in INTERNAL_HELPER_COLS]
        sel_cols = [c for c in columns if c in user_cols] if columns else user_cols
        where_sql, params = _build_where(filters, cohort=cohort, search_term=search_term, available_cols=all_cols)
        col_sql = ", ".join(_quote_ident(c) for c in sel_cols)
        writer.writerow(sel_cols)
        _flush()
        cur = con.execute(f"SELECT {col_sql} FROM read_parquet(?) WHERE {where_sql}", [parquet_path] + params)
        while True:
            batch = cur.fetchmany(batch_size)
            if not batch:
                break
            writer.writerows(batch)
            written += len(batch)
            _flush()
        _flush()
    finally:
        con.close()
        if gz_stream is not None:
            gz_stream.close()

    if expected_count is not None:
        if written != expected_count:
            print(f"[PARITY MISMATCH] {label} cohort={cohort} expected={expected_count} written={written}", file=sys.stderr)
        else:
            print(f"[PARITY OK] {label} cohort={cohort} rows={written}", file=sys.stderr)
    return written


def generate_excel_export(df: pd.DataFrame, sheet_title: str = "Summary") -> bytes:
    """Generates a professionally styled Excel (.xlsx) workbook in memory with Indian number formatting."""
    clean_df = df[[c for c in df.columns if not str(c).startswith("_")]].copy()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = _sanitize_filename(sheet_title)[:31] or "Report"
    ws.views.sheetView[0].showGridLines = True

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    sub_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    gt_fill = PatternFill(start_color="BAE6FD", end_color="BAE6FD", fill_type="solid")
    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )
    center_align = Alignment(horizontal="center", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    cols = list(clean_df.columns)
    ws.append(cols)
    for col_idx in range(1, len(cols) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
        cell.border = thin_border

    for row_idx, row_data in enumerate(clean_df.itertuples(index=False), start=2):
        row_list = list(row_data)
        ws.append(row_list)
        row_str = " ".join(str(x) for x in row_list)
        is_gt = "GRAND TOTAL" in row_str
        is_sub = (not is_gt) and ("Subtotal (" in row_str)
        for col_idx, val in enumerate(row_list, start=1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.border = thin_border
            if is_gt:
                cell.fill = gt_fill
                cell.font = Font(name="Calibri", size=10, bold=True, color="0369A1")
            elif is_sub:
                cell.fill = sub_fill
                cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
            else:
                cell.font = Font(name="Calibri", size=10, color="1E293B")
            if isinstance(val, (int, np.integer)):
                cell.alignment = right_align
                cell.number_format = "#,##,##0"
            elif isinstance(val, (float, np.floating)):
                cell.alignment = right_align
                cell.number_format = "#,##,##0.00"
            else:
                cell.alignment = left_align

    for col_idx, col_name in enumerate(cols, start=1):
        max_len = max(len(str(col_name)), 12)
        for r_i in range(2, min(len(clean_df) + 2, 100)):
            v = ws.cell(row=r_i, column=col_idx).value
            if v is not None:
                max_len = max(max_len, len(str(v)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(42, max_len + 3)

    ws.freeze_panes = "A2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _sanitize_xml_value(val: Any) -> Any:
    """Strips illegal XML control characters on demand for safe openpyxl streaming writes."""
    if isinstance(val, str):
        return _ILLEGAL_XML_RE.sub("", val)
    return val


def _sql_literal(val: Any) -> str:
    """Safe single-pass SQL string literal escaping for native DuckDB COPY."""
    return "'" + str(val).replace("'", "''") + "'"


def _build_where_literal(
    filters: Optional[Dict[str, Sequence[str]]],
    cohort: str = "all",
    search_term: str = "",
    available_cols: Optional[Iterable[str]] = None,
) -> str:
    """Builds a literal-escaped WHERE clause for DuckDB native COPY (which may disallow ? params)."""
    clauses: List[str] = []
    avail_set = set(available_cols) if available_cols is not None else None
    if filters:
        for col, vals in filters.items():
            if col not in ALLOWED_FILTER_COLS:
                continue
            if avail_set is not None and col not in avail_set:
                continue
            if vals is None:
                continue
            clean_vals = [str(v) for v in vals]
            if not clean_vals:
                clauses.append("1 = 0")
            else:
                lits = ", ".join(_sql_literal(v) for v in clean_vals)
                clauses.append(f"{_quote_ident(col)} IN ({lits})")
    c_sql = _cohort_clause(cohort)
    if c_sql:
        clauses.append(c_sql)
    s_term = (search_term or "").strip().upper()
    if s_term:
        s_cols = [sc for sc in SEARCH_FIELDS if (avail_set is None or sc in avail_set)]
        if s_cols:
            like_lit = _sql_literal(f"%{s_term}%")
            or_parts = [f"UPPER(COALESCE(CAST({_quote_ident(sc)} AS VARCHAR), '')) LIKE {like_lit}" for sc in s_cols]
            clauses.append("(" + " OR ".join(or_parts) + ")")
    return " AND ".join(clauses) if clauses else "1 = 1"


def _count_matching_rows(
    parquet_path: str,
    filters: Optional[Dict[str, Sequence[str]]] = None,
    cohort: str = "all",
    search_term: str = "",
) -> int:
    """Computes exact SQL COUNT(*) under identical filter/cohort/search criteria for 1:1 parity."""
    con = _connect_ro()
    try:
        all_cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        where_sql, params = _build_where(filters, cohort=cohort, search_term=search_term, available_cols=all_cols)
        return int(con.execute(f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}", [parquet_path] + params).fetchone()[0])
    finally:
        con.close()


def _count_csv_rows(csv_path: str, is_gzip: bool = False) -> int:
    """Counts data rows (excluding header) in a written CSV/CSV.GZ file safely."""
    opener = (lambda p: gzip.open(p, "rt", encoding="utf-8", errors="ignore")) if is_gzip else (lambda p: open(p, "r", encoding="utf-8", errors="ignore"))
    with opener(csv_path) as f:
        reader = csv.reader(f)
        next(reader, None)  # skip header
        return sum(1 for _ in reader)


def export_csv_duckdb_native(
    parquet_path: str,
    output_path: str,
    filters: Optional[Dict[str, Sequence[str]]] = None,
    cohort: str = "all",
    search_term: str = "",
    columns: Optional[List[str]] = None,
    use_gzip: bool = False,
) -> Tuple[int, float]:
    """
    Rule 13.9: Multi-threaded native DuckDB COPY export to CSV/CSV.GZ.
    Validates exact exported row count against SQL COUNT(*) and falls back cleanly
    to stream_export_csv if native COPY fails for any reason.
    """
    t0 = time.time()
    expected = _count_matching_rows(parquet_path, filters=filters, cohort=cohort, search_term=search_term)
    con = _connect_ro()
    try:
        all_cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        user_cols = [c for c in all_cols if c not in INTERNAL_HELPER_COLS]
        sel_cols = [c for c in columns if c in user_cols] if columns else user_cols
        col_sql = ", ".join(_quote_ident(c) for c in sel_cols)
        where_lit = _build_where_literal(filters, cohort=cohort, search_term=search_term, available_cols=all_cols)
        pq_lit = _sql_literal(parquet_path.replace("\\", "/"))
        out_lit = _sql_literal(output_path.replace("\\", "/"))
        gz_opt = ", COMPRESSION GZIP" if use_gzip else ""
        copy_sql = f"COPY (SELECT {col_sql} FROM read_parquet({pq_lit}) WHERE {where_lit}) TO {out_lit} (FORMAT CSV, HEADER true{gz_opt})"
        con.execute(copy_sql)
        con.close()
        written = _count_csv_rows(output_path, is_gzip=use_gzip)
        elapsed = time.time() - t0
        status = "PARITY OK" if written == expected else "PARITY MISMATCH"
        print(
            f"[{status}] DuckDB native COPY {os.path.basename(output_path)} "
            f"expected={format_in(expected)} written={format_in(written)} [{elapsed:.2f}s]",
            file=sys.stderr,
        )
        return written, elapsed
    except Exception as e:
        try:
            con.close()
        except Exception:
            pass
        print(f"[Info] Native DuckDB COPY fallback to streaming csv.writer ({e})", file=sys.stderr)
        with open(output_path, "wb") as f:
            written = stream_export_csv(
                parquet_path, f, filters=filters, cohort=cohort,
                search_term=search_term, columns=columns, use_gzip=use_gzip,
                expected_count=expected, label=os.path.basename(output_path),
            )
        return written, time.time() - t0


def export_excel_streaming(
    parquet_path: str,
    output_path: Optional[str] = None,
    filters: Optional[Dict[str, Sequence[str]]] = None,
    cohort: str = "all",
    search_term: str = "",
    columns: Optional[List[str]] = None,
    sheet_title: str = "Consumer Details",
    batch_size: int = 5000,
    progress_every: int = STREAM_EXCEL_PROGRESS_EVERY,
) -> Tuple[Optional[bytes], int, float]:
    """
    Rule 13.9: Low-memory streaming Excel (.xlsx) export using openpyxl.Workbook(write_only=True).
    Streams directly from DuckDB cursor in batches (header styling only), sanitizes illegal XML
    control characters on demand, prints progress every 50,000 rows, and validates 1:1 SQL parity.
    If output_path is provided, writes directly to disk and returns (None, written, elapsed).
    If output_path is None, returns (xlsx_bytes, written, elapsed).
    """
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.utils.exceptions import IllegalCharacterError

    t0 = time.time()
    expected = _count_matching_rows(parquet_path, filters=filters, cohort=cohort, search_term=search_term)
    if expected > EXCEL_MAX_ROWS:
        raise ValueError(
            f"Filtered dataset has {format_in(expected)} rows, exceeding Excel's {format_in(EXCEL_MAX_ROWS)}-row limit. Use --format csv or csv.gz."
        )

    con = _connect_ro()
    wb = openpyxl.Workbook(write_only=True)
    ws_title = re.sub(r'[\\/*?:\[\]]+', "_", str(sheet_title)).strip()[:31] or "Consumer Details"
    ws = wb.create_sheet(title=ws_title)
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")

    written = 0
    try:
        all_cols = [r[0] for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [parquet_path]).fetchall()]
        user_cols = [c for c in all_cols if c not in INTERNAL_HELPER_COLS]
        sel_cols = [c for c in columns if c in user_cols] if columns else user_cols
        where_sql, params = _build_where(filters, cohort=cohort, search_term=search_term, available_cols=all_cols)
        col_sql = ", ".join(_quote_ident(c) for c in sel_cols)

        # Header styling only (zero per-cell styling overhead on data rows!)
        hdr_cells = []
        for col_name in sel_cols:
            cell = WriteOnlyCell(ws, value=col_name)
            cell.fill = header_fill
            cell.font = header_font
            hdr_cells.append(cell)
        ws.append(hdr_cells)

        cur = con.execute(f"SELECT {col_sql} FROM read_parquet(?) WHERE {where_sql}", [parquet_path] + params)
        next_progress = progress_every
        while True:
            batch = cur.fetchmany(batch_size)
            if not batch:
                break
            for row in batch:
                try:
                    ws.append(list(row))
                except IllegalCharacterError:
                    ws.append([_sanitize_xml_value(v) for v in row])
                written += 1
            if progress_every > 0 and written >= next_progress:
                print(
                    f"  [Excel Streaming] {format_in(written)} / {format_in(expected)} rows written ({time.time() - t0:.1f}s)...",
                    file=sys.stderr,
                )
                next_progress += progress_every
    finally:
        con.close()

    if output_path:
        wb.save(output_path)
        out_bytes = None
    else:
        buf = io.BytesIO()
        wb.save(buf)
        out_bytes = buf.getvalue()

    elapsed = time.time() - t0
    status = "PARITY OK" if written == expected else "PARITY MISMATCH"
    print(
        f"[{status}] Streaming XLSX {os.path.basename(output_path) if output_path else 'memory'} "
        f"expected={format_in(expected)} written={format_in(written)} [{elapsed:.2f}s]",
        file=sys.stderr,
    )
    return out_bytes, written, elapsed


def generate_summary_workbook(
    kpi: Dict[str, Any],
    summary_df: pd.DataFrame,
    level_label: str,
    period_label: str,
    filters: Dict[str, List[str]],
) -> bytes:
    """
    Generates a multi-sheet styled Excel (.xlsx) summary workbook with:
      1. 'KPI Summary' worksheet (executive KPIs, active scope & filter metadata)
      2. '<Level> Summary' worksheet (hierarchy summary with subtotals & Grand Total)
    Uses Indian number formatting (#,##,##0 / #,##,##0.00).
    """
    wb = openpyxl.Workbook()
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    sub_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    gt_fill = PatternFill(start_color="BAE6FD", end_color="BAE6FD", fill_type="solid")
    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )
    center_align = Alignment(horizontal="center", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    ws_kpi = wb.active
    ws_kpi.title = "KPI Summary"
    ws_kpi.views.sheetView[0].showGridLines = True
    kpi_rows = [
        ("Billing Period", str(period_label)),
        ("Summary Level", str(level_label)),
        ("Active Filters", json.dumps(filters) if filters else "ALL (Unfiltered)"),
        ("Total Consumers (Distinct DISCOM+ACCT_ID)", int(kpi.get("total_consumers", 0))),
        ("Total Rows in Scope", int(kpi.get("total_rows", 0))),
        ("Billed Consumers", int(kpi.get("billed_consumers", 0))),
        ("Unbilled Consumers", int(kpi.get("unbilled_consumers", 0))),
        ("Billing %", float(kpi.get("billing_ratio", 0.0))),
        ("Sold Units (MU)", float(kpi.get("sold_units_mu", 0.0))),
        ("Sold Units (kWh)", float(kpi.get("sold_units_kwh", 0.0))),
        ("Current Assessment (₹)", float(kpi.get("current_assessment", 0.0))),
        ("CA Excl. Subsidy (₹)", float(kpi.get("ca_ex_subs", 0.0))),
        ("CA Accounts (Numeric)", int(kpi.get("ca_consumers", 0))),
        ("Paying Consumers (Distinct)", int(kpi.get("payment_count", 0))),
        ("Total Payment Realization (₹)", float(kpi.get("payment_amount", 0.0))),
        ("Total Outstanding Dues (₹)", float(kpi.get("total_outstanding", 0.0))),
        ("Outstanding Accounts (> 0)", int(kpi.get("outstanding_consumers", 0))),
        ("Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    ]
    ws_kpi.append(["Metric / Attribute", "Value"])
    for c_i in (1, 2):
        cell = ws_kpi.cell(row=1, column=c_i)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
        cell.border = thin_border
    for r_i, (k_label, k_val) in enumerate(kpi_rows, start=2):
        ws_kpi.append([k_label, k_val])
        c1 = ws_kpi.cell(row=r_i, column=1)
        c2 = ws_kpi.cell(row=r_i, column=2)
        c1.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
        c1.alignment = left_align
        c1.border = thin_border
        c2.font = Font(name="Calibri", size=10, color="1E293B")
        c2.border = thin_border
        if isinstance(k_val, int):
            c2.alignment = right_align
            c2.number_format = "#,##,##0"
        elif isinstance(k_val, float):
            c2.alignment = right_align
            c2.number_format = "#,##,##0.00"
        else:
            c2.alignment = left_align
    ws_kpi.column_dimensions["A"].width = 44
    ws_kpi.column_dimensions["B"].width = 48
    ws_kpi.freeze_panes = "A2"

    if not summary_df.empty:
        clean_df = summary_df[[c for c in summary_df.columns if not str(c).startswith("_")]].copy()
        ws_title = re.sub(r'[\\/*?:\[\]]+', "_", f"{level_label} Summary").strip()[:31] or "Summary"
        ws = wb.create_sheet(title=ws_title)
        ws.views.sheetView[0].showGridLines = True
        cols = list(clean_df.columns)
        ws.append(cols)
        for col_idx in range(1, len(cols) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center_align
            cell.border = thin_border
        for row_idx, row_data in enumerate(clean_df.itertuples(index=False), start=2):
            row_list = list(row_data)
            ws.append(row_list)
            row_str = " ".join(str(x) for x in row_list)
            is_gt = "GRAND TOTAL" in row_str
            is_sub = (not is_gt) and ("Subtotal (" in row_str)
            for col_idx, val in enumerate(row_list, start=1):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.border = thin_border
                if is_gt:
                    cell.fill = gt_fill
                    cell.font = Font(name="Calibri", size=10, bold=True, color="0369A1")
                elif is_sub:
                    cell.fill = sub_fill
                    cell.font = Font(name="Calibri", size=10, bold=True, color="0F172A")
                else:
                    cell.font = Font(name="Calibri", size=10, color="1E293B")
                if isinstance(val, (int, np.integer)):
                    cell.alignment = right_align
                    cell.number_format = "#,##,##0"
                elif isinstance(val, (float, np.floating)):
                    cell.alignment = right_align
                    cell.number_format = "#,##,##0.00"
                else:
                    cell.alignment = left_align
        for col_idx, col_name in enumerate(cols, start=1):
            max_len = max(len(str(col_name)), 12)
            for r_i in range(2, min(len(clean_df) + 2, 100)):
                v = ws.cell(row=r_i, column=col_idx).value
                if v is not None:
                    max_len = max(max_len, len(str(v)))
            ws.column_dimensions[get_column_letter(col_idx)].width = min(42, max_len + 3)
        ws.freeze_panes = "A2"

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def export_list_to_file(
    parquet_path: str,
    output_path: str,
    filters: Optional[Dict[str, Sequence[str]]] = None,
    cohort: str = "all",
    search_term: str = "",
    columns: Optional[List[str]] = None,
    fmt: str = "csv",
) -> Tuple[str, int, float]:
    """
    Exports exact filtered consumer records using Rule 13.9 high-performance tiers:
    - csv / csv.gz: Multi-threaded native DuckDB COPY (with streaming fallback)
    - xlsx (<= STYLED_EXCEL_MAX_ROWS): Styled openpyxl workbook with Indian formatting
    - xlsx (> STYLED_EXCEL_MAX_ROWS up to EXCEL_MAX_ROWS): Streaming write_only=True Excel writer
    Returns (output_path, written_rows, elapsed_seconds).
    """
    fmt_l = fmt.strip().lower()
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    if fmt_l == "xlsx":
        expected = _count_matching_rows(parquet_path, filters=filters, cohort=cohort, search_term=search_term)
        if expected > EXCEL_MAX_ROWS:
            raise ValueError(
                f"Filtered dataset has {format_in(expected)} rows, exceeding Excel's {format_in(EXCEL_MAX_ROWS)}-row limit. Use --format csv or csv.gz."
            )
        if expected <= STYLED_EXCEL_MAX_ROWS:
            t0 = time.time()
            df, total_cnt = query_consumer_page(
                parquet_path, filters=filters, cohort=cohort,
                search_term=search_term, columns=columns, offset=0, limit=STYLED_EXCEL_MAX_ROWS,
            )
            xlsx_bytes = generate_excel_export(df, sheet_title="Consumer Details")
            with open(output_path, "wb") as f:
                f.write(xlsx_bytes)
            elapsed = time.time() - t0
            status = "PARITY OK" if len(df) == expected else "PARITY MISMATCH"
            print(
                f"[{status}] Styled XLSX {os.path.basename(output_path)} "
                f"expected={format_in(expected)} written={format_in(len(df))} [{elapsed:.2f}s]",
                file=sys.stderr,
            )
            return output_path, len(df), elapsed
        _, written, elapsed = export_excel_streaming(
            parquet_path, output_path=output_path, filters=filters,
            cohort=cohort, search_term=search_term, columns=columns,
            sheet_title="Consumer Details",
        )
        return output_path, written, elapsed

    use_gz = (fmt_l in ("csv.gz", "gz"))
    written, elapsed = export_csv_duckdb_native(
        parquet_path, output_path, filters=filters, cohort=cohort,
        search_term=search_term, columns=columns, use_gzip=use_gz,
    )
    return output_path, written, elapsed


# ----------------- STANDALONE CMD INTERFACE -----------------
def _choose_folder_dialog(initial_dir: str = "") -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
        start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else os.getcwd()
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        root.update()
        chosen = filedialog.askdirectory(title="Select Master Data Folder", initialdir=start_dir) or ""
        root.destroy()
        return os.path.normpath(chosen) if chosen else ""
    except Exception:
        return ""


def _prompt_master_data_source() -> Tuple[str, str]:
    """
    Interactively prompts the user to select Master Data:
    returns ("dir", folder_path) or ("parquet", parquet_path), or ("", "") if cancelled.
    Opens native Windows Folder Picker first, then falls back cleanly to a console retry loop
    accepting either a Master Data folder (.csv.gz registers) or a .parquet file path.
    """
    print("Waiting for user to select the Master Data folder...")
    chosen_dir = _choose_folder_dialog()
    if chosen_dir and os.path.isdir(chosen_dir):
        print(f"[Selected] Master Data folder: {chosen_dir}")
        return "dir", chosen_dir

    while True:
        try:
            raw = input(
                "Enter Master Data folder path or .parquet file path (press Enter to cancel): "
            ).strip().strip('"').strip("'")
        except EOFError:
            raw = ""

        if not raw:
            print("Master Data selection cancelled. Exiting.", file=sys.stderr)
            return "", ""

        norm = os.path.normpath(raw)
        if os.path.isfile(norm) and norm.lower().endswith(".parquet"):
            return "parquet", os.path.abspath(norm)
        if os.path.isdir(norm):
            return "dir", os.path.abspath(norm)

        print(f"[Error] Not a valid folder or .parquet file: {norm}. Please try again.", file=sys.stderr)


def _choose_mapping_file_dialog(initial_dir: str = "") -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog
        start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else os.getcwd()
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        root.update()
        chosen = filedialog.askopenfilename(
            title="Select Division Code Mapping Excel File",
            initialdir=start_dir,
            filetypes=[("Excel Workbooks", "*.xlsx *.xls"), ("All Files", "*.*")],
        ) or ""
        root.destroy()
        return os.path.normpath(chosen) if chosen else ""
    except Exception:
        return ""


def _prompt_mapping_file(suggested_path: str = "") -> str:
    """
    Rule 15: Interactively asks the user to select the Division Code Mapping Excel file.
    Returns absolute validated path, or "" if cancelled by user.
    """
    hint_dir = os.path.dirname(suggested_path) if (suggested_path and os.path.isdir(os.path.dirname(suggested_path))) else os.getcwd()
    print("Waiting for user to select the Division Code Mapping Excel file (.xlsx/.xls)...")
    chosen = _choose_mapping_file_dialog(hint_dir)
    if chosen and os.path.isfile(chosen) and chosen.lower().endswith((".xlsx", ".xls")):
        print(f"[Selected] Division Mapping file: {os.path.abspath(chosen)}")
        return os.path.abspath(chosen)

    while True:
        try:
            prompt_txt = "Enter Division Code Mapping Excel path (.xlsx/.xls)"
            if suggested_path and os.path.isfile(suggested_path):
                prompt_txt += f" [hint: {suggested_path}]"
            prompt_txt += " (press Enter to cancel): "
            raw = input(prompt_txt).strip().strip('"').strip("'")
        except EOFError:
            raw = ""
        if not raw:
            print("Division Mapping file selection cancelled. Exiting.", file=sys.stderr)
            return ""
        norm = os.path.abspath(os.path.normpath(raw))
        if os.path.isfile(norm) and norm.lower().endswith((".xlsx", ".xls")):
            return norm
        print(f"[Error] Not a valid Excel workbook (.xlsx/.xls): {norm}. Please try again.", file=sys.stderr)


def _print_import_audit(source_label: str, source_path: str, file_count: int, total_mb: float, mapping_path: str = ""):
    """Rule 15.5: Displays exact selected path(s), count, size, and DuckDB host resource limits."""
    res_cfg = get_duckdb_resource_config()
    print("\n" + "-" * 96)
    print("IMPORT & RESOURCE AUDIT SUMMARY (Rules #14.12 & #15)")
    print("-" * 96)
    print(f"  {source_label:<22}: {source_path} ({format_in(file_count)} file(s), {total_mb:.2f} MB)")
    if mapping_path:
        m_mb = os.path.getsize(mapping_path) / (1024 * 1024) if os.path.isfile(mapping_path) else 0.0
        print(f"  {'Division Mapping':<22}: {mapping_path} ({m_mb:.2f} MB)")
    print(
        f"  {'DuckDB Allocation':<22}: threads={res_cfg['threads']} (of {res_cfg['host_cpu_cores']} cores), "
        f"memory_limit={res_cfg['memory_limit']} (host {res_cfg['host_avail_ram_gb']}/{res_cfg['host_total_ram_gb']} GiB), "
        f"temp={res_cfg['temp_directory']} (cap {res_cfg['max_temp_directory_size']})"
    )
    print("-" * 96)


def _parse_cli_filters(raw_filters: Optional[List[str]]) -> Dict[str, List[str]]:
    parsed: Dict[str, List[str]] = {}
    for item in raw_filters or []:
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        col = k.strip().upper()
        if col not in ALLOWED_FILTER_COLS:
            print(f"[Warning] Ignoring unknown filter column: {col}", file=sys.stderr)
            continue
        parsed[col] = [part.strip() for part in v.split(",") if part.strip() != ""]
    return parsed


def _resolve_cli_columns(spec: str, parquet_path: str) -> Optional[List[str]]:
    s = (spec or "all").strip().lower()
    if s in ("all", "*"):
        return None
    if s in ("executive", "standard"):
        return COLUMN_PRESETS["Standard Executive View"]
    if s in ("billing", "financial"):
        return COLUMN_PRESETS["Billing & Financial"]
    if s in ("technical", "metering"):
        return COLUMN_PRESETS["Technical & Metering"]
    avail = set(get_parquet_columns(parquet_path))
    return [c.strip().upper() for c in spec.split(",") if c.strip().upper() in avail]


def main(argv: Optional[List[str]] = None):
    parser = argparse.ArgumentParser(
        description="UPPCL MRI Analysis (Standalone) — Self-Contained DuckDB Engine (Rules 13.9, 14.12 & 15)"
    )
    parser.add_argument("--input-dir", default="", help="Master data folder containing DISCOM/*.csv.gz files")
    parser.add_argument("--bootstrap-csv", default="", help="Bootstrap Parquet cache from an existing consolidated CSV/CSV.GZ")
    parser.add_argument("--parquet", default="", help="Use an existing MRI Parquet cache directly")
    parser.add_argument("--cache-dir", default=DEFAULT_CACHE_DIR, help="Directory for ZSTD Parquet cache")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="Directory for exported summary/list reports")
    parser.add_argument("--mapping-file", default="", help="Path to Division Code Mapping Excel file (.xlsx/.xls); prompted interactively if omitted")
    parser.add_argument("--duckdb-threads", type=int, default=0, help="Optional override for DuckDB thread count (env: DUCKDB_THREADS)")
    parser.add_argument("--duckdb-memory-limit", default="", help="Optional override for DuckDB memory_limit, e.g. 4GiB (env: DUCKDB_MEMORY_LIMIT)")
    parser.add_argument("--duckdb-temp-dir", default="", help="Optional override for DuckDB temp spill directory (env: DUCKDB_TEMP_DIR)")
    parser.add_argument("--duckdb-max-temp-size", default="", help="Optional override for DuckDB max_temp_directory_size, e.g. 20GiB (env: DUCKDB_MAX_TEMP_SIZE)")
    parser.add_argument("--month", default="", help="Manual Master Month override (01-12)")
    parser.add_argument("--year", default="", help="Manual Master Year override (YYYY)")
    parser.add_argument("--rate-per-kw", type=float, default=DEFAULT_RATE_PER_KW, help="CA ceiling rate in Rs/kW/Month (default: 10000)")
    parser.add_argument("--level", choices=["discom", "zone", "circle", "division"], default="discom", help="Summary aggregation level")
    parser.add_argument("--subtotals", dest="subtotals", action="store_true", default=True, help="Include Circle/Zone/DISCOM subtotals")
    parser.add_argument("--no-subtotals", dest="subtotals", action="store_false", help="Omit subtotals (detail + Grand Total only)")
    parser.add_argument("--filter", action="append", default=[], help="Repeatable filter: COL=VAL1,VAL2 (e.g. --filter BILL_CYC_CD=MRI,HV)")
    parser.add_argument("--cohort", choices=["all", "billed", "unbilled", "paid", "unpaid", "ca", "ca_valid", "outstanding"], default="all")
    parser.add_argument("--search", default="", help="Optional free-text search term for list export")
    parser.add_argument("--columns", default="all", help="Column preset (executive|billing|technical|all) or comma-separated column names")
    parser.add_argument("--export-summary", dest="export_summary", action="store_true", default=True, help="Export summary Excel (.xlsx) & CSV (enabled by default per Rule #13)")
    parser.add_argument("--no-export-summary", dest="export_summary", action="store_false", help="Disable automatic summary export")
    parser.add_argument("--export-list", dest="export_list", action="store_true", default=True, help="Export exact filtered consumer list (enabled by default per Rule #13)")
    parser.add_argument("--no-export-list", dest="export_list", action="store_false", help="Disable automatic consumer list export")
    parser.add_argument("--format", choices=["auto", "xlsx", "csv", "csv.gz"], default="auto", help="List export format (auto switches to .csv above AUTO_EXCEL_MAX_ROWS/CELLS; default: auto)")
    parser.add_argument("--rebuild-cache", action="store_true", help="Force re-extraction from source CSV.GZ files")
    args = parser.parse_args(argv)

    if args.duckdb_threads and args.duckdb_threads > 0:
        os.environ["DUCKDB_THREADS"] = str(args.duckdb_threads)
    if args.duckdb_memory_limit.strip():
        os.environ["DUCKDB_MEMORY_LIMIT"] = args.duckdb_memory_limit.strip()
    if args.duckdb_temp_dir.strip():
        os.environ["DUCKDB_TEMP_DIR"] = args.duckdb_temp_dir.strip()
    if args.duckdb_max_temp_size.strip():
        os.environ["DUCKDB_MAX_TEMP_SIZE"] = args.duckdb_max_temp_size.strip()

    parquet_path = ""
    meta: Dict[str, Any] = {}
    mapping_path = args.mapping_file.strip().strip('"').strip("'")
    if mapping_path and not (os.path.isfile(mapping_path) and mapping_path.lower().endswith((".xlsx", ".xls"))):
        print(f"[Error] Invalid --mapping-file (must be an existing .xlsx/.xls workbook): {mapping_path}", file=sys.stderr)
        sys.exit(1)

    if args.parquet:
        parquet_path = os.path.abspath(args.parquet)
        if not os.path.exists(parquet_path):
            print(f"[Error] Parquet file not found: {parquet_path}", file=sys.stderr)
            sys.exit(1)
        mp = parquet_path.replace("_mri_dataset.parquet", "_mri_metadata.json")
        if os.path.exists(mp):
            meta = json.load(open(mp, "r", encoding="utf-8"))
        _print_import_audit("Parquet Source", parquet_path, 1, os.path.getsize(parquet_path) / (1024 * 1024))
    elif args.bootstrap_csv:
        b_path = os.path.abspath(args.bootstrap_csv)
        if not os.path.isfile(b_path):
            print(f"[Error] Bootstrap CSV/CSV.GZ not found: {b_path}", file=sys.stderr)
            sys.exit(1)
        if not mapping_path:
            mapping_path = _prompt_mapping_file(SUGGESTED_MAPPING_FILE)
            if not mapping_path:
                sys.exit(0)
        _print_import_audit("Bootstrap Dossier", b_path, 1, os.path.getsize(b_path) / (1024 * 1024), mapping_path)
        parquet_path, meta = build_parquet_from_dossier_csv(
            b_path, cache_dir=args.cache_dir, mapping_path=mapping_path,
            master_month=args.month, master_year=args.year, rate_per_kw=args.rate_per_kw,
            force_refresh=args.rebuild_cache, progress_callback=lambda f, m: print(f"[{int(f*100):3d}%] {m}")
        )
    else:
        input_dir = args.input_dir.strip().strip('"').strip("'")
        if not input_dir:
            src_kind, src_val = _prompt_master_data_source()
            if not src_kind:
                sys.exit(0)
            if src_kind == "parquet":
                parquet_path = src_val
                mp = parquet_path.replace("_mri_dataset.parquet", "_mri_metadata.json")
                if os.path.exists(mp):
                    meta = json.load(open(mp, "r", encoding="utf-8"))
                _print_import_audit("Parquet Source", parquet_path, 1, os.path.getsize(parquet_path) / (1024 * 1024))
            else:
                input_dir = src_val

        if not parquet_path:
            if not input_dir or not os.path.isdir(input_dir):
                print(f"[Error] Valid Master Data folder not provided: {input_dir}", file=sys.stderr)
                sys.exit(1)
            if not mapping_path:
                mapping_path = _prompt_mapping_file(SUGGESTED_MAPPING_FILE)
                if not mapping_path:
                    sys.exit(0)
            cat_preview = discover_master_files(input_dir)
            if cat_preview.empty:
                print(f"[Error] No valid .csv.gz master billing files found in: {input_dir}", file=sys.stderr)
                sys.exit(1)
            _print_import_audit(
                "Master Data Folder", os.path.abspath(input_dir),
                len(cat_preview), float(cat_preview["size_mb"].sum()), mapping_path
            )
            parquet_path, meta = build_parquet_from_master_dir(
                input_dir, cache_dir=args.cache_dir, mapping_path=mapping_path,
                master_month=args.month, master_year=args.year, rate_per_kw=args.rate_per_kw,
                force_refresh=args.rebuild_cache, progress_callback=lambda f, m: print(f"[{int(f*100):3d}%] {m}")
            )

    filters = _parse_cli_filters(args.filter)
    level_col = LEVEL_ALIAS[args.level]
    period_tag = meta.get("billing_period_code") or "mri"

    # 2. Compute & Print KPI Summary
    t_q = time.time()
    kpi = query_kpi_summary(parquet_path, filters)
    summary_df = query_admin_hierarchy_summary(parquet_path, filters, group_col=level_col, include_subtotals=args.subtotals)
    q_ms = (time.time() - t_q) * 1000.0

    print("\n" + "=" * 90)
    print(f"UPPCL MRI ANALYSIS (DuckDB) — {meta.get('billing_month_label', period_tag)}  [{q_ms:.0f} ms]")
    print(f"Parquet Source : {parquet_path}")
    print(f"Active Filters : {filters if filters else 'ALL (Unfiltered)'}")
    print("=" * 90)
    print(f"  Total Consumers (Distinct) : {format_in(kpi['total_consumers'])} (Rows: {format_in(kpi['total_rows'])})")
    print(f"  Billed / Unbilled          : {format_in(kpi['billed_consumers'])} / {format_in(kpi['unbilled_consumers'])}  ({kpi['billing_ratio']:.1f}%)")
    print(f"  Sold Units                 : {format_in(kpi['sold_units_mu'], 2)} MU ({format_in(kpi['sold_units_kwh'], 0)} kWh)")
    print(f"  Current Assessment         : {format_currency_dual(kpi['current_assessment'])} (CA Excl. Subsidy: {format_currency_dual(kpi['ca_ex_subs'])})")
    print(f"  Paying / Realization       : {format_in(kpi['payment_count'])}  |  {format_currency_dual(kpi['payment_amount'])}")
    print(f"  Total Outstanding          : {format_currency_dual(kpi['total_outstanding'])} (Accounts > 0: {format_in(kpi['outstanding_consumers'])})")
    print("=" * 90)

    if not summary_df.empty:
        disp_cols = [c for c in summary_df.columns if not c.startswith("_")]
        print(summary_df[disp_cols].to_string(index=False))
        print("=" * 90)

    # 3. Mandatory Automatic Exports (Summary + Detailed List) to configurable output/ directory (Rule #13 & #13.9)
    out_dir = os.path.abspath(args.output_dir)
    os.makedirs(out_dir, exist_ok=True)
    exported_files: List[Tuple[str, str, int, float]] = []

    if args.export_summary and not summary_df.empty:
        clean_sum = summary_df[[c for c in summary_df.columns if not str(c).startswith("_")]]
        sum_xlsx = os.path.join(out_dir, f"mri_summary_{args.level}_{period_tag}.xlsx")
        sum_csv = os.path.join(out_dir, f"mri_summary_{args.level}_{period_tag}.csv")

        t_sx = time.time()
        with open(sum_xlsx, "wb") as xf:
            xf.write(generate_summary_workbook(
                kpi=kpi,
                summary_df=summary_df,
                level_label=args.level.title(),
                period_label=meta.get("billing_month_label", period_tag),
                filters=filters,
            ))
        sx_elapsed = time.time() - t_sx

        t_sc = time.time()
        clean_sum.to_csv(sum_csv, index=False, encoding="utf-8")
        sc_elapsed = time.time() - t_sc

        exported_files.append(("Summary Workbook (XLSX)", sum_xlsx, len(clean_sum), sx_elapsed))
        exported_files.append(("Summary Table (CSV)", sum_csv, len(clean_sum), sc_elapsed))

    if args.export_list:
        sel_cols = _resolve_cli_columns(args.columns, parquet_path)
        all_user_cols = get_parquet_columns(parquet_path)
        n_cols = len(sel_cols) if sel_cols is not None else len(all_user_cols)
        exact_rows = _count_matching_rows(parquet_path, filters=filters, cohort=args.cohort, search_term=args.search)
        total_cells = exact_rows * n_cols

        chosen_fmt = args.format
        if chosen_fmt == "auto":
            if exact_rows > AUTO_EXCEL_MAX_ROWS or total_cells > AUTO_EXCEL_MAX_CELLS:
                chosen_fmt = "csv"
                print(
                    f"[Notice] Detailed list has {format_in(exact_rows)} rows × {format_in(n_cols)} cols "
                    f"= {format_in(total_cells)} cells (exceeds auto-Excel threshold of "
                    f"{format_in(AUTO_EXCEL_MAX_ROWS)} rows / {format_in(AUTO_EXCEL_MAX_CELLS)} cells). "
                    "Automatically switching to high-speed native DuckDB CSV (.csv). "
                    "Use --format xlsx to explicitly force Excel export."
                )
            else:
                chosen_fmt = "xlsx"

        out_file = os.path.join(out_dir, f"mri_consumers_{args.cohort}_{period_tag}.{chosen_fmt}")
        path_out, written, elapsed = export_list_to_file(
            parquet_path, out_file, filters=filters, cohort=args.cohort,
            search_term=args.search, columns=sel_cols, fmt=chosen_fmt,
        )
        tier_note = "CSV" if chosen_fmt != "xlsx" else ("XLSX styled" if written <= STYLED_EXCEL_MAX_ROWS else "XLSX streaming")
        exported_files.append((f"Detailed List ({tier_note})", path_out, written, elapsed))

    print("\n" + "-" * 96)
    print(f"EXPORT COMPLETION STATUS — Output Directory: {out_dir}")
    print("-" * 96)
    if exported_files:
        for label_txt, fpath, row_cnt, elapsed_s in exported_files:
            print(f"  [OK] {label_txt:<30}: {fpath} ({format_in(row_cnt)} rows, {elapsed_s:.2f}s)")
    else:
        print("  [Skipped] All exports disabled via CLI flags.")
    print("-" * 96)


if __name__ == "__main__":
    main()
