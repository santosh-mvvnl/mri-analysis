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
    E -- "OPR_FLG == 'Y' AND<br/>LOAD >= 5.0 AND<br/>BILL_CYC_CD NOT LIKE 'MD%'" --> F["Extract TOTAL_PAY_AMT<br/>& Aggregate Counters"]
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
  - `parse_division_code(file_name)`: Robust regex extraction of Division Code (`DIV...`) from file naming conventions.
  - `process_file(file_path)`: Streams `.csv.gz` through `gzip.open` and `csv.reader`. Avoids writing decompressed files to disk. Identifies column positions dynamically from the 154-column header.
  - `main()`: Scans DISCOM directories, schedules jobs across `ProcessPoolExecutor`, accumulates global and division metrics, and writes summary CSV files.

#### 2.2 `dashboard.py`
- **Role**: Streamlit-based interactive web dashboard for real-time visualization and filtering.
- **Key Features**:
  - Executive summary cards for Total Scanned Records, Matching Consumers, Paying Consumers, and Collections in ₹ Crores.
  - Interactive DISCOM comparison bar charts (Plotly).
  - Division drill-down with multi-select DISCOM filter, search by division, and sortable data tables.
  - One-click CSV and Excel export options.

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

#### 3.3 Running the Interactive Dashboard
Launch the interactive dashboard with:
```powershell
streamlit run dashboard.py
```
Or execute the shortcut batch file:
```powershell
.\run_dashboard.bat
```
The dashboard will open automatically in your browser at `http://localhost:8501`.

---

### 4. Output Data Structure

#### 4.1 DISCOM Summary CSV (`output/discom_summary_092026.csv`)
Columns:
- `DISCOM`: Distribution utility code (`DVVNL`, `KESCO`, `MVVNL`, `PuVVNL`, `PVVNL`, `TOTAL`)
- `Total_Files`: Count of division archives processed
- `Total_Records_Scanned`: Total consumers in master billing data
- `Matching_Consumers_Load_ge_5_Non_MD`: Active consumers with load $\ge 5$ kW and non-MD billing cycle
- `Consumers_With_Payment`: Matching consumers who made payments (`TOTAL_PAY_AMT > 0`)
- `Total_Paid_Amount_INR`: Total amount collected in Indian Rupees
- `Total_Paid_Amount_Cr`: Total amount in ₹ Crores

#### 4.2 Division Summary CSV (`output/division_summary_092026.csv`)
Columns:
- `discom`: DISCOM code
- `division_code`: Division ID (e.g. `DIV211211`)
- `file_name`: Archive file name
- `total_rows`: Total rows in division archive
- `matching_consumers`: Count of matching consumers in division
- `paying_consumers`: Count of paying consumers in division
- `total_paid_amt`: Total paid amount in Indian Rupees in division
