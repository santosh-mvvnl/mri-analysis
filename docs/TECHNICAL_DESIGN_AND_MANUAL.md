# Technical Design Document & User Manual
## MRI & High-Voltage (HV) Master Billing Analysis System

**Project:** MRI Analysis  
**Repository Directory:** `D:\AG Project\MRI Analysis`  
**Document Version:** 2.5.0  
**Author:** santosh-mvvnl  

---

### 1. Architecture Overview

```mermaid
flowchart TD
    A["Raw Master Billing Archives<br/>(D:\Master Data\092026\*.csv.gz)"] --> B["Multi-Process Pool Executor<br/>(14 Concurrent Workers)"]
    M["UPPCL Division Code Mapping.xlsx<br/>(Sheet: Major Divisions)"] --> B
    B --> C["Worker Process: Gzip In-Memory Stream"]
    C --> D["RFC 4180 CSV Reader Engine"]
    D --> E{"Filter Condition Evaluation"}
    E -- "OPR_FLG == 'Y' AND<br/>LOAD >= 5.0 AND<br/>BILL_CYC_CD in ('MRI', 'HV')" --> F["Extract Metrics:<br/>TOTAL_PAY_AMT<br/>CURRENT_ASSESSMENT (INF_BILL=='N' & 0<=CA<=LOAD*10k)<br/>TOTAL_OUTSTANDING<br/>Export 161-Col Consumer Dossiers"]
    E -- "Does not meet criteria" --> G["Discard Record"]
    F --> H["Per-File Aggregates + Multi-Dim Slices"]
    H --> I["Collector & Hierarchy Join"]
    I --> J["DISCOM Summary CSV (Grand Total)<br/>(output/discom_summary_092026.csv)"]
    I --> K["Division Hierarchy CSV (Grand Total)<br/>(output/division_summary_092026.csv)"]
    I --> L["Granular Multi-Dim CSV<br/>(output/mri_hv_granular_092026.csv)"]
    I --> M2["Division Dossiers (161 Columns)<br/>(output/consumer_dossiers/DIV*.csv.gz)"]
    M2 --> P["Exact Metric Partitioning Engine<br/>(partition_dossiers_v2.py)"]
    P --> MP["Metric Slices per Division:<br/>_matching.csv.gz<br/>_paying.csv.gz<br/>_ca.csv.gz<br/>_outstanding.csv.gz"]
    MP --> CD["Consolidated DISCOM, Category & Statewide Metric Slices<br/>(output/consumer_dossiers/<discom>_<metric>.csv.gz<br/>output/consumer_dossiers/ALL_UP_<metric>.csv.gz)"]
    CD --> S["Static Serving Layer<br/>(static/ junction -> output/consumer_dossiers)"]
    J & K & L & S --> N["Streamlit Interactive Dashboard<br/>(dashboard.py with 1:1 Metric Count Hyperlinks)"]
```

---

### 2. Core Modules & Components

#### 2.1 `mri_discom_analyzer.py`
- **Role**: Command-Line Interface (CLI) parallel data extraction engine.
- **Key Functions**:
  - `load_division_mapping(mapping_path)`: Reads sheet `Major Divisions` and sheet `All Div as per Billed Oct-25` from `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx` and auxiliary sources. Builds prefix lookup maps (`d1_to_discom`, `d2_to_zone`, `d4_to_circle`).
  - `resolve_division_info(div_code, ...)`: Resolves any unmapped division code using numeric prefix fallback rules (`d1` -> DISCOM, `d2` -> Zone, `d4` -> Circle) and retains `division_code` as `division_name`.
  - `normalize_discom(discom_raw)`: Standardizes variant spellings (e.g. `PUVNL` -> `PuVVNL`).
  - `parse_division_code(file_name)`: Regex extraction of Division Code (`DIV...`).
  - `process_file(args_tuple)`: Streams `.csv.gz` through `gzip.open` and `csv.reader`. Applies:
    - `OPR_FLG == 'Y'`, `LOAD >= 5.0`, `BILL_CYC_CD in ('MRI', 'HV')`.
    - Paid Amount = `TOTAL_PAY_AMT`.
    - Current Assessment: Normal bills only (`INF_BILL == 'N'`), $0 \le \text{CA} \le \text{LOAD} \times 10,000$ ₹/Month.
    - Total Outstanding = `TOTAL_OUTSTANDING`.
    - Multi-dimensional slices by `(supply_type, load_category, con_status)`.
    - **Consumer Dossier Generator**: Writes complete 161-column records to `output/consumer_dossiers/<div_code>_consumers.csv.gz`.
  - `build_consolidated_dossiers(dossiers_dir, division_records)`: Aggregates all 615 division dossiers into DISCOM-specific archives (`DVVNL_consumers.csv.gz`, etc.) and a statewide master archive (`ALL_UP_consumers.csv.gz`).
  - `main()`: Orchestrates parallel ingestion, merges hierarchy, and writes 3 summary CSV outputs + division and consolidated dossiers.

