# Software Requirements Specification (SRS)
## MRI & High-Voltage (HV) Master Billing Analysis System

**Document Version:** 2.0.0  
**Effective Date:** 29-October-2026  
**Author / Stakeholder:** santosh-mvvnl  
**Applicable Discoms:** DVVNL, KESCO, MVVNL, PuVVNL, PVVNL  
**Base Source Directory:** `D:\Master Data\092026`  
**Division Hierarchy Mapping:** `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx` (`Major Divisions`)

---

### 1. Introduction & Executive Summary

#### 1.1 Purpose
The purpose of this document is to specify the functional and technical requirements for the **MRI & High-Voltage (HV) Master Billing Analysis System**. The system ingests, validates, filters, and summarizes monthly master billing records across all five electricity distribution companies (DISCOMs) of Uttar Pradesh to isolate consumers on **`MRI`** and **`HV`** billing cycles with contracted load of 5 kW and above, calculating authentic collections, sanitized current assessments, and total outstanding dues, joined with administrative hierarchy (Zone, Circle, Division) and supporting multi-dimensional filtering (`LOAD`, `SUPPLY_TYPE`, `CON_STATUS`).

#### 1.2 Scope
The scope encompasses all 615 division-level master billing datasets (`.csv.gz` files) for the billing cycle of September 2026 (`092026`). The pipeline performs parallel stream decompression, RFC 4180 compliant parsing, criteria-based filtering, and three-tier aggregation (DISCOM-level, Division-level with Zone/Circle hierarchy, and Granular slice dataset) with zero synthetic data generation.

---

### 2. Business Logic & Filtering Criteria

The system strictly executes the following business rules:

| Rule Code | Target Attribute | Technical Field | Condition / Filter | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **BR-01** | Operational Status | `OPR_FLG` | Equals `'Y'` (Case-insensitive) | Select only active, operational consumer accounts. Inactive or disconnected accounts are excluded. |
| **BR-02** | Sanctioned Load | `LOAD` | `>= 5.0` (Numeric) | Retain consumers with contracted load $\ge 5$ kW / kVA / BHP (commercial, industrial, high-load connections). |
| **BR-03** | Billing Cycle | `BILL_CYC_CD` | In `('MRI', 'HV')` | Strictly isolate **`MRI`** (agency electronic meter downloads) and **`HV`** (high voltage / HT billing) cycles. Exclude manual spot billing (`SBM`), quarterly (`QB01`), and smart meter AMR (`MD*`). |
| **BR-04** | Paid Realization | `TOTAL_PAY_AMT` | Authentic Numeric Realization | Treat `TOTAL_PAY_AMT` as the definitive paid amount. Null or non-numeric values are treated as zero realization. |
| **BR-05** | Infructuous Exclusions | `INF_BILL` | Retain only `INF_BILL == 'N'` | Exclude non-standard/infructuous bills (`INF_BILL != 'N'`) from assessment aggregation. |
| **BR-06** | Assessment Outlier Filter | `CURRENT_ASSESSMENT` | $0.0 \le \text{CURRENT\_ASSESSMENT} \le \text{LOAD} \times 10,000$ | Exclude negative adjustments ($< 0$) and values exceeding consumer load $\times$ ₹10,000/kW/Month. |
| **BR-07** | Total Outstanding Arrears | `TOTAL_OUTSTANDING` | Authentic Numeric Balance | Cumulative outstanding balance across matching consumers. |
| **BR-08** | Hierarchy Mapping | `DIV_CODE` | Join with `Major Divisions` | Map division codes to `Zone Name`, `Circle Name`, `Division Name`, `DISCOM`, and `District`. |

---

### 3. Functional Requirements

#### 3.1 Multi-DISCOM Dataset Discovery & Ingestion
- **FR-1.1**: Dynamically discover and process all 615 compressed archives across `DVVNL`, `KESCO`, `MVVNL`, `PuVVNL`, and `PVVNL`.
- **FR-1.2**: Ingest division hierarchy mapping from `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx` (Sheet: `Major Divisions`).
- **FR-1.3**: Stream through archives using `gzip.open` and standard RFC 4180 parsing (`csv.reader`) across 14 parallel worker processes.

#### 3.2 Metric Computation & Multi-Dimensional Slicing
- **FR-2.1**: Extract core financial metrics: `TOTAL_PAY_AMT`, sanitized `CURRENT_ASSESSMENT`, and `TOTAL_OUTSTANDING`.
- **FR-2.2**: Generate multi-dimensional granular slices grouped by:
  - Administrative: `DISCOM`, `ZONE`, `CIRCLE`, `DIVISION_CODE`, `DIVISION_NAME`, `DISTRICT`
  - Commercial: `SUPPLY_TYPE`
  - Technical: `LOAD_CATEGORY` (`5 to 9 kW`, `Above 9 to 50 kW`, `Above 50 kW`)
  - Operational: `CON_STATUS` (`IN SERVICE`, `TD`, `TD >6 MONTHS`, etc.)

#### 3.3 Reporting & Interactive Dashboard
- **FR-3.1**: Export DISCOM-level summary to `output/discom_summary_092026.csv`.
- **FR-3.2**: Export Division-level hierarchy summary to `output/division_summary_092026.csv`.
- **FR-3.3**: Export Granular Multi-Dimensional dataset to `output/mri_hv_granular_092026.csv`.
- **FR-3.4**: Interactive Streamlit Dashboard (`dashboard.py`) providing:
  - Cascading administrative filters (`DISCOM` $\rightarrow$ `ZONE` $\rightarrow$ `CIRCLE` $\rightarrow$ `DIVISION`)
  - Categorical filters for `LOAD CATEGORY`, `SUPPLY_TYPE`, and `CON_STATUS`
  - Dynamic KPI cards and multi-dimensional financial charts
  - One-click filtered CSV export

---

### 4. Authentic Baseline Reconciliation (September 2026 — MRI & HV)

| DISCOM | Total Files | Records Scanned | Matching Consumers (`LOAD >= 5`, `OPR=Y`, MRI/HV) | Paying Consumers (`PAY > 0`) | Payment Ratio | Total Paid Amount (₹ Cr) | Current Assessment (₹ Cr) *(Normal Bills `INF_BILL == 'N'`, `≤ 10k/kW`)* | Total Outstanding (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 108,805 | 75,815 | 69.7% | ₹ 418.46 Cr | ₹ 482.37 Cr | ₹ 7,004.27 Cr |
| **KESCO** | 20 | 1,109,208 | 41,055 | 30,853 | 75.1% | ₹ 119.47 Cr | ₹ 114.48 Cr | ₹ 2,397.75 Cr |
| **MVVNL** | 169 | 12,687,766 | 215,848 | 151,014 | 70.0% | ₹ 479.30 Cr | ₹ 495.49 Cr | ₹ 4,582.45 Cr |
| **PuVVNL** | 144 | 13,949,898 | 151,722 | 108,843 | 71.7% | ₹ 380.03 Cr | ₹ 401.73 Cr | ₹ 6,434.19 Cr |
| **PVVNL** | 168 | 10,174,482 | 377,697 | 285,085 | 75.5% | ₹ 1,081.88 Cr | ₹ 1,129.52 Cr | ₹ 4,416.47 Cr |
| **TOTAL** | **615** | **46,613,775** | **895,127** | **651,610** | **72.8%** | **₹ 2,479.14 Cr** | **₹ 2,623.58 Cr** | **₹ 24,835.13 Cr** |
