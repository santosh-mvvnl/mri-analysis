import os
import streamlit as st
import pandas as pd
import plotly.express as px

st.set_page_config(
    page_title="UPPCL Master Billing MRI & HV Analysis",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded"
)

# File Paths
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")
DISCOM_CSV = os.path.join(OUTPUT_DIR, "discom_summary_092026.csv")
DIV_CSV = os.path.join(OUTPUT_DIR, "division_summary_092026.csv")
GRAN_CSV = os.path.join(OUTPUT_DIR, "mri_hv_granular_092026.csv")

@st.cache_data
def load_data():
    if not os.path.exists(DISCOM_CSV) or not os.path.exists(DIV_CSV) or not os.path.exists(GRAN_CSV):
        return None, None, None
    discom_df = pd.read_csv(DISCOM_CSV)
    div_df = pd.read_csv(DIV_CSV)
    gran_df = pd.read_csv(GRAN_CSV)
    return discom_df, div_df, gran_df

st.title("⚡ UPPCL Master Billing Analysis — MRI & HV Cycles")
st.caption("Month: **September 2026 (092026)** | Conditions: `OPR_FLG == 'Y'`, `LOAD >= 5 kW`, `BILL_CYC_CD in ('MRI', 'HV')`, Paid = `TOTAL_PAY_AMT`, CA: `INF_BILL == 'N'` & `0 <= CA <= LOAD * 10,000`")

discom_df, div_df, gran_df = load_data()

if discom_df is None or div_df is None or gran_df is None:
    st.warning("⚠️ Processed summary datasets not found. Please run `python mri_discom_analyzer.py` first to generate the datasets.")
    if st.button("Run Extraction Pipeline Now"):
        with st.spinner("Processing 615 master billing files across 14 CPU cores..."):
            os.system("python mri_discom_analyzer.py")
            st.rerun()
    st.stop()

# ----------------- SIDEBAR HIERARCHICAL & CATEGORICAL FILTERS -----------------
st.sidebar.header("🔍 Multi-Dimensional Filters")

# 1. DISCOM Filter
all_discoms = sorted(gran_df["discom"].dropna().unique())
selected_discoms = st.sidebar.multiselect("DISCOM:", options=all_discoms, default=all_discoms)

filtered_by_discom = gran_df[gran_df["discom"].isin(selected_discoms)]

# 2. ZONE Filter (cascading from chosen DISCOMs)
all_zones = sorted(filtered_by_discom["zone"].dropna().unique())
selected_zones = st.sidebar.multiselect("ZONE:", options=all_zones, default=all_zones)

filtered_by_zone = filtered_by_discom[filtered_by_discom["zone"].isin(selected_zones)]

# 3. CIRCLE Filter (cascading from chosen Zones)
all_circles = sorted(filtered_by_zone["circle"].dropna().unique())
selected_circles = st.sidebar.multiselect("CIRCLE:", options=all_circles, default=all_circles)

filtered_by_circle = filtered_by_zone[filtered_by_zone["circle"].isin(selected_circles)]

# 4. DIVISION Filter (cascading from chosen Circles)
all_divs = sorted(filtered_by_circle["division_name"].dropna().unique())
selected_divs = st.sidebar.multiselect("DIVISION:", options=all_divs, default=all_divs)

filtered_by_div = filtered_by_circle[filtered_by_circle["division_name"].isin(selected_divs)]

# 5. LOAD CATEGORY Filter
all_load_cats = ["5 to 9 kW", "Above 9 to 50 kW", "Above 50 kW"]
selected_load_cats = st.sidebar.multiselect("LOAD CATEGORY:", options=all_load_cats, default=all_load_cats)

# 6. SUPPLY TYPE Filter
all_supply_types = sorted(gran_df["supply_type"].dropna().unique())
selected_supply_types = st.sidebar.multiselect("SUPPLY TYPE:", options=all_supply_types, default=all_supply_types)

# 7. CON_STATUS Filter
all_con_statuses = sorted(gran_df["con_status"].dropna().unique())
selected_con_statuses = st.sidebar.multiselect("CONNECTION STATUS (CON_STATUS):", options=all_con_statuses, default=all_con_statuses)

