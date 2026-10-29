# Software Requirements Specification (SRS)
## MRI & High-Voltage (HV) Master Billing Analysis System

**Document Version:** 2.5.0  
**Effective Date:** 29-October-2026  
**Author / Stakeholder:** santosh-mvvnl  
**Applicable Discoms:** DVVNL, KESCO, MVVNL, PuVVNL, PVVNL  
**Base Source Directory:** `D:\Master Data\092026`  
**Division Hierarchy Mapping:** `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx` (`Major Divisions` & `All Div as per Billed Oct-25`) + Numeric Prefix Hierarchy Resolution Engine

---

### 1. Introduction & Executive Summary

#### 1.1 Purpose
The purpose of this document is to specify the functional and technical requirements for the **MRI & High-Voltage (HV) Master Billing Analysis System**. The system ingests, validates, filters, and summarizes monthly master billing records across all five electricity distribution companies (DISCOMs) of Uttar Pradesh to isolate consumers on **`MRI`** and **`HV`** billing cycles with contracted load of 5 kW and above, calculating authentic collections, sanitized current assessments, and total outstanding dues. The system joins data with the official administrative hierarchy (Zone, Circle, Division), provides cascading dropdown navigation, dynamically generates Grand Totals across all tables, enforces 100% visual readability (zero clipping/ellipses), and creates direct in-cell clickable hyperlinks on **every summary value with strict 1:1 metric count parity** to download strictly the exact subset of consumer records corresponding to each individual metric.

#### 1.2 Scope
The scope encompasses all 615 division-level master billing datasets (`.csv.gz` files) for the billing cycle of September 2026 (`092026`). The pipeline performs parallel stream decompression, RFC 4180 compliant parsing, criteria-based filtering, multi-tier aggregation, and partitioned dossier generation with strict zero synthetic data generation.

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
| **BR-08** | Hierarchy Mapping & Prefix Evaluation | `DIV_CODE` | Join with `Major Divisions` / `Oct-25 Billed` + Prefix Fallback | Map division codes to Zone, Circle, Division, and DISCOM. If unmapped: evaluate DISCOM from 1st digit (`1`=PVVNL, `2`=DVVNL, `3`=MVVNL, `4`=PuVVNL, `5`=KESCO), Zone from first 2 digits (`d2`), Circle from first 4 digits (`d4`), and keep Division Code as Division Name. Normalize `PUVNL` to `PuVVNL`. |
| **BR-09** | Superset Consumer Dossier | All 154 Raw Cols + 7 Mapped | 161 Columns Export | Export division-level, DISCOM-level, category-level, and statewide dossiers for instant audit and verification. |
| **BR-10** | Strict 1:1 Metric Count Parity | In-Table Download Hyperlinks | Direct Browser Download | Every clickable cell downloads strictly the exact subset of consumers for that metric (e.g. paying consumers download strictly paying accounts, matching downloads matching accounts). |

---

### 3. Functional Requirements

#### 3.1 Contextual Dropdown Filters with Adjacent Checkboxes & Hierarchical Cascading
- **FR-1.1**: Dropdown filters with adjacent checkboxes, default all checked (`value=True`), and bulk "Select All" / "Clear All" controls for:
  - `DISCOM` (`DVVNL`, `KESCO`, `MVVNL`, `PuVVNL`, `PVVNL`)
  - `ZONE` (cascading from selected DISCOMs while preserving user choice memory)
  - `CIRCLE` (cascading from selected Zones while preserving user choice memory)
  - `DIVISION` (cascading from selected Circles while preserving user choice memory)
  - `LOAD CATEGORY` (`5 to 9 kW`, `Above 9 to 50 kW`, `Above 50 kW`)
  - `SUPPLY TYPE` (individual tariffs)
  - `CON_STATUS` (`IN SERVICE`, `TD`, `TD >6 MONTHS`, etc.)
- **FR-1.2**: Independent Filter State Isolation: "Select All" and "Clear All" buttons operate strictly within their individual dropdown container without resetting or affecting any other filter.
- **FR-1.3**: One-click "Reset All Filters" button dedicated exclusively to restoring the statewide view across all dimensions simultaneously.
- **FR-1.4**: Instant Live Feedback: Badge counts on filter popover buttons update immediately upon toggling any checkbox.
- **FR-1.5**: Microsoft Excel AutoFilter Search & Master Checkboxes:
  - Top search text input (`st.text_input`) in every dropdown popover for instantaneous prefix/keyword matching across options.
  - Dynamic `(Select All Search Results)` checkbox when searching, allowing 1-click toggling of filtered matches.
  - `Add current selection to filter` checkbox option to either incrementally add search results or isolate them exclusively.
  - Dynamic `(Select All)` checkbox when no search query is active.
  - Strict preservation of independent filter state isolation across all 7 filters.

