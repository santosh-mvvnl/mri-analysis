#!/usr/bin/env python3
r"""
MRI Analysis - Master Billing Data Processor (MRI & HV Focus)
Author: santosh-mvvnl
Repository: MRI Analysis

Purpose:
  Reads compressed master billing data (.csv.gz) across UP DISCOMs
  (DVVNL, KESCO, MVVNL, PuVVNL, PVVNL) and generates DISCOM, Division,
  and Multi-Dimensional Sliced summaries based on the following criteria:
    - OPR_FLG == 'Y' (Operational active consumer accounts)
    - LOAD >= 5 (Sanctioned load 5 kW/kVA/BHP and above)
    - BILL_CYC_CD in ('MRI', 'HV') (Strictly MRI and High-Voltage cycles)
    - Paid Amount is taken from TOTAL_PAY_AMT
    - Current Assessment: Normal bills only (INF_BILL == 'N') and excluding
      outliers (0 <= CURRENT_ASSESSMENT <= LOAD * 10,000 Rs/Month)
    - Total Outstanding: sum of TOTAL_OUTSTANDING
    - Mapped with D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx (Major Divisions)
"""

import os
import re
import sys
import glob
import gzip
import csv
import time
import argparse
import pandas as pd
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import defaultdict

DEFAULT_BASE_DIR = r"D:\Master Data\092026"
DEFAULT_MAPPING_FILE = r"D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx"
DISCOMS = ["DVVNL", "KESCO", "MVVNL", "PuVVNL", "PVVNL"]
DEFAULT_RATE_PER_KW = 10000.0  # Rs. 10,000 / kW / Month