# Apply All Filters to Granular Dataset
df_filtered = gran_df[
    (gran_df["discom"].isin(selected_discoms)) &
    (gran_df["zone"].isin(selected_zones)) &
    (gran_df["circle"].isin(selected_circles)) &
    (gran_df["division_name"].isin(selected_divs)) &
    (gran_df["load_category"].isin(selected_load_cats)) &
    (gran_df["supply_type"].isin(selected_supply_types)) &
    (gran_df["con_status"].isin(selected_con_statuses))
].copy()

# ----------------- RECALCULATE DYNAMIC KPIs -----------------
total_consumers = df_filtered["matching_consumers"].sum()
paying_consumers = df_filtered["paying_consumers"].sum()
total_paid = df_filtered["total_paid_amt"].sum()
ca_consumers = df_filtered["ca_consumers"].sum()
total_ca = df_filtered["current_assessment"].sum()
total_outst = df_filtered["total_outstanding"].sum()

paid_cr = total_paid / 1e7
ca_cr = total_ca / 1e7
outst_cr = total_outst / 1e7
compliance_pct = (paying_consumers / total_consumers * 100) if total_consumers > 0 else 0.0

col1, col2, col3, col4, col5 = st.columns(5)
with col1:
    st.metric("Matching Consumers (MRI & HV)", f"{total_consumers:,}", f"{len(selected_discoms)} DISCOM(s)")
with col2:
    st.metric("Paying Consumers", f"{paying_consumers:,}", f"{compliance_pct:.1f}% Payment Ratio")
with col3:
    st.metric("Total Paid Amount", f"₹ {paid_cr:,.2f} Cr", f"₹ {total_paid:,.2f}")
with col4:
    st.metric("Current Assessment", f"₹ {ca_cr:,.2f} Cr", f"{ca_consumers:,} Normal Bills")
with col5:
    st.metric("Total Outstanding", f"₹ {outst_cr:,.2f} Cr", f"Net Arrears Balance")

st.markdown("---")

tab1, tab2, tab3, tab4 = st.tabs([
    "📊 DISCOM & Zone Summary", 
    "🏢 Division Master Breakdown", 
    "⚡ Category & Supply Type Analysis",
    "📋 Extraction Criteria & Data Dictionary"
])

