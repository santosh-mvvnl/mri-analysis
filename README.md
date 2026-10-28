# MRI Analysis — UPPCL Master Billing Data (Non-MD Cycles)

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-red.svg)](https://streamlit.io/)
[![License](https://img.shields.io/badge/Data%20Policy-Pure%20Authentic%20Portal%20Data-brightgreen.svg)]()

## 📌 Project Overview
This repository provides automated data extraction, aggregation, and interactive analytics for the monthly master billing registers across Uttar Pradesh electricity distribution companies (**DVVNL**, **KESCO**, **MVVNL**, **PuVVNL**, and **PVVNL**).

It filters and isolates high-load consumers on **non-MD (Meter Download) billing cycles** based on authoritative master datasets.

### Extraction Criteria
- **`OPR_FLG == 'Y'`**: Active, operational power connections.
- **`LOAD >= 5.0`**: Sanctioned load 5 kW / kVA / BHP and above.
- **`BILL_CYC_CD NOT LIKE 'MD%'`**: Billing cycle code does **not** start with `MD` (e.g. `MRI`, `SBM`, `HV`, `QB01`).
- **`TOTAL_PAY_AMT`**: Authentic payment realization credited in the billing cycle.

---

## 📊 Summary Results (Billing Month: September 2026)

| DISCOM | Total Files | Records Scanned | Matching Consumers | Paying Consumers | Paid Amount (₹ Exact) | Paid Amount (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 472,317 | 87,420 | ₹ 4,267,970,579.53 | ₹ 426.80 Cr |
| **KESCO** | 20 | 1,109,208 | 50,453 | 37,896 | ₹ 1,240,660,511.25 | ₹ 124.07 Cr |
| **MVVNL** | 169 | 12,687,766 | 535,548 | 179,029 | ₹ 5,007,188,356.12 | ₹ 500.72 Cr |
| **PuVVNL** | 144 | 13,949,898 | 353,925 | 122,706 | ₹ 3,965,621,517.49 | ₹ 396.56 Cr |
| **PVVNL** | 168 | 10,174,482 | 1,000,285 | 352,493 | ₹ 11,368,018,780.69 | ₹ 1,136.80 Cr |
| **TOTAL** | **615** | **46,613,775** | **2,412,528** | **779,544** | **₹ 25,849,459,745.08** | **₹ 2,584.95 Cr** |

---

## 🚀 Quick Start Guide

### 1. Install Dependencies
```powershell
pip install -r requirements.txt
```

### 2. Execute Data Extraction Engine
To run the 14-core parallel processor across all 615 master `.csv.gz` files:
```powershell
python mri_discom_analyzer.py
```
This automatically updates:
- `output/discom_summary_092026.csv`
- `output/division_summary_092026.csv`

### 3. Launch Interactive Dashboard
```powershell
streamlit run dashboard.py
```
Or double-click:
```powershell
run_dashboard.bat
```

---

## 📂 Repository Structure
```
MRI Analysis/
├── docs/
│   ├── SRS.md                              # Software Requirements Specification
│   └── TECHNICAL_DESIGN_AND_MANUAL.md      # Technical Architecture & Operations Manual
├── output/
│   ├── discom_summary_092026.csv           # DISCOM-level summary report
│   └── division_summary_092026.csv         # Division-level granular report
├── dashboard.py                            # Streamlit analytics application
├── mri_discom_analyzer.py                  # Multi-core streaming data extractor
├── run_dashboard.bat                       # Dashboard launcher
├── requirements.txt                        # Project dependencies
├── .gitignore                              # Git exclusion rules
└── README.md                               # Project documentation
```

---

## 🔒 Zero Synthetic Data Policy
All counts, sums, and ratios strictly reflect authentic master billing data from Uttar Pradesh distribution utilities. No mock, synthetic, or interpolated records are generated.