#### 3.2 Dynamic Grand Total Calculation
- **FR-2.1**: Every summary table (DISCOM aggregate, Division hierarchy, Load category, Supply type, Connection status) must feature an explicit, bold, highlighted **Grand Total** row at the bottom.
- **FR-2.2**: The Grand Total row must be pinned to the bottom of scrollable containers (`position: sticky; bottom: 0;`) so it remains constantly visible during scrolling.
- **FR-2.3**: Grand Total values dynamically recalculate based on active dropdown filters.

#### 3.3 Strict 1:1 Metric Count Parity In-Cell Hyperlinks
- **FR-3.1**: Partition and persist exact metric slices under `output/consumer_dossiers/`:
  - `<div_code>_matching.csv.gz` (Matching consumer universe)
  - `<div_code>_paying.csv.gz` (Paying accounts `TOTAL_PAY_AMT > 0`)
  - `<div_code>_ca.csv.gz` (Valid normal assessment accounts `INF_BILL == 'N'` & $0 \le \text{CA} \le \text{LOAD} \times 10,000$)
  - `<div_code>_outstanding.csv.gz` (Accounts with ledger arrears `TOTAL_OUTSTANDING > 0`)
- **FR-3.2**: Generate aggregated DISCOM-level metric files (`<discom>_matching.csv.gz`, `<discom>_paying.csv.gz`, `<discom>_ca.csv.gz`, `<discom>_outstanding.csv.gz`), category metric files (`5_to_9_kW_...`, `Above_9_to_50_kW_...`, `Above_50_kW_...`), and statewide metric files (`ALL_UP_matching.csv.gz`, `ALL_UP_paying.csv.gz`, `ALL_UP_ca.csv.gz`, `ALL_UP_outstanding.csv.gz`).
- **FR-3.3**: Direct download hyperlinks embedded inside table cells adhere to **strict 1:1 count parity**:
  - Clicking on **"Paying Consumers"**, **"Payment Compliance %"**, **"Paid Realization (Cr)"**, or **"Total Paid (Exact INR)"** downloads strictly that exact count of paying consumers.
  - Clicking on **"Matching Consumers"** or administrative hierarchy columns downloads strictly that exact count of matching consumers.
  - Clicking on **"Current Assmt (Cr)"** downloads strictly normal assessment accounts.
  - Clicking on **"Total Outstanding (Cr)"** downloads strictly ledger arrear accounts.
  - Clicking on **"Load Category"** rows downloads strictly consumers in that load bracket.
  - Grand Total rows download strictly Statewide metric files.
  - KPI cards at the top dynamically link to the active scope's exact metric slices.
- **FR-3.4**: Files are served directly via Streamlit static serving (`[server] enableStaticServing = true`) at `app/static/`.

#### 3.4 Visual Readability, Ergonomics & Zero Truncation
- **FR-4.1**: Standard comma grouping for all integer metrics (e.g. `895,127`).
- **FR-4.2**: Dual financial metrics showing ₹ Crores (`₹ 2,479.14 Cr`) alongside exact Rupee values (`₹ 2,479,139,837.28`).
- **FR-4.3**: High-readability KPI cards structured in two rows of 3 spacious cards, completely eliminating text wrapping or numerical clipping.
- **FR-4.4**: Pure custom HTML tables styled with `white-space: nowrap !important;`, generous cell padding, right-aligned tabular numbers, sticky navy headers (`#0f172a`), and alternating zebra striping.

---

### 4. Authentic Baseline Reconciliation (September 2026 — MRI & HV)

| DISCOM | Total Files | Records Scanned | Matching Consumers (`LOAD >= 5`, `OPR=Y`, MRI/HV) | Paying Consumers (`PAY > 0`) | Payment Ratio | Total Paid Amount (₹ Cr) | Current Assessment (₹ Cr) *(Normal Bills `INF_BILL == 'N'`, `≤ 10k/kW`)* | Total Outstanding (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 108,805 | 75,815 | 69.7% | ₹ 418.46 Cr | ₹ 482.37 Cr | ₹ 7,004.27 Cr |
| **KESCO** | 20 | 1,109,208 | 41,055 | 30,853 | 75.1% | ₹ 119.47 Cr | ₹ 114.48 Cr | ₹ 2,397.75 Cr |
| **MVVNL** | 169 | 12,687,766 | 215,848 | 151,014 | 70.0% | ₹ 479.30 Cr | ₹ 495.49 Cr | ₹ 4,582.45 Cr |
| **PuVVNL** | 144 | 13,949,898 | 151,722 | 108,843 | 71.7% | ₹ 380.03 Cr | ₹ 401.73 Cr | ₹ 6,434.19 Cr |
| **PVVNL** | 168 | 10,174,482 | 377,697 | 285,085 | 75.5% | ₹ 1,081.88 Cr | ₹ 1,129.52 Cr | ₹ 4,416.47 Cr |
| **GRAND TOTAL** | **615** | **46,613,775** | **895,127** | **651,610** | **72.8%** | **₹ 2,479.14 Cr** | **₹ 2,623.58 Cr** | **₹ 24,835.13 Cr** |
