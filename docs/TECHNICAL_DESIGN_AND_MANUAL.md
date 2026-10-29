# Technical Design Document & User Manual
## MRI & High-Voltage (HV) Master Billing Analysis System

**Project:** MRI Analysis  
**Repository Directory:** `D:\AG Project\MRI Analysis`  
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
    E -- "OPR_FLG == 'Y' AND<br/>LOAD >= 5.0 AND<br/>BILL_CYC_CD in ('MRI', 'HV')" --> F["Extract Metrics:<br/>TOTAL_PAY_AMT<br/>CURRENT_ASSESSMENT (INF_BILL=='N' & 0<=CA<=LOAD*10k)<br/>TOTAL_OUTSTANDING<br/>Group by (Supply Type, Load Cat, Con Status)"]
    E -- "Does not meet criteria" --> G["Discard Record"]
    F --> H["Per-File Aggregates + Multi-Dim Slices"]
    H --> I["Collector & Hierarchy Join"]
    I --> J["DISCOM Summary CSV<br/>(output/discom_summary_092026.csv)"]
    I --> K["Division Hierarchy CSV<br/>(output/division_summary_092026.csv)"]
    I --> L["Granular Multi-Dim CSV<br/>(output/mri_hv_granular_092026.csv)"]
    J & K & L --> M1["Streamlit Interactive Dashboard<br/>(dashboard.py)"]
```

---

### 2. Core Modules & Components

#### 2.1 `mri_discom_analyzer.py`
- **Role**: Command-Line Interface (CLI) parallel data extraction engine.
- **Key Functions**:
  - `load_division_mapping(mapping_path)`: Reads sheet `Major Divisions` from `D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx`.
  - `parse_division_code(file_name)`: Regex extraction of Division Code (`DIV...`).
  - `get_load_category(load_val)`: Classifies into `5 to 9 kW`, `Above 9 to 50 kW`, and `Above 50 kW`.
  - `process_file(args_tuple)`: Streams `.csv.gz` through `gzip.open` and `csv.reader`. Applies:
    - `OPR_FLG == 'Y'`
    - `LOAD >= 5.0`
    - `BILL_CYC_CD in ('MRI', 'HV')`
    - Paid Amount = `TOTAL_PAY_AMT`
    - Current Assessment: Normal bills only (`INF_BILL == 'N'`), $0 \le \text{CA} \le \text{LOAD} \times 10,000$ ₹/Month.
    - Total Outstanding = `TOTAL_OUTSTANDING`.
    - Generates multi-dimensional slices by `(supply_type, load_category, con_status)`.
  - `main()`: Scans DISCOM directories, runs parallel workers, merges hierarchy, and writes 3 summary CSV outputs.

#### 2.2 `dashboard.py`
- **Role**: Streamlit-based interactive web dashboard for real-time visualization and filtering.
- **Key Features**:
  - **Cascading Administrative Filters**: `DISCOM` $\rightarrow$ `ZONE` $\rightarrow$ `CIRCLE` $\rightarrow$ `DIVISION`.
  - **Commercial & Technical Filters**: `SUPPLY_TYPE`, `LOAD CATEGORY`, and `CON_STATUS`.
  - **Dynamic KPI Cards**: Instantaneous state-level and filtered re-computation of consumers, collections, assessments, and arrears.
  - **Visual Charts**: Plotly bar charts and pie charts for DISCOM financial comparisons and load distributions.
  - **One-Click Export**: Download filtered division hierarchies and slices directly to CSV.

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
To execute the multi-core analysis across all DISCOM files:
```powershell
python mri_discom_analyzer.py
```

Optional flags:
- `--input-dir "D:\Master Data\092026"` : Customize master data input folder.
- `--output-dir "output"` : Destination folder for generated summary CSVs.
- `--mapping-file "D:\Division Name Mapping\UPPCL Division Code Mapping.xlsx"` : Path to division mapping file.
- `--workers 14` : Number of CPU workers for parallelization.
- `--rate-per-kw 10000.0` : Maximum assessment rate in ₹/kW/Month (default: ₹10,000).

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
