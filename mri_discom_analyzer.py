#!/usr/bin/env python3
r"""
MRI Analysis - Master Billing Data Processor (MRI & HV Focus with Superset Dossiers)
Author: santosh-mvvnl
Repository: MRI Analysis

Purpose:
  Reads compressed master billing data (.csv.gz) across UP DISCOMs
  (DVVNL, KESCO, MVVNL, PuVVNL, PVVNL) and generates DISCOM, Division,
  Multi-Dimensional Sliced summaries, and Division-wise Consumer Dossiers (154+ columns)
  based on the following criteria:
    - OPR_FLG == 'Y' (Operational active consumer accounts)
    - LOAD >= 5 (Sanctioned load 5 kW/kVA/BHP and above)
    - BILL_CYC_CD in ('MRI', 'HV') (Strictly MRI and High-Voltage cycles)
    - Paid Amount is taken from TOTAL_PAY_AMT
    - Current Assessment: Normal bills only (INF_BILL == 'N') and excluding
      outliers (0 <= CURRENT_ASSESSMENT <= LOAD * 10,00,000 Rs/Month)
    - Total Outstanding: sum of TOTAL_OUTSTANDING
    - Mapped with D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx (Major Divisions)
    - Exports 154-column superset consumer dossiers per division for instant download
"""

import os
import re
import sys
import glob
import gzip
import csv
import json
import time
import shutil
import argparse
from datetime import datetime
import pandas as pd
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import defaultdict

