# Software Requirements Specification (SRS)
## MRI & High-Voltage (HV) Master Billing Analysis System

**Document Version:** 2.1.0  
**Effective Date:** 29-October-2026  
**Author / Stakeholder:** santosh-mvvnl  
**Applicable Discoms:** DVVNL, KESCO, MVVNL, PuVVNL, PVVNL  
**Base Source Directory:** `D:\Master Data\092026`  
**Division Hierarchy Mapping:** `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx` (`Major Divisions`)

---

### 1. Introduction & Executive Summary

#### 1.1 Purpose
The purpose of this document is to specify the functional and technical requirements for the **MRI & High-Voltage (HV) Master Billing Analysis System**. The system ingests, validates, filters, and summarizes monthly master billing records across all five electricity distribution companies (DISCOMs) of Uttar Pradesh to isolate consumers on **`MRI`** and **`HV`** billing cycles with contracted load of 5 kW and above, calculating authentic collections, sanitized current assessments, and total outstanding dues. The system joins data with the official administrative hierarchy (Zone, Circle, Division), provides cascading dropdown navigation, dynamically generates Grand Totals across all tables, enforces high visual readability, and exports complete 161-column superset consumer dossiers for division-level auditing.

#### 1.2 Scope
The scope encompasses all 615 division-level master billing datasets (`.csv.gz` files) for the billing cycle of September 2026 (`092026`). The pipeline performs parallel stream decompression, RFC 4180 compliant parsing, criteria-based filtering, and multi-tier aggregation with zero synthetic data generation.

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
| **BR-09** | Superset Consumer Dossier | All 154 Raw Cols + 7 Mapped | 161 Columns Export | Export division-level dossiers for instant audit and verification. |

---

### 3. Functional Requirements

#### 3.1 Dropdown Navigation & Cascading Filters
- **FR-1.1**: Provide clean dropdown selectors (`st.selectbox`) with `"All ..."` defaults for:
  - `DISCOM` (`All DISCOMs` + utilities)
  - `ZONE` (cascading from selected DISCOM)
  - `CIRCLE` (cascading from selected Zone)
  - `DIVISION` (cascading from selected Circle)
  - `LOAD CATEGORY` (`All Load Categories`, `5 to 9 kW`, `Above 9 to 50 kW`, `Above 50 kW`)
  - `SUPPLY TYPE` (`All Supply Types` + individual tariffs)
  - `CON_STATUS` (`All Statuses`, `IN SERVICE`, `TD`, `TD >6 MONTHS`)

#### 3.2 Dynamic Grand Total Calculation
- **FR-2.1**: Every summary table (DISCOM summary, Division hierarchy, Load category, Supply type, Connection status) must compute and append an explicit **Grand Total** row at the bottom.
- **FR-2.2**: The Grand Total row must dynamically update whenever dropdown filters are changed.

#### 3.3 Superset Consumer Dossier Downloads
- **FR-3.1**: Partition and persist division-level consumer lists under `output/consumer_dossiers/<div_code>_consumers.csv.gz`.
- **FR-3.2**: Each consumer record shall contain the full 161-column superset (7 administrative hierarchy columns + 154 raw master billing columns).
- **FR-3.3**: Provide one-click division dossier downloads in the dashboard.

#### 3.4 Visual Readability & Typography
- **FR-4.1**: Standard comma grouping for all integer metrics (e.g. `108,805`).
- **FR-4.2**: Dual financial metrics showing exact values and ₹ Crores (`₹ 418.46 Cr`).
- **FR-4.3**: Custom CSS for high-contrast typography, generous cell padding, and right-aligned numerical data.

---

### 4. Authentic Baseline Reconciliation (September 2026 — MRI & HV)

| DISCOM | Total Files | Records Scanned | Matching Consumers (`LOAD >= 5`, `OPR=Y`, MRI/HV) | Paying Consumers (`PAY > 0`) | Payment Ratio | Total Paid Amount (₹ Cr) | Current Assessment (₹ Cr) *(Normal Bills `INF_BILL == 'N'`, `≤ 10k/kW`)* | Total Outstanding (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 108,805 | 75,815 | 69.7% | ₹ 418.46 Cr | ₹ 482.37 Cr | ₹ 7,004.27 Cr |
| **KESCO** | 20 | 1,109,208 | 41,055 | 30,853 | 75.1% | ₹ 119.47 Cr | ₹ 114.48 Cr | ₹ 2,397.75 Cr |
| **MVVNL** | 169 | 12,687,766 | 215,848 | 151,014 | 70.0% | ₹ 479.30 Cr | ₹ 495.49 Cr | ₹ 4,582.45 Cr |
| **PuVVNL** | 144 | 13,949,898 | 151,722 | 108,843 | 71.7% | ₹ 380.03 Cr | ₹ 401.73 Cr | ₹ 6,434.19 Cr |
| **PVVNL** | 168 | 10,174,482 | 377,697 | 285,085 | 75.5% | ₹ 1,081.88 Cr | ₹ 1,129.52 Cr | ₹ 4,416.47 Cr |
| **GRAND TOTAL** | **615** | **46,613,775** | **895,127** | **651,610** | **72.8%** | **₹ 2,479.14 Cr** | **₹ 2,623.58 Cr** | **₹ 24,835.13 Cr** |