# ----------------- TAB 1: DISCOM & ZONE SUMMARY -----------------
with tab1:
    st.subheader("Aggregated Summary by DISCOM (Filtered)")
    discom_agg = df_filtered.groupby("discom", as_index=False).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "ca_consumers": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    })
    discom_agg["Paid (Cr)"] = (discom_agg["total_paid_amt"] / 1e7).round(2)
    discom_agg["Current Assmt (Cr)"] = (discom_agg["current_assessment"] / 1e7).round(2)
    discom_agg["Total Outst (Cr)"] = (discom_agg["total_outstanding"] / 1e7).round(2)
    discom_agg["Payment Compliance %"] = ((discom_agg["paying_consumers"] / discom_agg["matching_consumers"]) * 100).round(1)

    # Display Table
    disp_discom = discom_agg.copy()
    disp_discom["matching_consumers"] = disp_discom["matching_consumers"].map("{:,}".format)
    disp_discom["paying_consumers"] = disp_discom["paying_consumers"].map("{:,}".format)
    disp_discom["total_paid_amt"] = disp_discom["total_paid_amt"].map("₹ {:,.2f}".format)
    disp_discom["Paid (Cr)"] = disp_discom["Paid (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_discom["Current Assmt (Cr)"] = disp_discom["Current Assmt (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_discom["Total Outst (Cr)"] = disp_discom["Total Outst (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_discom["Payment Compliance %"] = disp_discom["Payment Compliance %"].map("{:.1f}%".format)

    st.dataframe(
        disp_discom[[
            "discom", "matching_consumers", "paying_consumers", "Payment Compliance %",
            "Paid (Cr)", "Current Assmt (Cr)", "Total Outst (Cr)"
        ]],
        use_container_width=True,
        hide_index=True
    )

    c1, c2 = st.columns(2)
    with c1:
        fig_c = px.bar(
            discom_agg,
            x="discom",
            y=["matching_consumers", "paying_consumers"],
            barmode="group",
            title="Matching vs Paying Consumers by DISCOM",
            labels={"value": "Consumer Count", "variable": "Metric"},
            color_discrete_sequence=["#1f77b4", "#2ca02c"]
        )
        st.plotly_chart(fig_c, use_container_width=True)

    with c2:
        fig_f = px.bar(
            discom_agg,
            x="discom",
            y=["Paid (Cr)", "Current Assmt (Cr)", "Total Outst (Cr)"],
            barmode="group",
            title="Financials: Realization vs Assessment vs Outstanding (₹ Cr)",
            labels={"value": "Amount (₹ Crores)", "variable": "Financial Dimension"},
            color_discrete_sequence=["#2ca02c", "#ff7f0e", "#d62728"]
        )
        st.plotly_chart(fig_f, use_container_width=True)

# ----------------- TAB 2: DIVISION MASTER BREAKDOWN -----------------
with tab2:
    st.subheader("Division Hierarchy Drill-Down (Filtered)")
    div_agg = df_filtered.groupby(
        ["discom", "zone", "circle", "division_code", "division_name", "district"], 
        as_index=False
    ).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    })
    div_agg["Paid (Cr)"] = (div_agg["total_paid_amt"] / 1e7).round(2)
    div_agg["CA (Cr)"] = (div_agg["current_assessment"] / 1e7).round(2)
    div_agg["Outst (Cr)"] = (div_agg["total_outstanding"] / 1e7).round(2)
    div_agg["Compliance %"] = ((div_agg["paying_consumers"] / div_agg["matching_consumers"]) * 100).round(1)

    search_div_box = st.text_input("Quick Filter Division Name, Code, Circle or District:", "")
    if search_div_box:
        div_agg = div_agg[
            div_agg["division_name"].str.contains(search_div_box, case=False, na=False) |
            div_agg["division_code"].str.contains(search_div_box, case=False, na=False) |
            div_agg["circle"].str.contains(search_div_box, case=False, na=False) |
            div_agg["district"].str.contains(search_div_box, case=False, na=False)
        ]

    st.write(f"Showing **{len(div_agg)}** division records.")

    div_disp = div_agg.copy()
    div_disp["matching_consumers"] = div_disp["matching_consumers"].map("{:,}".format)
    div_disp["paying_consumers"] = div_disp["paying_consumers"].map("{:,}".format)
    div_disp["total_paid_amt"] = div_disp["total_paid_amt"].map("₹ {:,.2f}".format)
    div_disp["current_assessment"] = div_disp["current_assessment"].map("₹ {:,.2f}".format)
    div_disp["total_outstanding"] = div_disp["total_outstanding"].map("₹ {:,.2f}".format)
    div_disp["Paid (Cr)"] = div_disp["Paid (Cr)"].map("₹ {:,.2f} Cr".format)
    div_disp["CA (Cr)"] = div_disp["CA (Cr)"].map("₹ {:,.2f} Cr".format)
    div_disp["Outst (Cr)"] = div_disp["Outst (Cr)"].map("₹ {:,.2f} Cr".format)
    div_disp["Compliance %"] = div_disp["Compliance %"].map("{:.1f}%".format)

    st.dataframe(div_disp, use_container_width=True, hide_index=True)

    csv_exp = div_agg.to_csv(index=False).encode('utf-8')
    st.download_button(
        "📥 Download Filtered Division Hierarchy (CSV)",
        data=csv_exp,
        file_name="filtered_division_hierarchy_092026.csv",
        mime="text/csv"
    )

# ----------------- TAB 3: CATEGORY & SUPPLY TYPE ANALYSIS -----------------
with tab3:
    st.subheader("Load Category & Supply Type Cross-Tabulation")
    
    col_a, col_b = st.columns(2)
    with col_a:
        load_agg = df_filtered.groupby("load_category", as_index=False).agg({
            "matching_consumers": "sum",
            "paying_consumers": "sum",
            "total_paid_amt": "sum",
            "current_assessment": "sum"
        })
        load_agg["Paid (Cr)"] = (load_agg["total_paid_amt"] / 1e7).round(2)
        load_agg["CA (Cr)"] = (load_agg["current_assessment"] / 1e7).round(2)
        
        fig_load = px.pie(
            load_agg,
            names="load_category",
            values="matching_consumers",
            title="Consumers Distribution by Load Bracket",
            color_discrete_sequence=px.colors.qualitative.Set2
        )
        st.plotly_chart(fig_load, use_container_width=True)
        st.dataframe(load_agg[["load_category", "matching_consumers", "paying_consumers", "Paid (Cr)", "CA (Cr)"]], use_container_width=True, hide_index=True)

    with col_b:
        st_agg = df_filtered.groupby("supply_type", as_index=False).agg({
            "matching_consumers": "sum",
            "paying_consumers": "sum",
            "total_paid_amt": "sum"
        }).sort_values(by="matching_consumers", ascending=False).head(15)
        st_agg["Paid (Cr)"] = (st_agg["total_paid_amt"] / 1e7).round(2)
        
        fig_st = px.bar(
            st_agg,
            x="supply_type",
            y="matching_consumers",
            title="Top 15 Supply Types (Consumer Count)",
            labels={"supply_type": "Supply Type", "matching_consumers": "Consumers"},
            color="supply_type"
        )
        st.plotly_chart(fig_st, use_container_width=True)

    st.markdown("---")
    st.subheader("Connection Status (CON_STATUS) Breakdown")
    cs_agg = df_filtered.groupby("con_status", as_index=False).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "total_outstanding": "sum"
    })
    cs_agg["Paid (Cr)"] = (cs_agg["total_paid_amt"] / 1e7).round(2)
    cs_agg["Outst (Cr)"] = (cs_agg["total_outstanding"] / 1e7).round(2)
    st.dataframe(cs_agg, use_container_width=True, hide_index=True)