def load_division_mapping(mapping_path: str):
    """Load division mapping from Excel sheet 'Major Divisions'."""
    div_map = {}
    if os.path.exists(mapping_path):
        try:
            df = pd.read_excel(mapping_path, sheet_name="Major Divisions")
            for _, row in df.iterrows():
                code = str(row.get("Div_Code", "")).strip().upper()
                if code:
                    div_map[code] = {
                        "division_name": str(row.get("Division Name", "")).strip(),
                        "circle": str(row.get("Circle Name", "")).strip(),
                        "zone": str(row.get("Zone Name", "")).strip(),
                        "discom": str(row.get("DISCOM", "")).strip(),
                        "district": str(row.get("District", "")).strip()
                    }
            print(f"[Loaded] {len(div_map)} division records from {mapping_path} (Major Divisions)")
        except Exception as e:
            print(f"[Warning] Could not load division mapping file: {e}", file=sys.stderr)
    else:
        print(f"[Warning] Division mapping file not found at {mapping_path}", file=sys.stderr)
    return div_map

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
    Aggregates overall file totals AND multidimensional slice tuples:
      (supply_type, load_category, con_status) -> metrics
    """
    file_path, rate_per_kw = args_tuple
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
    
    # Slices: key = (supply_type, load_cat, con_status)
    # val = [consumers, paying, paid_amt, ca_cnt, ca_amt, outst_amt]
    slices = defaultdict(lambda: [0, 0, 0.0, 0, 0.0, 0.0])
    
    try:
        with gzip.open(file_path, "rt", encoding="utf-8", errors="ignore") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if not header:
                return (discom, div_code, file_name, 0, 0, 0, 0.0, 0, 0.0, 0.0, {})
            
            # Find column indices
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
                        # Condition 3: Strictly MRI or HV cycles
                        if cyc in ("MRI", "HV"):
                            try:
                                load_val = float(parts[load_idx].strip())
                            except (ValueError, TypeError):
                                load_val = 0.0
                                
                            # Condition 2: LOAD >= 5
                            if load_val >= 5.0:
                                total_consumers += 1
                                
                                # Dimensions for slicing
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
                                
                                # Current Assessment: Normal bills only (INF_BILL == 'N') and 0 <= CA <= LOAD * 10000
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
                                s_row[0] += 1          # consumers
                                s_row[1] += is_paying  # paying
                                s_row[2] += p_amt      # paid_amt
                                s_row[3] += is_ca_valid # ca_consumers
                                s_row[4] += ca_amt     # ca_amt
                                s_row[5] += tot_amt    # outst_amt

    except Exception as e:
        print(f"Error processing {file_name}: {e}", file=sys.stderr)
        return (discom, div_code, file_name, 0, 0, 0, 0.0, 0, 0.0, 0.0, {})

    # Convert slices to plain dict of tuples
    plain_slices = dict(slices)
    return (discom, div_code, file_name, total_rows, total_consumers, 
            paying_consumers, total_paid_amt, ca_consumers, total_ca_amt, 
            total_outstanding_amt, plain_slices)

def main():
    parser = argparse.ArgumentParser(description="UPPCL Master Billing MRI & HV Cycles Analyzer")
    parser.add_argument("--input-dir", default=DEFAULT_BASE_DIR, help=f"Directory containing DISCOM folders (default: {DEFAULT_BASE_DIR})")
    parser.add_argument("--output-dir", default="output", help="Directory where summary CSV files will be stored (default: output)")
    parser.add_argument("--mapping-file", default=DEFAULT_MAPPING_FILE, help="Path to UPPCL Division Code Mapping.xlsx")
    parser.add_argument("--workers", type=int, default=min(14, os.cpu_count() or 4), help="Number of parallel worker processes")
    parser.add_argument("--rate-per-kw", type=float, default=DEFAULT_RATE_PER_KW, help=f"Outlier ceiling rate in Rs/kW/Month (default: {DEFAULT_RATE_PER_KW})")
    args = parser.parse_args()

    start_time = time.time()
    os.makedirs(args.output_dir, exist_ok=True)
    
    # 1. Load Division Mapping
    div_mapping = load_division_mapping(args.mapping_file)

    print(f"Scanning base directory: {args.input_dir}")
    print("Filter: OPR_FLG == 'Y', LOAD >= 5, BILL_CYC_CD in ('MRI', 'HV')")
    print(f"Assessment Filter: INF_BILL == 'N' (Normal bills), 0 <= CURRENT_ASSESSMENT <= LOAD * Rs. {args.rate_per_kw:,.2f}/Month")
    
    all_files = []
    for d in DISCOMS:
        d_path = os.path.join(args.input_dir, d)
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
    task_args = [(f, args.rate_per_kw) for f in all_files]
    
    processed = 0
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(process_file, t_arg): t_arg[0] for t_arg in task_args}
        for future in as_completed(futures):
            (discom, div_code, file_name, rows, consumers, paying, paid_amt, 
             ca_cnt, ca_amt, tot_out_amt, file_slices) = future.result()
            
            discom_stats[discom]["files_count"] += 1
            discom_stats[discom]["total_rows"] += rows
            discom_stats[discom]["matching_consumers"] += consumers
            discom_stats[discom]["paying_consumers"] += paying
            discom_stats[discom]["total_paid_amt"] += paid_amt
            discom_stats[discom]["ca_consumers"] += ca_cnt
            discom_stats[discom]["total_ca_amt"] += ca_amt
            discom_stats[discom]["total_outstanding_amt"] += tot_out_amt
            
            # Map division hierarchy
            div_info = div_mapping.get(div_code, {
                "division_name": f"{div_code} (Unmapped)",
                "circle": f"{discom} Circle Others",
                "zone": f"{discom} Zone Others",
                "discom": discom,
                "district": "Others"
            })
            
            division_records.append({
                "discom": discom,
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
            
            # Append granular slices
            for (st_val, load_cat, cs_val), s_vals in file_slices.items():
                granular_records.append({
                    "discom": discom,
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

    # 1. Save DISCOM Summary CSV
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
        # Write total row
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

    # 2. Save Division Summary CSV (joined with Zone & Circle)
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
    print(f"[Saved] Division Summary CSV: {os.path.abspath(div_csv_path)}")

    # 3. Save Multi-Dimensional Granular Dataset (for instant Streamlit slicing)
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

if __name__ == "__main__":
    main()
