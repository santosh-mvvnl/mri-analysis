# Software Requirements Specification (SRS)
## MRI Analysis & Master Billing Cycle Extraction System

**Document Version:** 1.0.0  
**Effective Date:** 28-October-2026  
**Author / Stakeholder:** santosh-mvvnl  
**Applicable Discoms:** DVVNL, KESCO, MVVNL, PuVVNL, PVVNL  
**Base Source Directory:** `D:\Master Data\092026`  

---

### 1. Introduction & Executive Summary

#### 1.1 Purpose
The purpose of this document is to specify the functional and technical requirements for the **MRI Analysis & Master Billing Cycle Extraction System**. The system is built to ingest, validate, filter, and summarize monthly master billing records across all five electricity distribution companies (DISCOMs) of Uttar Pradesh to isolate non-MD (Meter Download) billing cycles for operational consumers with sanctioned load of 5 kW and above.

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
- **FR-3.1**: The system shall compute the following metrics per Division and per DISCOM:
  1. `Total Files`: Count of billing archive files.
  2. `Total Records Scanned`: Total raw records evaluated.
  3. `Matching Consumers`: Total active consumers satisfying `OPR_FLG == 'Y'`, `LOAD >= 5.0`, and `BILL_CYC_CD NOT LIKE 'MD%'`.
  4. `Paying Consumers`: Count of matching consumers with `TOTAL_PAY_AMT > 0`.
  5. `Total Paid Amount (INR)`: Exact algebraic sum of `TOTAL_PAY_AMT` for matching consumers.
  6. `Total Paid Amount (Cr)`: Paid realization expressed in Indian Crores ($\text{INR} / 10^7$).

#### 3.4 Dual-Tier Reporting & Output Formats
- **FR-4.1**: Export DISCOM-level summary to `output/discom_summary_092026.csv`.
- **FR-4.2**: Export Division-level granular breakdown to `output/division_summary_092026.csv`.
- **FR-4.3**: Provide an interactive visual dashboard (`dashboard.py`) for KPI inspection, filtering, and cross-tabulation.

---

### 4. Non-Functional Requirements & Governance

#### 4.1 Strict Zero Synthetic Data Policy
- Absolutely no mock, random, synthetic, or interpolated records shall be created or stored.
- All numbers must trace back directly to raw division billing files.

#### 4.2 Performance & Scalability
- The system must process $\ge 45$ million records across 600+ files in under 180 seconds on standard multi-core hardware (14 workers).

---

### 5. Authentic Baseline Reconciliation (September 2026)

| DISCOM | Total Files | Records Scanned | Matching Consumers | Paying Consumers | Paid Amount (₹ Exact) | Paid Amount (₹ Cr) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **DVVNL** | 114 | 8,692,421 | 472,317 | 87,420 | ₹ 4,267,970,579.53 | ₹ 426.80 Cr |
| **KESCO** | 20 | 1,109,208 | 50,453 | 37,896 | ₹ 1,240,660,511.25 | ₹ 124.07 Cr |
| **MVVNL** | 169 | 12,687,766 | 535,548 | 179,029 | ₹ 5,007,188,356.12 | ₹ 500.72 Cr |
| **PuVVNL** | 144 | 13,949,898 | 353,925 | 122,706 | ₹ 3,965,621,517.49 | ₹ 396.56 Cr |
| **PVVNL** | 168 | 10,174,482 | 1,000,285 | 352,493 | ₹ 11,368,018,780.69 | ₹ 1,136.80 Cr |
| **TOTAL** | **615** | **46,613,775** | **2,412,528** | **779,544** | **₹ 25,849,459,745.08** | **₹ 2,584.95 Cr** |
