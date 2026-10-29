# Technical Design Document & User Manual
## MRI & High-Voltage (HV) Master Billing Analysis System

**Project:** MRI Analysis  
**Repository Directory:** `D:\AG Project\MRI Analysis`  
**Document Version:** 2.2.2  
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
    M2 --> CD["Consolidated DISCOM & Statewide Dossiers<br/>(output/consumer_dossiers/<discom>_consumers.csv.gz<br/>output/consumer_dossiers/ALL_UP_consumers.csv.gz)"]
    CD --> S["Static Serving Layer<br/>(static/ junction -> output/consumer_dossiers)"]
    J & K & L & S --> N["Streamlit Interactive Dashboard<br/>(dashboard.py with Direct In-Cell Hyperlinks)"]
```

---

### 2. Core Modules & Components

#### 2.1 `mri_discom_analyzer.py`
- **Role**: Command-Line Interface (CLI) parallel data extraction engine.
- **Key Functions**:
  - `load_division_mapping(mapping_path)`: Reads sheet `Major Divisions` from `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx`.
  - `parse_division_code(file_name)`: Regex extraction of Division Code (`DIV...`).
  - `process_file(args_tuple)`: Streams `.csv.gz` through `gzip.open` and `csv.reader`. Applies:
    - `OPR_FLG == 'Y'`, `LOAD >= 5.0`, `BILL_CYC_CD in ('MRI', 'HV')`.
    - Paid Amount = `TOTAL_PAY_AMT`.
    - Current Assessment: Normal bills only (`INF_BILL == 'N'`), $0 \le \text{CA} \le \text{LOAD} \times 10,000$ ₹/Month.
    - Total Outstanding = `TOTAL_OUTSTANDING`.
    - Multi-dimensional slices by `(supply_type, load_category, con_status)`.
    - **Consumer Dossier Generator**: Writes complete 161-column records to `output/consumer_dossiers/<div_code>_consumers.csv.gz`.
  - `build_consolidated_dossiers(dossiers_dir, division_records)`: Aggregates all 442 division dossiers into DISCOM-specific archives (`DVVNL_consumers.csv.gz`, etc.) and a statewide master archive (`ALL_UP_consumers.csv.gz`).
  - `main()`: Orchestrates parallel ingestion, merges hierarchy, and writes 3 summary CSV outputs + division and consolidated dossiers.

#### 2.2 `dashboard.py`
- **Role**: Streamlit-based interactive web dashboard for real-time visualization, filtering, and export.
- **Key Features**:
  - **Cascading Dropdown Filters**: Clean single-select dropdowns for `DISCOM` $\rightarrow$ `ZONE` $\rightarrow$ `CIRCLE` $\rightarrow$ `DIVISION`.
  - **Categorical Dropdown Filters**: `LOAD CATEGORY`, `SUPPLY TYPE`, and `CON_STATUS`.
  - **Direct In-Cell Download Hyperlinks**:
    - Every DISCOM name, division code, division name, and consumer count cell functions as a clickable download link for its superset dossier.
    - Dedicated action column with prominent download buttons.
  - **Persistent Grand Total Rows**: Styled with sticky positioning (`position: sticky; bottom: 0;`), bold navy text, and light blue background across all tabs.
  - **Zero-Truncation Custom HTML Engine**:
    - Pure HTML tables with `white-space: nowrap !important;`, preventing ellipses or cell clipping.
    - Right-aligned tabular numbers with comma formatting.
    - Two rows of 3 spacious KPI cards with full Rupee subtotals.
  - **Static Serving Layer**: Utilizes `.streamlit/config.toml` (`[server] enableStaticServing = true`) and a local `static` directory junction to serve compressed files directly without browser memory bottlenecks.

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

#### 3.4 Downloading Consumer Dossiers
- **Division Level**: Navigate to Tab 2 and click on any Division Code, Division Name, Consumer Count, or the `⬇️ Download` button.
- **DISCOM Level**: Navigate to Tab 1 and click on any DISCOM Name or the `⬇️ Download` button.
- **Statewide Master**: Click the Grand Total row's download link in Tab 1 or Tab 2 to download the complete 895,127-consumer dataset.
