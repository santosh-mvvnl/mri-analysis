#!/usr/bin/env python3
"""
MRI Analysis - Master Billing Data Processor
Author: santosh-mvvnl
Repository: MRI Analysis

Purpose:
  Reads compressed master billing data (.csv.gz) across UP DISCOMs
  (DVVNL, KESCO, MVVNL, PuVVNL, PVVNL) and generates DISCOM and Division-wise
  summaries based on the following specific criteria:
    - OPR_FLG == 'Y' (Operational active consumer accounts)
    - LOAD >= 5 (Sanctioned load 5 kW/kVA/BHP and above)
    - BILL_CYC_CD does NOT start with 'MD' (e.g. Non-MD / MRI cycles)
    - Paid Amount is taken from TOTAL_PAY_AMT
"""

import os
import re
import sys
import glob
import gzip
import csv
import time
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import defaultdict

DEFAULT_BASE_DIR = r"D:\Master Data\092026"
DISCOMS = ["DVVNL", "KESCO", "MVVNL", "PuVVNL", "PVVNL"]

def parse_division_code(file_name: str) -> str:
    """Extract division code from file name, e.g. DVVNL_DIV211211_SEP_2026.csv.gz -> DIV211211."""
    match = re.search(r'(DIV[0-9A-Za-z]+)', file_name, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    parts = file_name.split('_')
    if len(parts) >= 2:
        return parts[1].upper()
    return os.path.splitext(os.path.splitext(file_name)[0])[0]

def process_file(file_path: str):
    """
    Worker function to process a single .csv.gz file.
    Streams through the file using gzip and csv.reader for high accuracy.
    """
    discom = os.path.basename(os.path.dirname(file_path))
    file_name = os.path.basename(file_path)
    div_code = parse_division_code(file_name)
    
    total_rows = 0
    total_consumers = 0
    paying_consumers = 0
    total_paid_amt = 0.0
    
    try:
        with gzip.open(file_path, "rt", encoding="utf-8", errors="ignore") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if not header:
                return discom, div_code, file_name, 0, 0, 0, 0.0
            
            # Map column indices safely
            opr_idx = -1
            load_idx = -1
            cyc_idx = -1
            pay_idx = -1
            
            for idx, col in enumerate(header):
                clean_col = col.strip().strip('"').upper()
                if clean_col in ("OPR_FLG", "OPR_FLAG"):
                    opr_idx = idx
                elif clean_col == "LOAD":
                    load_idx = idx
                elif clean_col in ("BILL_CYC_CD", "BILL_CYC"):
                    cyc_idx = idx
                elif clean_col == "TOTAL_PAY_AMT":
                    pay_idx = idx
                    
            if -1 in (opr_idx, load_idx, cyc_idx, pay_idx):
                return discom, div_code, file_name, 0, 0, 0, 0.0

            for parts in reader:
                total_rows += 1
                if len(parts) > pay_idx:
                    opr = parts[opr_idx].strip().upper()
                    if opr == "Y":
                        cyc = parts[cyc_idx].strip().upper()
                        if not cyc.startswith("MD"):
                            try:
                                load_val = float(parts[load_idx].strip())
                            except (ValueError, TypeError):
                                load_val = 0.0
                                
                            if load_val >= 5.0:
                                total_consumers += 1
                                p_str = parts[pay_idx].strip()
                                if p_str:
                                    try:
                                        p_amt = float(p_str)
                                        total_paid_amt += p_amt
                                        if p_amt > 0:
                                            paying_consumers += 1
                                    except (ValueError, TypeError):
                                        pass

    except Exception as e:
        print(f"Error processing {file_name}: {e}", file=sys.stderr)
        return discom, div_code, file_name, 0, 0, 0, 0.0

    return discom, div_code, file_name, total_rows, total_consumers, paying_consumers, total_paid_amt

def main():
    parser = argparse.ArgumentParser(description="UPPCL Master Billing Non-MD Consumers Analyzer")
    parser.add_argument("--input-dir", default=DEFAULT_BASE_DIR, help=f"Directory containing DISCOM folders (default: {DEFAULT_BASE_DIR})")
    parser.add_argument("--output-dir", default="output", help="Directory where summary CSV files will be stored (default: output)")
    parser.add_argument("--workers", type=int, default=min(14, os.cpu_count() or 4), help="Number of parallel worker processes")
    args = parser.parse_args()

    start_time = time.time()
    os.makedirs(args.output_dir, exist_ok=True)
    
    print(f"Scanning base directory: {args.input_dir}")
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
        "total_paid_amt": 0.0
    })
    
    division_records = []
    
    processed = 0
    with ProcessPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(process_file, f): f for f in all_files}
        for future in as_completed(futures):
            discom, div_code, file_name, rows, consumers, paying, paid_amt = future.result()
            
            discom_stats[discom]["files_count"] += 1
            discom_stats[discom]["total_rows"] += rows
            discom_stats[discom]["matching_consumers"] += consumers
            discom_stats[discom]["paying_consumers"] += paying
            discom_stats[discom]["total_paid_amt"] += paid_amt
            
            division_records.append({
                "discom": discom,
                "division_code": div_code,
                "file_name": file_name,
                "total_rows": rows,
                "matching_consumers": consumers,
                "paying_consumers": paying,
                "total_paid_amt": round(paid_amt, 2)
            })
            
            processed += 1
            if processed % 50 == 0 or processed == len(all_files):
                elapsed = time.time() - start_time
                print(f"[{processed:03d}/{len(all_files):03d}] Files processed ({elapsed:.1f}s) - {file_name}")

    total_time = time.time() - start_time
    print(f"\nProcessing completed successfully in {total_time:.2f} seconds!\n")

    # Display DISCOM Summary Table
    print("=" * 115)
    print(f"{'DISCOM':<10} | {'Files':<6} | {'Total Rows':<14} | {'Matching Consumers':<18} | {'Paying Consumers':<16} | {'Total Paid Amount (Rs.)':<22} | {'Paid (Cr)':<10}")
    print("=" * 115)
    
    grand_files = 0
    grand_rows = 0
    grand_consumers = 0
    grand_paying = 0
    grand_paid_amt = 0.0
    
    discom_csv_rows = []
    for d in DISCOMS:
        s = discom_stats[d]
        grand_files += s["files_count"]
        grand_rows += s["total_rows"]
        grand_consumers += s["matching_consumers"]
        grand_paying += s["paying_consumers"]
        grand_paid_amt += s["total_paid_amt"]
        cr_val = s["total_paid_amt"] / 10000000.0
        
        print(f"{d:<10} | {s['files_count']:<6} | {s['total_rows']:<14,d} | {s['matching_consumers']:<18,d} | {s['paying_consumers']:<16,d} | Rs. {s['total_paid_amt']:<18,.2f} | {cr_val:>8.2f} Cr")
        
        discom_csv_rows.append({
            "DISCOM": d,
            "Total_Files": s["files_count"],
            "Total_Records_Scanned": s["total_rows"],
            "Matching_Consumers_Load_ge_5_Non_MD": s["matching_consumers"],
            "Consumers_With_Payment": s["paying_consumers"],
            "Total_Paid_Amount_INR": round(s["total_paid_amt"], 2),
            "Total_Paid_Amount_Cr": round(cr_val, 2)
        })

    grand_cr = grand_paid_amt / 10000000.0
    print("-" * 115)
    print(f"{'TOTAL':<10} | {grand_files:<6} | {grand_rows:<14,d} | {grand_consumers:<18,d} | {grand_paying:<16,d} | Rs. {grand_paid_amt:<18,.2f} | {grand_cr:>8.2f} Cr")
    print("=" * 115)

    # Save DISCOM Summary CSV
    discom_csv_path = os.path.join(args.output_dir, "discom_summary_092026.csv")
    with open(discom_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "DISCOM", "Total_Files", "Total_Records_Scanned", 
            "Matching_Consumers_Load_ge_5_Non_MD", "Consumers_With_Payment", 
            "Total_Paid_Amount_INR", "Total_Paid_Amount_Cr"
        ])
        writer.writeheader()
        writer.writerows(discom_csv_rows)
        # Write total row
        writer.writerow({
            "DISCOM": "TOTAL",
            "Total_Files": grand_files,
            "Total_Records_Scanned": grand_rows,
            "Matching_Consumers_Load_ge_5_Non_MD": grand_consumers,
            "Consumers_With_Payment": grand_paying,
            "Total_Paid_Amount_INR": round(grand_paid_amt, 2),
            "Total_Paid_Amount_Cr": round(grand_cr, 2)
        })
    print(f"\n[Saved] DISCOM Summary CSV: {os.path.abspath(discom_csv_path)}")

    # Save Division Summary CSV (sorted by DISCOM and Division)
    division_records.sort(key=lambda x: (x["discom"], x["division_code"]))
    div_csv_path = os.path.join(args.output_dir, "division_summary_092026.csv")
    with open(div_csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "discom", "division_code", "file_name", "total_rows", 
            "matching_consumers", "paying_consumers", "total_paid_amt"
        ])
        writer.writeheader()
        writer.writerows(division_records)
    print(f"[Saved] Division Summary CSV: {os.path.abspath(div_csv_path)}")

if __name__ == "__main__":
    main()
