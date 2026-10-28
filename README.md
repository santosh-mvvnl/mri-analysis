# MRI Analysis — UPPCL Master Billing Data (Non-MD Cycles)

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-red.svg)](https://streamlit.io/)
[![License](https://img.shields.io/badge/Data%20Policy-Pure%20Authentic%20Portal%20Data-brightgreen.svg)]()

## 📌 Project Overview
This repository provides automated data extraction, aggregation, and interactive analytics for monthly master billing registers across Uttar Pradesh electricity distribution companies (**DVVNL**, **KESCO**, **MVVNL**, **PuVVNL**, and **PVVNL**).

It isolates high-load consumers on **non-MD (Meter Download) billing cycles** and computes authentic realizations, sanitized current assessments, and total outstanding dues.

### Extraction Criteria
- **`OPR_FLG == 'Y'`**: Active, operational power connections.
- **`LOAD >= 5.0`**: Sanctioned load 5 kW / kVA / BHP and above.
- **`BILL_CYC_CD NOT LIKE 'MD%'`**: Billing cycle code does **not** start with `MD` (e.g. `MRI`, `SBM`, `HV`, `QB01`).
- **`TOTAL_PAY_AMT`**: Authentic payment realization credited in the billing cycle.
- **`CURRENT_ASSESSMENT`**: Retains normal bills (`INF_BILL == 'N'`) and applies dynamic load-based physical limit ($0 \le \text{CA} \le \text{LOAD} \times ₹10,000$).
- **`TOTAL_OUTSTANDING`**: Cumulative arrears and dues balance.

---

## 📊 Summary Results (Billing Month: September 2026)

| DISCOM | Total Files | Records Scanned | Matching Consumers | Paying Consumers | Paid Amount (₹ Cr) | Current Assmt (₹ Cr) | Total Outstanding (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 472,317 | 87,420 | ₹ 426.80 Cr | ₹ 758.65 Cr | ₹ 10,239.85 Cr |
| **KESCO** | 20 | 1,109,208 | 50,453 | 37,896 | ₹ 124.07 Cr | ₹ 119.97 Cr | ₹ 2,415.92 Cr |
| **MVVNL** | 169 | 12,687,766 | 535,548 | 179,029 | ₹ 500.72 Cr | ₹ 662.94 Cr | ₹ 6,345.22 Cr |
| **PuVVNL** | 144 | 13,949,898 | 353,925 | 122,706 | ₹ 396.56 Cr | ₹ 497.84 Cr | ₹ 8,841.01 Cr |
| **PVVNL** | 168 | 10,174,482 | 1,000,285 | 352,493 | ₹ 1,136.80 Cr | ₹ 1,612.90 Cr | ₹ 8,983.85 Cr |
| **TOTAL** | **615** | **46,613,775** | **2,412,528** | **779,544** | **₹ 2,584.95 Cr** | **₹ 3,652.29 Cr** | **₹ 36,825.84 Cr** |

---

## 🚀 Quick Start Guide

### 1. Launch Interactive Dashboard
Double-click:
```powershell
run_dashboard.bat
```
Or run via command line:
```powershell
python -m streamlit run dashboard.py
```

### 2. Execute Data Extraction Engine
To re-process the datasets across 14 CPU cores:
```powershell
python mri_discom_analyzer.py
```
This updates:
- `output/discom_summary_092026.csv`
- `output/division_summary_092026.csv`

---

## 🔒 Zero Synthetic Data Policy
All metrics strictly reflect authentic master billing data from Uttar Pradesh distribution utilities. Zero synthetic or placeholder records are generated.
