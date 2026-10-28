# Software Requirements Specification (SRS)
## MRI Analysis & Master Billing Cycle Extraction System

**Document Version:** 1.2.0  
**Effective Date:** 28-October-2026  
**Author / Stakeholder:** santosh-mvvnl  
**Applicable Discoms:** DVVNL, KESCO, MVVNL, PuVVNL, PVVNL  
**Base Source Directory:** `D:\Master Data\092026`  

---

### 1. Introduction & Executive Summary

#### 1.1 Purpose
The purpose of this document is to specify the functional and technical requirements for the **MRI Analysis & Master Billing Cycle Extraction System**. The system ingests, validates, filters, and summarizes monthly master billing records across all five electricity distribution companies (DISCOMs) of Uttar Pradesh to isolate non-MD (Meter Download) billing cycles for operational consumers with contracted load of 5 kW and above, calculating authentic collections, sanitized current assessments, and total outstanding dues.

#### 1.2 Scope
The scope encompasses all 615 division-level master billing datasets (`.csv.gz` files) for the billing cycle of September 2026 (`092026`). The pipeline performs parallel stream decompression, RFC 4180 compliant parsing, criteria-based filtering, and dual-tier aggregation (DISCOM-level and Division-level) with zero synthetic data generation.

---

### 2. Business Logic & Filtering Criteria

The system strictly executes the following business rules:

| Rule Code | Target Attribute | Technical Field | Condition / Filter | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **BR-01** | Operational Status | `OPR_FLG` | Equals `'Y'` (Case-insensitive) | Select only active, operational consumer accounts. Inactive or disconnected accounts are excluded. |
| **BR-02** | Sanctioned Load | `LOAD` | `>= 5.0` (Numeric) | Retain consumers with contracted load $\ge 5$ kW / kVA / BHP (eligible for MRI/AMR scrutiny). |
| **BR-03** | Billing Cycle | `BILL_CYC_CD` | Does NOT start with `'MD'` | Exclude standard smart meter / AMR automated download cycles (`MD01`, `MD02`, `MD03`, `MDNT`). Include non-MD cycles (`MRI`, `SBM`, `HV`, `QB01`, etc.). |
| **BR-04** | Paid Realization | `TOTAL_PAY_AMT` | Authentic Numeric Realization | Treat `TOTAL_PAY_AMT` as the definitive paid amount. Null or non-numeric values are treated as zero realization. |
| **BR-05** | Infructuous Exclusions | `INF_BILL` | Retain only `INF_BILL == 'N'` | Exclude non-standard/infructuous bills (`INF_BILL != 'N'`) from assessment aggregation. |
| **BR-06** | Assessment Outlier Filter | `CURRENT_ASSESSMENT` | $0.0 \le \text{CURRENT\_ASSESSMENT} \le \text{LOAD} \times 10,000$ | Exclude negative adjustments ($< 0$) and values exceeding consumer load $\times$ ₹10,000/kW/Month. |
| **BR-07** | Total Outstanding Arrears | `TOTAL_OUTSTANDING` | Authentic Numeric Balance | Cumulative outstanding balance across matching consumers. |

---

### 3. Functional Requirements

#### 3.1 Multi-DISCOM Dataset Discovery
- **FR-1.1**: The system shall dynamically discover and process all compressed `.csv.gz` files nested under the configured directory structure:
  - `D:\Master Data\092026\DVVNL`
  - `D:\Master Data\092026\KESCO`
  - `D:\Master Data\092026\MVVNL`
  - `D:\Master Data\092026\PuVVNL`
  - `D:\Master Data\092026\PVVNL`

#### 3.2 High-Throughput Parallel Ingestion
- **FR-2.1**: The system shall utilize multi-core process workers (`ProcessPoolExecutor`) to stream and parse compressed datasets concurrently without full uncompressed disk extraction.
- **FR-2.2**: The parser shall strictly use standard RFC 4180 parsing (`csv.reader`) to ensure embedded commas in text fields (e.g. consumer address, consumer name, remarks) do not cause column misalignment.

#### 3.3 Metric Computation
- **FR-3.1**: `Total Records Scanned`: Total raw records evaluated across 615 division archives.
- **FR-3.2**: `Matching Consumers`: Total active consumers satisfying `OPR_FLG == 'Y'`, `LOAD >= 5.0`, and `BILL_CYC_CD NOT LIKE 'MD%'`.
- **FR-3.3**: `Paying Consumers`: Count of matching consumers with `TOTAL_PAY_AMT > 0`.
- **FR-3.4**: `Total Paid Amount`: Exact algebraic sum of `TOTAL_PAY_AMT` for matching consumers.
- **FR-3.5**: `Current Assessment`: Sanitized sum of `CURRENT_ASSESSMENT` for normal bills (`INF_BILL == 'N'`) within the dynamic physical boundary ($0 \le \text{CA} \le \text{LOAD} \times ₹10,000$).
- **FR-3.6**: `Total Outstanding`: Net cumulative balance of `TOTAL_OUTSTANDING` across matching consumers.

#### 3.4 Dual-Tier Reporting & Output Formats
- **FR-4.1**: Export DISCOM-level summary to `output/discom_summary_092026.csv`.
- **FR-4.2**: Export Division-level granular breakdown to `output/division_summary_092026.csv`.
- **FR-4.3**: Provide an interactive visual dashboard (`dashboard.py`) for KPI inspection, multi-DISCOM comparison, and division drill-downs.

---

### 4. Authentic Baseline Reconciliation (September 2026)

| DISCOM | Total Files | Records Scanned | Matching Consumers | Paying Consumers | Paid Amount (₹ Cr) | Current Assmt (₹ Cr) | Total Outstanding (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 472,317 | 87,420 | ₹ 426.80 Cr | ₹ 758.65 Cr | ₹ 10,239.85 Cr |
| **KESCO** | 20 | 1,109,208 | 50,453 | 37,896 | ₹ 124.07 Cr | ₹ 119.97 Cr | ₹ 2,415.92 Cr |
| **MVVNL** | 169 | 12,687,766 | 535,548 | 179,029 | ₹ 500.72 Cr | ₹ 662.94 Cr | ₹ 6,345.22 Cr |
| **PuVVNL** | 144 | 13,949,898 | 353,925 | 122,706 | ₹ 396.56 Cr | ₹ 497.84 Cr | ₹ 8,841.01 Cr |
| **PVVNL** | 168 | 10,174,482 | 1,000,285 | 352,493 | ₹ 1,136.80 Cr | ₹ 1,612.90 Cr | ₹ 8,983.85 Cr |
| **TOTAL** | **615** | **46,613,775** | **2,412,528** | **779,544** | **₹ 2,584.95 Cr** | **₹ 3,652.29 Cr** | **₹ 36,825.84 Cr** |
