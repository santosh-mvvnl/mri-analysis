# UPPCL Master Billing Analysis System

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-red.svg)](https://streamlit.io/)
[![License](https://img.shields.io/badge/Data%20Policy-Pure%20Authentic%20Portal%20Data-brightgreen.svg)]()

## 📌 Project Overview
This repository provides automated data extraction, administrative hierarchy mapping, derived column transformations, and interactive multi-dimensional analytics for monthly master billing registers across Uttar Pradesh electricity distribution companies (**DVVNL**, **KESCO**, **MVVNL**, **PuVVNL**, and **PVVNL**).

It extracts all active operational connections with converted contracted load $\ge 5$ kW across **all billing cycles** (joined with `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx`) and exposes `BILL_CYC_CD` and derived operational flags as interactive contextual filters.

### Core Extraction Criteria
- **`OPR_FLG == 'Y'`**: Active, operational power connections.
- **`LOAD >= 5 KW`**: Converted sanctioned load using `CEIL` on raw `LOAD`, unit factor (`KW × 1.0`, `KVA × 0.9`, `BHP × 0.746`), and `CEIL` on the converted result (no conventional rounding).

### Interactive Contextual Filters (13 Omnidirectional Checkboxes)
- **Administrative Hierarchy**: `DISCOM`, `Zone`, `Circle`, `Division`
- **Load Range**: `5-9 KW`, `10-24 KW`, `25-50 KW`, `Above 50 KW`
- **Supply Type (`SUPPLY_TYPE`)** & **Connection Status (`CON_STATUS`)**
- **Billing Cycle (`BILL_CYC_CD`)** — excluded from hard extraction criteria and used as a filter
- **Infructuous Bill Flag (`INF_BILL`)**
- **Current Assessment Rule (`YES` / `NO`)**: `0 <= CURRENT_ASSESSMENT <= LOAD_KW × ₹10,000/Month`
- **Smart Meter Flag (`YES` / `NO`)**: `YES` if `CMPRESYS_CODE` contains `MD` (case-insensitive)
- **Billed Flag (`Billed` / `Unbilled`)**: `Billed` if `LAST_BILL_DATE` falls within the selected Master Month & Year
- **OA Config Flag (`YES` / `NO`)**: `YES` if `MTR_CONFIG_TY_CD` contains `OA` (case-insensitive)

### Derived Columns & Superset Dossiers
- **Paid Flag**: `Paid` if `TOTAL_PAY_AMT > 0`, else `Unpaid`.
- **Tariff Category**: Precedence-ordered mapping (`LMV-10`, `LMV-11`, `LMV-1`..`LMV-9`, `HV-1`..`HV-4`, `Unknown`).
- **Administrative Hierarchy**: Mapped to Zone, Circle, Division, and District via `Major Divisions`.
- **Superset Consumer Dossiers**: Raw 154 columns + 16 administrative & derived columns (170 columns total) partitioned per division for audit download.

---

## 📊 Prior Baseline Summary (September 2026 — Legacy MRI & HV Only Extract)
> Re-run `mri_discom_analyzer.py` to regenerate summaries and dossiers across all billing cycles with the updated criteria and derived filter columns.

| DISCOM | Total Files | Records Scanned | Matching Consumers (`LOAD >= 5`, `OPR=Y`, MRI/HV) | Paying Consumers (`PAY > 0`) | Payment Ratio | Total Paid Amount (₹ Cr) | Current Assessment (₹ Cr) *(Normal Bills `INF_BILL == 'N'`, `≤ 10k/kW`)* | Total Outstanding (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 108,805 | 75,815 | 69.7% | ₹ 418.46 Cr | ₹ 482.37 Cr | ₹ 7,004.27 Cr |
| **KESCO** | 20 | 1,109,208 | 41,055 | 30,853 | 75.1% | ₹ 119.47 Cr | ₹ 114.48 Cr | ₹ 2,397.75 Cr |
| **MVVNL** | 169 | 12,687,766 | 215,848 | 151,014 | 70.0% | ₹ 479.30 Cr | ₹ 495.49 Cr | ₹ 4,582.45 Cr |
| **PuVVNL** | 144 | 13,949,898 | 151,722 | 108,843 | 71.7% | ₹ 380.03 Cr | ₹ 401.73 Cr | ₹ 6,434.19 Cr |
| **PVVNL** | 168 | 10,174,482 | 377,697 | 285,085 | 75.5% | ₹ 1,081.88 Cr | ₹ 1,129.52 Cr | ₹ 4,416.47 Cr |
| **GRAND TOTAL** | **615** | **46,613,775** | **895,127** | **651,610** | **72.8%** | **₹ 2,479.14 Cr** | **₹ 2,623.58 Cr** | **₹ 24,835.13 Cr** |

---

## 🚀 Quick Start Guide

### 1. Launch Interactive Dashboard
Double-click:
```powershell
run_dashboard.bat
```
Or run:
```powershell
python -m streamlit run dashboard.py
```

### 2. Dashboard Features
- **Omnidirectional Excel AutoFilter Dropdowns**: 13 multi-select checkbox filters with search box, `(Select All)`, `(Select All Search Results)`, and `Add current selection to filter`.
- **Dynamic Grand Totals**: Explicit Grand Total rows across all summary, division, load range, billing cycle, and derived flag tables.
- **Superset Consumer Dossiers**: Select any division to instantly download the complete 170-column CSV dossier (154 raw + 16 administrative/derived columns).
- **Enhanced Readability**: Indian comma-grouped counts and currency (`en-IN` convention), dual currency display, and high-contrast typography.

### 3. Re-run Multi-Core Extraction
```powershell
python mri_discom_analyzer.py
```
This updates:
- `output/discom_summary_092026.csv`
- `output/division_summary_092026.csv`
- `output/mri_hv_granular_092026.csv`
- `output/consumer_dossiers/<div_code>_consumers.csv.gz`

---

## 🔒 Zero Synthetic Data Policy
All metrics strictly reflect authentic master billing data from Uttar Pradesh distribution utilities joined with authoritative division mapping. Zero synthetic data generated.
