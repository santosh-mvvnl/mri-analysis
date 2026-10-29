# MRI & High-Voltage (HV) Master Billing Analysis System

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-red.svg)](https://streamlit.io/)
[![License](https://img.shields.io/badge/Data%20Policy-Pure%20Authentic%20Portal%20Data-brightgreen.svg)]()

## 📌 Project Overview
This repository provides automated data extraction, administrative hierarchy mapping, and interactive multi-dimensional analytics for monthly master billing registers across Uttar Pradesh electricity distribution companies (**DVVNL**, **KESCO**, **MVVNL**, **PuVVNL**, and **PVVNL**).

It focuses on consumers on **`MRI`** and **`HV`** billing cycles with contracted load $\ge 5$ kW, joined with authoritative division mapping (`D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx`).

### Core Extraction & Calculation Criteria
- **`OPR_FLG == 'Y'`**: Active, operational power connections.
- **`LOAD >= 5.0`**: Sanctioned load 5 kW / kVA / BHP and above.
- **`BILL_CYC_CD in ('MRI', 'HV')`**: Strictly Meter Reading Instrument (`MRI`) and High Voltage (`HV`) billing cycles.
- **`TOTAL_PAY_AMT`**: Authentic payment realization credited in the billing cycle.
- **`CURRENT_ASSESSMENT`**: Retains normal bills (`INF_BILL == 'N'`) and applies dynamic load-based physical limit ($0 \le \text{CA} \le \text{LOAD} \times ₹10,000$).
- **`TOTAL_OUTSTANDING`**: Cumulative arrears and dues balance.
- **Administrative Hierarchy**: Mapped to Zone, Circle, Division, and District via `Major Divisions`.
- **161-Column Superset Dossiers**: Raw 154 columns + 7 administrative attributes partitioned per division for one-click audit download.

---

## 📊 Baseline Summary (Billing Month: September 2026 — MRI & HV)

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
- **Dropdown Navigation**: Single-select dropdowns for `DISCOM` $\rightarrow$ `ZONE` $\rightarrow$ `CIRCLE` $\rightarrow$ `DIVISION`.
- **Dynamic Grand Totals**: Explicit Grand Total rows across all summary, division, load, and tariff tables.
- **Superset Consumer Dossiers**: Select any division to instantly download the complete 161-column CSV dossier.
- **Enhanced Readability**: Standard comma-separated counts, dual currency display, and high-contrast typography.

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