#### 2.2 `partition_dossiers_v2.py`
- **Role**: High-speed parallel partitioning engine that splits all division consumer dossiers into exact metric files with strict 1:1 count parity:
  - `<div_code>_matching.csv.gz`: Exact matching consumer universe.
  - `<div_code>_paying.csv.gz`: Exact paying consumers (`TOTAL_PAY_AMT > 0`).
  - `<div_code>_ca.csv.gz`: Exact normal assessment accounts (`INF_BILL == 'N'` & $0 \le \text{CA} \le \text{LOAD} \times 10,000$).
  - `<div_code>_outstanding.csv.gz`: Exact ledger arrears accounts (`TOTAL_OUTSTANDING > 0`).
  - Consolidated aggregates for DISCOMs (`<discom>_<metric>.csv.gz`), load categories (`5_to_9_kW_<metric>.csv.gz`, etc.), and Statewide (`ALL_UP_<metric>.csv.gz`).

#### 2.3 `dashboard.py`
- **Role**: Streamlit-based interactive web dashboard for real-time visualization, filtering, and export.
- **Key Features**:
  - **Hierarchical Cascading Checkbox Dropdowns with Excel AutoFilter**:
    - Contextual dropdown filters with adjacent checkboxes for `DISCOM` $\rightarrow$ `ZONE` $\rightarrow$ `CIRCLE` $\rightarrow$ `DIVISION`.
    - All options checked by default (`value=True`).
    - **Excel AutoFilter Search**: Integrated search input box at the top of each popover for real-time filtering of long option lists.
    - **`(Select All Search Results)` Checkbox**: Toggles all matching search results in one click.
    - **`Add current selection to filter` Checkbox**: Controls whether search selections are added incrementally to existing choices or replace them exclusively.
    - **`(Select All)` Checkbox**: Shown when search query is empty to toggle all available options.
    - Dedicated "Select All" / "Clear All" controls operating with strict independent filter state isolation (never altering upstream/downstream selections).
    - Preserves user choice memory (`st.session_state["user_choices_<dim>"]`) across upstream filter toggles.
    - Instant live badge count updates on checkbox interactions.
  - **Categorical Dropdown Filters**: `LOAD CATEGORY`, `SUPPLY TYPE`, and `CON_STATUS` with identical checkbox ergonomics.
  - **Strict 1:1 Metric Count In-Cell Hyperlinks**:
    - Clicking on "Paying Consumers", "Payment Compliance %", "Paid Realization (Cr)", or "Total Paid (Exact INR)" downloads strictly that exact count of paying accounts.
    - Clicking on "Matching Consumers" or hierarchy columns downloads strictly matching accounts.
    - Clicking on "Current Assessment (Cr)" downloads strictly normal assessment accounts.
    - Clicking on "Total Outstanding (Cr)" downloads strictly ledger arrear accounts.
    - Clicking on "Load Category" rows downloads strictly consumers in that specific bracket.
    - Grand Total rows download strictly Statewide metric files (`ALL_UP_...`).
    - Dynamic KPI cards at the top dynamically link to the active scope's exact metric slices.
  - **Zero-Truncation Custom HTML Engine**:
    - Pure HTML tables with `white-space: nowrap !important;`, preventing ellipses or cell clipping.
    - Right-aligned tabular numbers with Indian comma formatting (`en-IN`).
    - Two rows of 3 spacious KPI cards with full Rupee subtotals.
  - **Static Serving Layer**: Utilizes `.streamlit/config.toml` (`[server] enableStaticServing = true`) and a local `static` directory junction pointing to `output/consumer_dossiers` to serve compressed files directly without browser memory bottlenecks.

---

### 3. User Execution Manual

#### 3.1 Prerequisites & Installation
Ensure Python 3.10+ is installed on the system.

Install project dependencies:
```powershell
cd "D:\AG Project\MRI Analysis"
pip install -r requirements.txt
```

#### 3.2 Running the Extraction Engine
To execute the multi-core analysis across all DISCOM files and generate dossiers:
```powershell
python mri_discom_analyzer.py
```

#### 3.3 Running the Interactive Dashboard
Launch the interactive dashboard with:
```powershell
python -m streamlit run dashboard.py
```
Or execute the shortcut batch file:
```powershell
.\run_dashboard.bat
```
The dashboard will open automatically in your browser at `http://localhost:8501`.

#### 3.4 Downloading Consumer Dossiers with Exact Count Parity
- **Division Level**: Navigate to Tab 2 and click on any specific cell:
  - Click on **Matching Consumers** or Division Code/Name to download the exact matching accounts list.
  - Click on **Paying Consumers** or **Paid Realization** to download strictly paying accounts (`TOTAL_PAY_AMT > 0`).
  - Click on **Current Assmt** to download strictly normal assessment accounts.
  - Click on **Total Outstanding** to download strictly ledger arrear accounts.
- **DISCOM Level**: Navigate to Tab 1 and click on the corresponding metric cell to download that DISCOM's exact metric partition.
- **Statewide Master**: Click the Grand Total row's cells in Tab 1 or Tab 2 to download the complete statewide metric files (895,127 matching or 651,610 paying).
