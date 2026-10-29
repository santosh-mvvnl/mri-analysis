# Software Requirements Specification (SRS)
## MRI & High-Voltage (HV) Master Billing Analysis System

---

### Document Control
- **Document Version:** 2.1.0
- **Status:** Approved / Maintained
- **Project Name:** MRI & High-Voltage (HV) Master Billing Analysis System
- **Operating Utilities:** Uttar Pradesh Power Corporation Limited (UPPCL) Distribution Companies:
  - Dakshinanchal Vidyut Vitran Nigam Limited (**DVVNL**)
  - Kanpur Electricity Supply Company (**KESCO**)
  - Madhyanchal Vidyut Vitran Nigam Limited (**MVVNL**)
  - Purvanchal Vidyut Vitran Nigam Limited (**PuVVNL**)
  - Paschimanchal Vidyut Vitran Nigam Limited (**PVVNL**)
- **Data Period:** September 2026 Master Billing Registers
- **Mandate:** Universal Agent Rules & Global Development Standards (Rule #4, Rule #6, Rule #7, Rule #8, Rule #9)

---

## 1. System Overview & Purpose

The **MRI & High-Voltage (HV) Master Billing Analysis System** is an automated data processing, audit reconciliation, and interactive analytics platform. The application scans, ingests, and analyzes over 46.6 million master billing records across all 5 DISCOMs in Uttar Pradesh, isolating the high-revenue, high-load consumer portfolio:
1. Operational status: **`OPR_FLG == 'Y'`**
2. Sanctioned contract load: **$\ge 5.0$ kW / kVA / BHP**
3. Billing cycle: **`BILL_CYC_CD in ('MRI', 'HV')`** (Meter Reading Instrument and High Voltage)

The system maps all records to the authoritative administrative hierarchy of Uttar Pradesh (DISCOM, Zone, Circle, Division, and District) using the official UPPCL Division Code Mapping. It provides instant web-based analytical exploration, drill-down filtering with full Microsoft Excel AutoFilter semantics, and clickable 1:1 row count parity audit downloads.

---

## 2. Universal Compliance & Global Standards

### 2.1 Strict Zero Synthetic Data Policy (Pure Authentic Portal Data)
- **Zero Synthetic Generation:** Total prohibition of dummy names, synthetic applicant IDs, fake phone numbers, simulated revenue figures, mock receipts, or arbitrary status defaults.
- **Source Fidelity:** Every metric, KPI count, revenue total, and breakdown must strictly reflect authentic source billing records.
- **Absent Attributes:** Where source records lack specific attributes, the system displays `"-"`, empty sets, or `"Not Available on Portal"` rather than placeholder or guessed values.

### 2.2 Summary Hyperlinks and Strict 1:1 Data Parity
- **Clickable Metrics:** Every displayed numerical aggregate, KPI card, and table cell representing consumer counts or financial quantities functions as a clickable download link.
- **Strict 1:1 Parity:** The downloaded CSV/Excel file must contain the exact number of qualified consumer rows matching the clicked summary value (excluding the header row).
- **Filter Retention:** Detail file generation strictly preserves all active hierarchical, status, and search filters.

### 2.3 Indian Number Formatting
- **Standard Comma Grouping:** All numerical quantities and financial figures in summaries, tables, charts, and KPI cards must follow the Indian numbering system (`1,000`, `10,000`, `1,00,000`, `10,00,000`, `1,00,00,000`).
- **Data Integrity:** Formatting is applied as a display transformation without altering underlying integer or floating-point precision used in calculations.

---

## 3. Functional Requirements

### 3.1 Data Ingestion & Administrative Hierarchy Mapping
- **FR-1.1:** Process and validate master billing files across all DISCOMs (DVVNL, KESCO, MVVNL, PuVVNL, PVVNL).
- **FR-1.2:** Join raw billing records with `UPPCL Division Code Mapping.xlsx` on division code.
- **FR-1.3:** Dynamically extract and assign Zone, Circle, Division, and District names.
- **FR-1.4:** Generate partitioned 161-column superset consumer dossiers per division (`output/consumer_dossiers/<div_code>_consumers.csv.gz`).

### 3.2 Key Performance Indicators & Financial Metrics
- **FR-2.1 Total Consumers:** Count of operational consumers with $\ge 5$ kW load on MRI/HV billing.
- **FR-2.2 Paying Consumers:** Count of consumers with `TOTAL_PAY_AMT > 0`.
- **FR-2.3 Payment Realization Ratio:** $\frac{\text{Paying Consumers}}{\text{Total Consumers}} \times 100\%$.
- **FR-2.4 Total Revenue Realized:** Authentic sum of `TOTAL_PAY_AMT`.
- **FR-2.5 Current Assessment:** Validated billing assessment on normal bills (`INF_BILL == 'N'`) subject to the physical load limit ($0 \le \text{CA} \le \text{LOAD} \times ₹10,000$).
- **FR-2.6 Total Outstanding:** Sum of cumulative arrears and outstanding dues (`TOTAL_OUTSTANDING`).

### 3.3 Contextual Dropdown Filters with Excel AutoFilter Semantics
- **FR-3.1 Adjacent Checkboxes:** Every filter option in DISCOM, Zone, Circle, Division, Tariff Category, and Billing Cycle dropdowns must have an adjacent checkbox for discrete selection.
- **FR-3.2 Default State (All Checked):** On initial dashboard load, all options default to checked (`value=True`).
- **FR-3.3 Dedicated Top Search Box:** Each filter dropdown contains a top search input for real-time substring filtering across option names.
- **FR-3.4 Manual Search Selection (Unchecked by Default):**
  - When a search term is entered or re-entered, matching options start **UNCHECKED (`False`)**.
  - `(Select All Search Results)` starts **UNCHECKED (`False`)**.
  - The user explicitly chooses which matching items to select.
- **FR-3.5 `Add current selection to filter` Option:**
  - **Unchecked (Default — Excel AutoFilter Standard):** Selecting search items isolates the filter to only the newly selected items, replacing prior selections.
  - **Checked:** Selecting search items incrementally merges newly selected search items with the previously active selections (`committed_base`).
- **FR-3.6 Persistent Committed Base Snapshot:**
  - The filter engine snapshots active selections as `committed_base` before a new search query executes.
  - Successive multi-search queries retain previous selections without memory loss when `Add current selection to filter` is enabled.
- **FR-3.7 Dynamic Master Checkbox:**
  - When the search box is empty, display `(Select All)` with the count of available options.
  - When text is in the search box, display `(Select All Search Results)` with matching count.
- **FR-3.8 Pure Master Checkbox Control:** Bulk selection is controlled exclusively via master checkboxes without internal push buttons.
- **FR-3.9 Independent Filter State Isolation:** Interacting with one filter never clears or alters the active selections in any other filter. Global clearing is strictly reserved for the dedicated "Reset All Filters" button.
- **FR-3.10 Cascading Consistency:** Downstream filters dynamically refresh their available options based on upstream selections while retaining user choice states.

---

## 4. Non-Functional Requirements

### 4.1 Performance & Scalability
- **NFR-1.1:** Chunked and multi-core processing of 46.6+ million records within system RAM constraints.
- **NFR-1.2:** Gzip compression for divisional consumer dossiers to minimize disk footprint while enabling instant streaming downloads.
- **NFR-1.3:** Streamlit caching (`@st.cache_data`) keyed on file modification timestamps (`os.path.getmtime`) for responsive dashboard navigation and zero stale cache artifacts.

### 4.2 Usability & Accessibility
- **NFR-2.1:** High-contrast professional typography (deep slate headers, crisp tabular rows, clean borders).
- **NFR-2.2:** Sticky table headers and explicit Grand Total rows across all tabular presentations.
- **NFR-2.3:** Universal dual currency display (₹ Crores alongside exact Indian rupee figures).

### 4.3 Data Integrity & Auditability
- **NFR-3.1:** 100% summary-to-list count reconciliation across all administrative levels.
- **NFR-3.2:** Unmapped divisions flagged explicitly in audit reports without dropping valid consumer records.

---

## 5. System Architecture & Traceability Matrix

| Requirement ID | Component | Implementation Reference | Verification Method |
| :--- | :--- | :--- | :--- |
| **FR-1.1 - FR-1.4** | Data Processing Engine | `mri_discom_analyzer.py` | CSV output schema & row count check |
| **FR-2.1 - FR-2.6** | Analytics & KPI Engine | `dashboard.py` (`load_datasets`) | Mathematical reconciliation vs source |
| **FR-3.1 - FR-3.10** | Filter Engine | `dashboard.py` (`render_hierarchical_checkbox_dropdown`) | Automated unit test & interactive UI test |
| **NFR-1.1 - NFR-1.3** | Caching & Performance | `dashboard.py` (`@st.cache_data`) | File mtime invalidation check |
| **NFR-2.1 - NFR-2.3** | UI & Styling | `dashboard.py` (Custom CSS injection) | Visual inspection & responsiveness check |
| **NFR-3.1 - NFR-3.2** | Parity & Audit | `dashboard.py` (`make_cell_link`) | Hyperlink count vs CSV row count parity |
