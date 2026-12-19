# UPPCL Master Billing MRI Analysis System (DuckDB Powered)

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![DuckDB](https://img.shields.io/badge/DuckDB-Vectorized%20SQL-yellow.svg)](https://duckdb.org/)
[![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-red.svg)](https://streamlit.io/)
[![License](https://img.shields.io/badge/Data%20Policy-Pure%20Authentic%20Portal%20Data-brightgreen.svg)]()

High-performance executive analytics dashboard and standalone command-line engine powered by **DuckDB + ZSTD Parquet** for UPPCL monthly master billing registers across **DVVNL**, **KESCO**, **MVVNL**, **PuVVNL**, and **PVVNL**.

---

## ⚡ Key Features

1. **Standalone Single-File DuckDB Engine (`mri_analysis.py`):**
   - Zero internal `.py` dependencies — import it in Python **or** copy it anywhere and run directly from `cmd`.
   - Extracts `OPR_FLG == 'Y'` and CEIL-converted `LOAD_KW >= 5` across **all billing cycles** into a compact ZSTD Parquet cache (`data_cache/<MMYYYY>_mri_dataset.parquet`).
   - Vectorized DuckDB derivation (no hardcoded dates) for:
     - `DISCOM_ACCT_ID` (global statewide unique composite key)
     - `BILLED_FLAG` (`Billed` / `Unbilled` from `LAST_BILL_DATE` vs Master Month & Year)
     - `PAID_FLAG` (`Paid` / `Unpaid` from `TOTAL_PAY_AMT > 0`)
     - `TARIFF_CATEGORY` (`LMV-10`, `LMV-11`, `LMV-1`..`LMV-9`, `HV-1`..`HV-4`, `Unknown`)
     - `OA_CONFIG` (`YES` / `NO` if `MTR_CONFIG_TY_CD` contains `OA`)
     - `SMART_METER_FLAG` (`YES` / `NO` if `CMPRESYS_CODE` contains `MD`)
     - `LOAD_KW` & `LOAD_RANGE` (`CEIL` raw `LOAD` → `KW×1.0`, `KVA×0.9`, `BHP×0.746` → `CEIL`)
     - `CA_RULE_VALID` (`YES` / `NO` for `0 <= CURRENT_ASSESSMENT <= LOAD_KW × ₹10,000/Month`)
2. **All 24 Omnidirectional Excel AutoFilter Dropdowns (DuckDB SQL Pushdown):**
   - **Band 1 — Administrative Hierarchy (1–4):** `DISCOM`, `Zone`, `Circle`, `Division`
   - **Band 2 — Operational, Billing & Rule Flags (5–12):** `OPR_FLAG`, `Tariff Category`, `Billed Flag`, `Paid Flag`, `OA Config`, `Smart Meter Flag`, `Load Range`, `CA Rule`
   - **Band 3 — Metering, Reading & Connection Profile (13–24):** `SUPPLY_TYPE`, `CONNECTION_TYPE`, `CON_STATUS`, `BILL_CYC_CD`, `MTR_TYPE_CD`, `MTR_CONFIG_TY_CD`, `MTR_MAKE`, `MR_SOURCE_CD`, `METER_READ_REMARK`, `BILL_BASIS`, `INF_BILL`, `PRESYS_CD` (`CMPRESYS_CODE`)
3. **8 Executive KPI Cards & Subtotaled Summary Table (1:1 Hyperlinks on EVERY Value):**
   - `Total Consumers`, `Billed Consumers`, `Unbilled Consumers`, `Billing %`, `Sold Units (MU / kWh)`, `Current Assessment (₹ Cr)`, `CA Excl. Subsidy (₹ Cr)`, `Paying Consumers`, `Realization (₹ Cr)`, and `Outstanding Dues (₹ Cr)`.
   - Summarizes dynamically to `DISCOM`, `Zone`, `Circle`, or `Division` with optional hierarchical subtotals and Grand Total.
   - **Every single cell** streams the exact 1:1 matching consumer list directly via DuckDB over an embedded `127.0.0.1` export server.
4. **5 Interactive Tabs + Paginated Consumer Drilldown:**
   - `Billing Performance`, `Energy Consumption Analysis`, `Revenue & Realization Assessment`, `Smart Metering & Open Access`, and `Breakdown Tables (1:1 Links)`.
   - Searchable, paginated consumer records table with column presets (`Standard Executive View`, `Billing & Financial`, `Technical & Metering`, `All Available Columns`) and `.csv` / `.csv.gz` / styled `.xlsx` exports.

---

## 🚀 Quick Start

### 1. Launch Interactive Dashboard
```powershell
run_dashboard.bat
```
Or:
```powershell
python -m streamlit run dashboard.py
```

### 2. Standalone CLI Usage (`mri_analysis_standalone.py` — Zero Dependent Files Needed)
By default (Rule #13), running `mri_analysis_standalone.py` **automatically exports both Summary Files** (`KPI Summary` + `<Level> Summary` in `.xlsx` plus `.csv`) **and detailed List Files** (`.xlsx` up to `10,48,575` rows, auto-fallback to `.csv` above Excel's limit) into an auto-created `output/` folder alongside the script.

```powershell
# Extract raw master folder -> Parquet + automatic Summary (.xlsx/.csv) & List export in output\
python mri_analysis_standalone.py --input-dir "D:\Master Data\112026" --level discom

# Query cached Parquet with multiple filters (exports Summary .xlsx/.csv + List .xlsx automatically)
python mri_analysis_standalone.py --parquet "data_cache\112026_mri_dataset.parquet" `
  --filter DISCOM=PVVNL --filter BILL_CYC_CD=MRI,HV --filter CA_RULE_VALID=YES `
  --cohort billed --level division --subtotals

# Fast bootstrap Parquet from an existing consolidated dossier CSV.GZ
python mri_analysis_standalone.py --bootstrap-csv "output\consumer_dossiers\ALL_UP_matching.csv.gz" `
  --month 11 --year 2026 --level discom

# Interactive folder picker (if no source flags provided)
python mri_analysis_standalone.py
```

---

## 📁 Project Structure
- `mri_analysis.py` — Standard project DuckDB extraction, transformation, summary & export module (imported by `dashboard.py`)
- `mri_analysis_standalone.py` — Self-contained standalone CMD executable (Rule #13 `_standalone` convention, built-in dependency check, portable anywhere)
- `dashboard.py` — Interactive Streamlit executive dashboard powered by `mri_analysis.py`
- `mri_discom_analyzer.py` — Legacy multiprocessing CSV analyzer (kept for backward compatibility)
- `requirements.txt` — Python package dependencies
- `run_dashboard.bat` — Windows launcher
- `data_cache/` — Local ZSTD Parquet caches (git-ignored)
- `mri_output/` — Default CLI export output folder (git-ignored)

---

## 🔒 Zero Synthetic Data Policy
All metrics strictly reflect authentic master billing data joined with authoritative division mapping (`D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx`). Blank source attributes render as `"-"`, with zero placeholder or formula-invented values.
