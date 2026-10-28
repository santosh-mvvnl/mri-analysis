# Technical Design Document & User Manual
## MRI Master Billing Data Extraction & Analysis System

**Project:** MRI Analysis  
**Repository Directory:** `D:\AG Project\MRI Analysis`  
**Author:** santosh-mvvnl  

---

### 1. Architecture Overview

```mermaid
flowchart TD
    A["Raw Master Data Files<br/>(D:\Master Data\092026\*.csv.gz)"] --> B["Multi-Process Pool Executor<br/>(14 Concurrent Workers)"]
    B --> C["Worker Process: Gzip In-Memory Stream"]
    C --> D["RFC 4180 CSV Reader Engine"]
    D --> E{"Filter Condition Evaluation"}
    E -- "OPR_FLG == 'Y' AND<br/>LOAD >= 5.0 AND<br/>BILL_CYC_CD NOT LIKE 'MD%'" --> F["Extract Metrics:<br/>TOTAL_PAY_AMT<br/>CURRENT_ASSESSMENT (INF_BILL == 'N' & 0 <= CA <= LOAD * 10k)<br/>TOTAL_OUTSTANDING"]
    E -- "Does not meet criteria" --> G["Discard Record"]
    F --> H["Per-File Aggregates (Division Code)"]
    H --> I["Collector Accumulator"]
    I --> J["DISCOM Summary CSV<br/>(output/discom_summary_092026.csv)"]
    I --> K["Division Summary CSV<br/>(output/division_summary_092026.csv)"]
    J & K --> L["Streamlit Interactive Dashboard<br/>(dashboard.py)"]
```

---

### 2. Core Modules & Components

#### 2.1 `mri_discom_analyzer.py`
- **Role**: Command-Line Interface (CLI) parallel data extraction engine.
- **Key Functions**:
  - `parse_division_code(file_name)`: Regex extraction of Division Code (`DIV...`) from file naming conventions.
  - `process_file(args_tuple)`: Streams `.csv.gz` through `gzip.open` and `csv.reader`. Applies:
    - `OPR_FLG == 'Y'`
    - `LOAD >= 5.0`
    - `BILL_CYC_CD` not starting with `MD`
    - Paid Amount = `TOTAL_PAY_AMT`
    - Current Assessment: Normal bills only (`INF_BILL == 'N'`), $0 \le \text{CA} \le \text{LOAD} \times 10,000$ ₹/Month.
    - Total Outstanding = `TOTAL_OUTSTANDING`.
  - `main()`: Scans DISCOM directories, schedules jobs across `ProcessPoolExecutor`, accumulates global and division metrics, and writes summary CSV files.

#### 2.2 `dashboard.py`
- **Role**: Streamlit-based interactive web dashboard for real-time visualization and filtering.
- **Key Features**:
  - 5 High-Level KPI cards (Total Records, Matching Consumers, Paying Consumers, Current Assessment in ₹ Cr, Total Outstanding in ₹ Cr).
  - Visual comparison charts for collections vs assessments vs outstanding across DISCOMs.
  - Division drill-down with multi-select DISCOM filter, division search, and sortable columns.
  - One-click CSV export options.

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