# ----------------- TAB 4: CRITERIA & RULES -----------------
with tab4:
    st.subheader("Operational & Regulatory Criteria")
    st.markdown("""
    This analysis strictly evaluates the monthly master billing registers under `D:\\Master Data\\092026`:
    
    1. **Operational Status (`OPR_FLG == 'Y'`):**
       - Captures energized, active power connections.
    
    2. **Contracted Load (`LOAD >= 5 kW`):**
       - Captures connections having sanctioned load of 5 kW, 5 kVA, or 5 BHP and above.
    
    3. **Billing Cycles (`BILL_CYC_CD in ('MRI', 'HV')`):**
       - Isolates strictly the **`MRI`** (Meter Reading Instrument) and **`HV`** (High Voltage) billing cycles.
       - Excludes manual Spot Billing (`SBM`), quarterly cycles (`QB01`), and smart meter AMR cycles (`MD01`, `MD03`).
    
    4. **Paid Realization (`TOTAL_PAY_AMT`):**
       - Represents authentic payment receipts realized in the September 2026 billing master.
    
    5. **Current Assessment (`CURRENT_ASSESSMENT`):**
       - **Normal Bills Only:** `INF_BILL == 'N'` (excludes infructuous/defective bills `INF_BILL != 'N'`).
       - **Dynamic Outlier Ceiling:** Excludes negative adjustments ($< 0$) and values exceeding $\\text{LOAD} \\times ₹10,000$ per month ($0 \\le \\text{CA} \\le \\text{LOAD} \\times 10,000$).
    
    6. **Total Outstanding (`TOTAL_OUTSTANDING`):**
       - Represents authentic cumulative arrears and outstanding dues.
    
    7. **Administrative Hierarchy Mapping:**
       - All division codes (`Div_Code`) mapped to `Zone Name`, `Circle Name`, `Division Name`, and `District` using `D:\\Division Name Mapping\\UPPCL Division Code Mapping.xlsx` (`Major Divisions`).
    """)