DEFAULT_MAPPING_FILE = r"D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx"
DISCOMS = ["DVVNL", "KESCO", "MVVNL", "PuVVNL", "PVVNL"]
DEFAULT_RATE_PER_KW = 10000.0  # Rs. 10,000 / kW / Month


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
    Streams raw archive, filters matching rows, computes metrics, and writes
    the division's 154-column consumer dossier to output/consumer_dossiers/<div_code>.csv.gz.
    """
    file_path, rate_per_kw, dossiers_dir, div_info = args_tuple
    discom = os.path.basename(os.path.dirname(file_path))
    file_name = os.path.basename(file_path)
    div_code = parse_division_code(file_name)
    
    total_rows = 0
    total_consumers = 0
    paying_consumers = 0
    total_paid_amt = 0.0
    ca_consumers = 0
    total_ca_amt = 0.0
    total_outstanding_amt = 0.0
    
    # Slices: (supply_type, load_cat, con_status) -> metrics
    slices = defaultdict(lambda: [0, 0, 0.0, 0, 0.0, 0.0])
    matching_consumer_rows = []
    paying_consumer_rows = []
    ca_consumer_rows = []
    outstanding_consumer_rows = []
    header = None
    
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
            cyc_idx = col_map.get("BILL_CYC_CD", col_map.get("BILL_CYC", -1))
            pay_idx = col_map.get("TOTAL_PAY_AMT", -1)
            ca_idx = col_map.get("CURRENT_ASSESSMENT", -1)
            inf_idx = col_map.get("INF_BILL", -1)
            tot_out_idx = col_map.get("TOTAL_OUTSTANDING", -1)
            st_idx = col_map.get("SUPPLY_TYPE", -1)
            cs_idx = col_map.get("CON_STATUS", -1)
            
            if -1 in (opr_idx, load_idx, cyc_idx, pay_idx):
                return (discom, div_code, file_name, 0, 0, 0, 0.0, 0, 0.0, 0.0, {})

            for parts in reader:
                total_rows += 1
                if len(parts) > pay_idx:
                    opr = parts[opr_idx].strip().upper()
                    if opr == "Y":
                        cyc = parts[cyc_idx].strip().upper()
                        # Condition: Strictly MRI or HV
                        if cyc in ("MRI", "HV"):
                            try:
                                load_val = float(parts[load_idx].strip())
                            except (ValueError, TypeError):
                                load_val = 0.0
                                
                            # Condition: LOAD >= 5
                            if load_val >= 5.0:
                                total_consumers += 1
                                
                                # Slicing dimensions
                                st_val = parts[st_idx].strip().upper() if (st_idx != -1 and len(parts) > st_idx and parts[st_idx].strip()) else "OTHER"
                                cs_val = parts[cs_idx].strip().upper() if (cs_idx != -1 and len(parts) > cs_idx and parts[cs_idx].strip()) else "IN SERVICE"
                                load_cat = get_load_category(load_val)
                                slice_key = (st_val, load_cat, cs_val)
                                
                                # Paid Amount
                                p_amt = 0.0
                                is_paying = 0
                                p_str = parts[pay_idx].strip()
                                if p_str:
                                    try:
                                        p_amt = float(p_str)
                                        total_paid_amt += p_amt
                                        if p_amt > 0:
                                            paying_consumers += 1
                                            is_paying = 1
                                    except (ValueError, TypeError):
                                        p_amt = 0.0
                                
                                # Current Assessment: Normal bills only (INF_BILL == 'N') & 0 <= CA <= LOAD * 10000
                                is_ca_valid = 0
                                ca_amt = 0.0
                                if inf_idx != -1 and len(parts) > inf_idx:
                                    inf = parts[inf_idx].strip().upper()
                                    if inf == "N" and ca_idx != -1 and len(parts) > ca_idx:
                                        ca_str = parts[ca_idx].strip()
                                        if ca_str:
                                            try:
                                                c_val = float(ca_str)
                                                max_ca = load_val * rate_per_kw
                                                if 0.0 <= c_val <= max_ca:
                                                    total_ca_amt += c_val
                                                    ca_consumers += 1
                                                    is_ca_valid = 1
                                                    ca_amt = c_val
                                            except (ValueError, TypeError):
                                                ca_amt = 0.0
                                            
                                # Total Outstanding
                                tot_amt = 0.0
                                if tot_out_idx != -1 and len(parts) > tot_out_idx:
                                    tot_str = parts[tot_out_idx].strip()
                                    if tot_str:
                                        try:
                                            tot_amt = float(tot_str)
                                            total_outstanding_amt += tot_amt
                                        except (ValueError, TypeError):
                                            tot_amt = 0.0

                                # Update Slice
                                s_row = slices[slice_key]
                                s_row[0] += 1
                                s_row[1] += is_paying
                                s_row[2] += p_amt
                                s_row[3] += is_ca_valid
                                s_row[4] += ca_amt
                                s_row[5] += tot_amt
                                
                                # Save full row + hierarchy attributes for superset dossier
                                hierarchy_prefix = [
                                    div_info["discom"],
                                    div_info["zone"],
                                    div_info["circle"],
                                    div_code,
                                    div_info["division_name"],
                                    div_info["district"],
                                    load_cat
                                ]
                                full_row = hierarchy_prefix + parts
                                matching_consumer_rows.append(full_row)
                                if is_paying:
                                    paying_consumer_rows.append(full_row)
                                if is_ca_valid:
                                    ca_consumer_rows.append(full_row)
                                if tot_amt > 0.0:
                                    outstanding_consumer_rows.append(full_row)

        # Write division consumer dossiers (matching, paying, ca, outstanding) for strict 1:1 parity
        if dossiers_dir and header:
            os.makedirs(dossiers_dir, exist_ok=True)
            extended_header = [
                "DISCOM_MAPPED", "ZONE_NAME", "CIRCLE_NAME", "DIV_CODE_MAPPED", 
                "DIVISION_NAME", "DISTRICT_MAPPED", "LOAD_CATEGORY_MAPPED"
            ] + header
            variants = {
                "matching": matching_consumer_rows,
                "paying": paying_consumer_rows,
                "ca": ca_consumer_rows,
                "outstanding": outstanding_consumer_rows,
            }
            for suffix, rows_list in variants.items():
                variant_path = os.path.join(dossiers_dir, f"{div_code}_{suffix}.csv.gz")
                with gzip.open(variant_path, "wt", newline="", encoding="utf-8", compresslevel=5) as out_f:
                    writer = csv.writer(out_f)
                    writer.writerow(extended_header)
                    if rows_list:
                        writer.writerows(rows_list)
            matching_path = os.path.join(dossiers_dir, f"{div_code}_matching.csv.gz")
            consumers_path = os.path.join(dossiers_dir, f"{div_code}_consumers.csv.gz")
            shutil.copy2(matching_path, consumers_path)

    except Exception as e:
        print(f"Error processing {file_name}: {e}", file=sys.stderr)
        return (discom, div_code, file_name, 0, 0, 0, 0.0, 0, 0.0, 0.0, {})

    plain_slices = dict(slices)
    return (discom, div_code, file_name, total_rows, total_consumers, 
            paying_consumers, total_paid_amt, ca_consumers, total_ca_amt, 
            total_outstanding_amt, plain_slices)

def main():
    parser = argparse.ArgumentParser(description="UPPCL Master Billing MRI & HV Analysis with Superset Dossiers")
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
    print("Filter: OPR_FLG == 'Y', LOAD >= 5, BILL_CYC_CD in ('MRI', 'HV')")
    print(f"Assessment Filter: INF_BILL == 'N' (Normal bills), 0 <= CURRENT_ASSESSMENT <= LOAD * Rs. {args.rate_per_kw:,.2f}/Month")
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
    
    # Build task args with division mapping info and evaluated fallbacks
    task_args = []
    for f in all_files:
        fname = os.path.basename(f)
        dcode = parse_division_code(fname)
        discom_folder = os.path.basename(os.path.dirname(f))
        dinfo = resolve_division_info(dcode, discom_folder, div_mapping, evaluators)
        task_args.append((f, args.rate_per_kw, dossiers_dir, dinfo))
    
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
            
            for (st_val, load_cat, cs_val), s_vals in file_slices.items():
                granular_records.append({
                    "discom": actual_discom,
                    "zone": div_info["zone"],
                    "circle": div_info["circle"],
                    "division_code": div_code,
                    "division_name": div_info["division_name"],
                    "district": div_info["district"],
                    "supply_type": st_val,
                    "load_category": load_cat,
                    "con_status": cs_val,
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
    granular_records.sort(key=lambda x: (x["discom"], x["zone"], x["circle"], x["division_code"], x["supply_type"]))
    gran_csv_path = os.path.join(args.output_dir, "mri_hv_granular_092026.csv")
    with open(gran_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "discom", "zone", "circle", "division_code", "division_name", "district",
            "supply_type", "load_category", "con_status", "matching_consumers", 
            "paying_consumers", "total_paid_amt", "ca_consumers", "current_assessment", "total_outstanding"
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


MONTH_ABBR_MAP = {
    "JAN": ("January", "01"), "FEB": ("February", "02"), "MAR": ("March", "03"),
    "APR": ("April", "04"), "MAY": ("May", "05"), "JUN": ("June", "06"),
    "JUL": ("July", "07"), "AUG": ("August", "08"), "SEP": ("September", "09"),
    "OCT": ("October", "10"), "NOV": ("November", "11"), "DEC": ("December", "12"),
}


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
    load_slugs = {
        "5 to 9 kW": "5_to_9_kW",
        "Above 9 to 50 kW": "Above_9_to_50_kW",
        "Above 50 kW": "Above_50_kW",
    }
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
