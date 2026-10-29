# Technical Design Document & Operational Manual
## MRI & High-Voltage (HV) Master Billing Analysis System

---

### Document Control
- **Document Version:** 2.1.0
- **System Version:** September 2026 Release
- **Target Audience:** System Architects, Developers, Quality Engineers, and UPPCL Operational Analysts
- **Mandate:** Universal Agent Rules & Global Development Standards (Rule #4, Rule #6, Rule #7, Rule #8, Rule #9)

---

## 1. System Architecture & Pipeline Flow

The system operates as a decoupled, two-stage data intelligence architecture:
1. **Extraction & Enrichment Pipeline (`mri_discom_analyzer.py`)**:
   - Multi-core streaming reader traversing raw UPPCL master billing registers across DVVNL, KESCO, MVVNL, PuVVNL, and PVVNL.
   - Filters records by `LOAD >= 5.0`, `OPR_FLG == 'Y'`, and `BILL_CYC_CD in ('MRI', 'HV')`.
   - Joins records against `UPPCL Division Code Mapping.xlsx` to attach Zone, Circle, Division, and District metadata.
   - Exports aggregated summaries (`output/discom_summary_092026.csv`, `output/division_summary_092026.csv`, `output/mri_hv_granular_092026.csv`) and gzip-compressed divisional dossiers (`output/consumer_dossiers/<div_code>_consumers.csv.gz`).
2. **Interactive Presentation & Reconciliation Dashboard (`dashboard.py`)**:
   - Built on Streamlit with custom CSS rendering, responsive multi-dimensional analytics, and client-side data streaming.
   - Provides pure Microsoft Excel AutoFilter semantics with manual search selection and explicit add-to-filter branching.
   - Serves clickable table cells linking directly to filtered subsets and divisional dossiers with strict 1:1 count parity.

```mermaid
flowchart TD
    A["Raw UPPCL Billing Registers (46.6M+ Records)"] --> B["mri_discom_analyzer.py"]
    M["UPPCL Division Code Mapping.xlsx"] --> B
    B --> C["DISCOM & Division Summaries (CSV)"]
    B --> D["Granular Analysis Dataset (CSV)"]
    B --> E["161-Col Divisional Dossiers (.csv.gz)"]
    C --> F["dashboard.py (Streamlit Engine)"]
    D --> F
    E --> F
    F --> G["Multi-Dimensional KPI Dashboards"]
    F --> H["Contextual Excel AutoFilter Dropdowns"]
    F --> I["Clickable 1:1 Audit Downloads"]
```

---

## 2. Contextual Excel AutoFilter State Machine

### 2.1 Session State Keys & Data Structures
For each filter dimension (e.g. `discom`, `zone`, `circle`, `division`, `tariff`, `bill_cycle`), the following keys are managed in `st.session_state`:
- `user_choices_<prefix>`: `dict[str, bool]` — Maps every distinct available value to its checked status (`True`/`False`).
- `committed_base_<prefix>`: `set[str]` — Captures the active selection snapshot prior to the initiation of a search query.
- `<prefix>_search_box`: `str` — Stores the current substring query entered in the search box.
- `<prefix>_last_search`: `str` — Tracks the preceding query to detect query transitions.
- `<prefix>_chk_add_to_filter`: `bool` — Controls whether current search selections are added to prior selections or replace them.
- `<prefix>_chk_all_results`: `bool` — Controls bulk selection/deselection of all items matching the active search.
- `<prefix>_chk_select_all`: `bool` — Controls bulk selection/deselection when no search query is active.

### 2.2 Event Handlers & State Transitions

#### 1. Query Entry / Modification Transition
When `current_search != last_search`:
```python
if current_search and current_search != last_search:
    # Snapshot active selection before query changes
    st.session_state[base_key] = {opt for opt in available_options if choice_dict.get(opt, True)}
    matching_now = [opt for opt in available_options if current_search.lower() in str(opt).lower()]
    # Manual selection: search items start UNCHECKED
    for opt in matching_now:
        st.session_state[f"{key_prefix}_chk_{opt}"] = False
    st.session_state[f"{key_prefix}_chk_all_results"] = False
    st.session_state[f"{key_prefix}_chk_add_to_filter"] = False
    st.session_state[last_search_key] = current_search
```

#### 2. Individual Option Checkbox Toggle (`on_filter_checkbox_toggle`)
```python
if is_searching:
    selected_in_search = {
        o for o in matching_options 
        if (st.session_state.get(f"{key_prefix}_chk_{o}", False) if o != opt else val)
    }
    if not add_to_curr:
        for o in available_options:
            choice_dict[o] = (o in selected_in_search)
    else:
        for o in available_options:
            choice_dict[o] = (o in committed or o in selected_in_search)
    st.session_state[f"{key_prefix}_chk_all_results"] = (
        len(selected_in_search) == len(matching_options) and len(matching_options) > 0
    )
else:
    choice_dict[opt] = val
```

#### 3. Add Current Selection Toggle (`on_toggle_add_to_filter`)
```python
if new_val:
    for opt in available_options:
        choice_dict[opt] = (opt in committed or opt in selected_in_search)
else:
    for opt in available_options:
        choice_dict[opt] = (opt in selected_in_search)
```

#### 4. Search Results Master Toggle (`on_toggle_search_results`)
```python
for opt in matching_options:
    st.session_state[f"{key_prefix}_chk_{opt}"] = new_val
if new_val:
    if add_to_curr:
        for opt in available_options:
            choice_dict[opt] = (opt in committed or opt in matching_options)
    else:
        for opt in available_options:
            choice_dict[opt] = (opt in matching_options)
else:
    if add_to_curr:
        for opt in available_options:
            choice_dict[opt] = (opt in committed and opt not in matching_options)
    else:
        for opt in available_options:
            choice_dict[opt] = False
```

---

## 3. Strict 1:1 Parity & In-Memory Hyperlink Generation

Every summary cell displaying consumer counts or financial quantities is converted into a direct client download hyperlink via `make_cell_link`:
- The displayed value is computed using:
  ```python
  subset = df[df[col].isin(active_selections)]
  summary_count = len(subset)
  ```
- The linked CSV/file content is dynamically generated from `subset` with exact matching filters.
- Data URI or pre-generated file downloads strictly ensure:
  $$\text{Row Count}(\text{Downloaded File}) - 1 = \text{Displayed Cell Count}$$

---

## 4. Operational Manual & Deployment Guide

### 4.1 Prerequisites & Environment Setup
- Python 3.10+ (64-bit recommended)
- Dependencies installed from `requirements.txt`:
  ```powershell
  pip install -r requirements.txt
  ```

### 4.2 Running the Pipeline
To re-extract and aggregate from source registers:
```powershell
python mri_discom_analyzer.py
```

### 4.3 Launching the Dashboard
Launch the interactive dashboard locally:
```powershell
.\run_dashboard.bat
```
Or directly using Streamlit:
```powershell
python -m streamlit run dashboard.py --server.port 8501
```

### 4.4 Filter Reset & Cache Refresh
- **Filter Reset:** Use the dedicated "Reset All Filters" button in the sidebar or top banner to restore all filters to the default (`value=True`) state.
- **Cache Invalidation:** The caching layer monitors file modification timestamps (`os.path.getmtime`). Re-running `mri_discom_analyzer.py` automatically updates timestamps, triggering cache invalidation without requiring a manual server restart.
